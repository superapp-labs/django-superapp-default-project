"""Running health checks fast: side by side, each with its timeout, the whole run within a budget.

- Every check has one long-lived worker thread of its own. The checks of a run start together, so a run takes as long
  as its slowest check, not their sum, and never longer than ``RUN_BUDGET``.
- Runs of one check never overlap: whoever asks while it runs waits for that same run (two probes at once ask the
  database once). A check that hangs keeps its thread busy (Python can't stop it); until it ends, every run reports
  it as timed out at once instead of piling up threads.
- ``max_age``: a result that young is answered again without asking (``/readyz`` takes 5 seconds), so probes from
  several places don't hammer the database, the cache or the broker.
- A check's thread keeps what is per thread between runs (the cache client's connections, an S3 client); database
  connections are closed after every run, so a run finds a broken database and nothing holds a connection open.

What crashed (it may name a host, a path or an account) is shown only to those who may see the platform's health and
to ``SYSTEM`` (the ``health`` command run by an operator). Everyone else, also ``user=None``, reads "Couldn't be
checked." The traceback is always in the log.
"""

from __future__ import annotations

import contextvars
import logging
import queue
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from django.db import connections
from django.utils.translation import gettext as _

from .finding import Finding
from .permissions import may_view_health
from .registry import Check, all_checks, named

logger = logging.getLogger(__name__)

RUN_BUDGET = 3.0  # seconds a whole run may take, whatever its checks' timeouts
# A crashing check's traceback is logged once per check and process every 10 minutes (pages and probes run the
# checks every few seconds); in between one line.
TRACEBACK_EVERY = 600.0


class _System:
    """The platform itself looking (an operator's ``manage.py health``): may see what crashed."""

    def __repr__(self) -> str:
        return "SYSTEM"


SYSTEM = _System()


@dataclass(frozen=True)
class Outcome:
    check: Check
    finding: Finding
    milliseconds: int  # how long the check took (or has been running, when it timed out)
    crashed: bool = False  # the check raised or returned no Finding
    timed_out: bool = False
    cached: bool = False  # the result of a run that ended before this one was asked for (max_age)


@dataclass
class _Run:
    check: Check
    started: float
    done: threading.Event = field(default_factory=threading.Event)
    finding: Any = None
    error: BaseException | None = None
    finished: float = 0.0


class _Worker:
    """The thread that runs one check, one run at a time."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.lock = threading.Lock()
        self.last: _Run | None = None
        self.queue: queue.SimpleQueue[tuple[_Run, contextvars.Context]] = queue.SimpleQueue()
        self.thread: threading.Thread | None = None

    def request(self, found: Check, max_age: float) -> tuple[_Run, bool]:
        """The run that answers for ``found``, and whether it is a cached one."""
        now = time.monotonic()
        with self.lock:
            last = self.last
            if last is not None and not last.done.is_set():
                return last, False  # running (or hanging): share it
            if last is not None and last.check is found and max_age > 0 and now - last.finished <= max_age:
                return last, True
            run = _Run(found, now)
            self.last = run
            if self.thread is None or not self.thread.is_alive():
                self.thread = threading.Thread(target=self._loop, name=f"health-check-{self.name}", daemon=True)
                self.thread.start()
            # The caller's context (active language, ...) for the check.
            self.queue.put((run, contextvars.copy_context()))
            return run, False

    def _loop(self) -> None:
        while True:
            run, context = self.queue.get()
            try:
                run.finding = context.run(run.check.run)
            except Exception as exc:  # noqa: BLE001 - a crashing check is a failed check
                run.error = exc
            finally:
                connections.close_all()  # this thread's own database connections
                run.finished = time.monotonic()
                run.done.set()


_workers: dict[str, _Worker] = {}
_workers_lock = threading.Lock()
_traceback_logged: dict[str, float] = {}


def _worker(name: str) -> _Worker:
    with _workers_lock:
        found = _workers.get(name)
        if found is None:
            found = _workers[name] = _Worker(name)
        return found


def _outcome(run: _Run, cached: bool, deadline: float, user: Any) -> Outcome:
    found = run.check
    limit = min(run.started + found.timeout, deadline)
    run.done.wait(max(0.0, limit - time.monotonic()))
    if not run.done.is_set():
        seconds = round(max(0.1, min(found.timeout, limit - run.started)), 1)
        logger.warning("The health check %s did not answer within %s s", found.name, seconds)
        finding = Finding.fail(
            _("No answer within %(seconds)s seconds.") % {"seconds": f"{seconds:g}"},
            _("Whatever it checks is slow or hangs; look at the service it checks and at the log."),
        )
        return Outcome(found, finding, int((time.monotonic() - run.started) * 1000), timed_out=True)
    milliseconds = int((run.finished - run.started) * 1000)
    error = run.error
    if error is None and not isinstance(run.finding, Finding):
        error = TypeError(f"returned {type(run.finding).__name__}, not a Finding")
    if error is not None:
        if not cached:
            _log_crash(found.name, error)
        what = f"{type(error).__name__}: {error}" if _may_see_why(user) else _("Couldn't be checked.")
        finding = Finding.fail(what, _("Try again in a minute; if it stays, the log says why."))
        return Outcome(found, finding, milliseconds, crashed=True, cached=cached)
    return Outcome(found, run.finding, milliseconds, cached=cached)


def _log_crash(name: str, error: BaseException) -> None:
    now = time.monotonic()
    if now - _traceback_logged.get(name, -TRACEBACK_EVERY) >= TRACEBACK_EVERY:
        _traceback_logged[name] = now
        logger.error("The health check %s crashed", name, exc_info=error)
    else:
        logger.warning("The health check %s crashed again (traceback logged earlier)", name)


def _may_see_why(user: Any) -> bool:
    """SYSTEM and users who may see the platform's health; never None (nobody known is looking)."""
    if user is SYSTEM:
        return True
    return may_view_health(user)


def run_checks_list(checks: list[Check], *, user: Any = None, max_age: float = 0.0) -> list[Outcome]:
    """Run these checks side by side; their outcomes in the same order, all within ``RUN_BUDGET``."""
    deadline = time.monotonic() + RUN_BUDGET
    runs = [_worker(found.name).request(found, max_age) for found in checks]
    return [_outcome(run, cached, deadline, user) for run, cached in runs]


def run(*, user: Any = None, critical_only: bool = False, max_age: float = 0.0) -> list[Outcome]:
    """Every registered check (or only the critical ones), in order."""
    return run_checks_list(all_checks(critical_only=critical_only), user=user, max_age=max_age)


def run_one(name: str, *, user: Any = None, max_age: float = 0.0) -> Outcome | None:
    """One check by its name; None if there is none."""
    found = named(name)
    return None if found is None else run_checks_list([found], user=user, max_age=max_age)[0]
