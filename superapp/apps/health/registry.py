"""The health checks every installed app declares in its ``health.py`` (imported once, when Django starts).

    from django.utils.translation import gettext_lazy as _
    from superapp.apps.health import Finding, check

    @check("payments-api", _("Payments API"), timeout=1)
    def payments_api() -> Finding:
        ...

A check takes no argument and returns a Finding; a crash or a timeout is a failed check (runner.py).
``critical=True``: failing makes the service unavailable (``/readyz`` answers 503, ``manage.py health`` exits 1).
"""

from __future__ import annotations

import inspect
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .finding import Finding

HOOK_MODULES = ("health",)  # every installed app's health.py
DEFAULT_TIMEOUT = 2.0  # seconds a check may take unless it declares its own
NAME = re.compile(r"^[a-z0-9][a-z0-9_.-]*$")


@dataclass(frozen=True)
class Check:
    name: str
    title: Any  # text or lazy text
    run: Callable[[], Finding]
    critical: bool
    order: int
    timeout: float  # seconds


_CHECKS: dict[str, Check] = {}


def check(
    name: str,
    title: Any = None,
    *,
    critical: bool = False,
    order: int = 0,
    timeout: float | None = None,
) -> Callable[[Callable[[], Finding]], Callable[[], Finding]]:
    """Register a health check under a unique name (lowercase letters, digits, ``-``, ``_``, ``.``).

    ``title`` is what the Platform health page shows (default: the name). ``timeout`` in seconds (default 2): keep
    the call the check makes below it, so the check answers "doesn't answer" itself instead of timing out.
    """
    if not NAME.match(name):
        raise ValueError(f"A health check's name is lowercase letters, digits, '-', '_' and '.': {name!r}.")
    seconds = DEFAULT_TIMEOUT if timeout is None else float(timeout)
    if seconds <= 0:
        raise ValueError(f"The health check {name!r} needs a timeout above 0 seconds.")

    def register(run: Callable[[], Finding]) -> Callable[[], Finding]:
        known = _CHECKS.get(name)
        if known is not None and _where(known.run) != _where(run):  # the same module imported again is fine
            raise ValueError(f"Two health checks are called {name!r}: {_where(known.run)} and {_where(run)}.")
        required = [
            p.name
            for p in inspect.signature(run).parameters.values()
            if p.default is p.empty and p.kind not in (p.VAR_POSITIONAL, p.VAR_KEYWORD)
        ]
        if required:
            raise TypeError(f"The health check {name!r} must take no arguments, not {', '.join(required)}.")
        _CHECKS[name] = Check(name, title if title is not None else name, run, critical, order, seconds)
        return run

    return register


def unregister(name: str) -> None:
    """Remove a check (a project that doesn't want one an app brings, or a test)."""
    _CHECKS.pop(name, None)


def _where(run: Callable[..., Any]) -> str:
    return f"{run.__module__}.{run.__qualname__}"


def discover() -> None:
    """Import every installed app's ``health.py``; a broken one stops the start, named."""
    from django.utils.module_loading import autodiscover_modules

    autodiscover_modules(*HOOK_MODULES)


def all_checks(*, critical_only: bool = False) -> list[Check]:
    found = [c for c in _CHECKS.values() if c.critical or not critical_only]
    return sorted(found, key=lambda c: (c.order, c.name))


def named(name: str) -> Check | None:
    return _CHECKS.get(name)
