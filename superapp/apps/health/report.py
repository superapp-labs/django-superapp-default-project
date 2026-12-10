"""The service's health: its checks run, and what that means. A failed critical check makes it unavailable
(``/readyz`` 503); any other failure or warning makes it degraded."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from .finding import Status
from .runner import Outcome, run

OK = "ok"
DEGRADED = "degraded"
UNAVAILABLE = "unavailable"

PROBE_MAX_AGE = 5.0  # seconds a /readyz answer may reuse a check's last result


@dataclass(frozen=True)
class Report:
    status: str  # ok | degraded | unavailable
    outcomes: list[Outcome] = field(default_factory=list)
    milliseconds: int = 0  # the whole run

    @property
    def ready(self) -> bool:
        return self.status != UNAVAILABLE


def status_of(outcomes: list[Outcome]) -> str:
    if any(o.check.critical and o.finding.status is Status.FAIL for o in outcomes):
        return UNAVAILABLE
    if any(o.finding.is_problem for o in outcomes):
        return DEGRADED
    return OK


def run_checks(*, user: Any = None, critical_only: bool = False, max_age: float = 0.0) -> Report:
    """Every check, or only those that decide readiness (``critical_only``: what ``/readyz`` runs).

    ``max_age``: seconds a check's last result may be answered again without running it (0: run every check now).
    """
    started = time.monotonic()
    outcomes = run(user=user, critical_only=critical_only, max_age=max_age)
    return Report(status_of(outcomes), outcomes, int((time.monotonic() - started) * 1000))
