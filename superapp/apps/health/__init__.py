"""Health checks: one way for every app to say what is wrong and the next step.

An app declares ``@check`` functions in its ``health.py`` that return a ``Finding``; ``/readyz``, the Platform health
page and ``manage.py health`` run them (see the README).
"""

from .finding import Finding, Status
from .registry import Check, check, unregister
from .report import Report, run_checks
from .runner import SYSTEM, Outcome

__all__ = ["SYSTEM", "Check", "Finding", "Outcome", "Report", "Status", "check", "run_checks", "unregister"]
