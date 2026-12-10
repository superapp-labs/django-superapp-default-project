"""The Platform health page (``/portal/platform-health/``): each check, what it found, the fix and its time."""

from __future__ import annotations

from typing import Any

from django.core.exceptions import PermissionDenied
from django.http import HttpRequest, HttpResponse
from django.template.response import TemplateResponse
from django.utils import timezone
from django.utils.translation import gettext as _

from .finding import Status
from .permissions import may_view_health
from .report import DEGRADED, OK, Report, run_checks
from .runner import Outcome

TEMPLATE = "health/platform_health.html"
LABELS = {
    Status.OK: "success",
    Status.WARN: "warning",
    Status.FAIL: "danger",
    Status.SKIPPED: "",
}


def _order(outcome: Outcome) -> int:
    """Problems first, then the critical checks, then the others."""
    status = outcome.finding.status
    if status is Status.FAIL:
        return 0
    if status is Status.WARN:
        return 1
    return 2 if outcome.check.critical else 3


def verdict(report: Report) -> dict[str, str]:
    in_use = [o for o in report.outcomes if o.finding.status is not Status.SKIPPED]
    problems = sum(o.finding.is_problem for o in in_use)
    if report.status == OK:
        return {
            "label": "success",
            "title": _("Everything works"),
            "text": _("All %(count)d checks are OK.") % {"count": len(in_use)},
        }
    if report.status == DEGRADED:
        return {
            "label": "warning",
            "title": _("It works, but something needs attention"),
            "text": _("%(problems)d of %(count)d checks need a look.") % {"problems": problems, "count": len(in_use)},
        }
    return {
        "label": "danger",
        "title": _("The service is not ready"),
        "text": _("Fix the failed essential checks first."),
    }


def _row(outcome: Outcome) -> dict[str, Any]:
    return {"outcome": outcome, "label": LABELS[outcome.finding.status]}


def platform_health_view(admin_site: Any):
    """The page as a view of ``admin_site`` (sign-in and staff check by the site, then the health permission)."""

    def view(request: HttpRequest) -> HttpResponse:
        if not may_view_health(request.user):
            raise PermissionDenied
        report = run_checks(user=request.user)  # always a fresh run: "Check again" reloads the page
        in_use = sorted((o for o in report.outcomes if o.finding.status is not Status.SKIPPED), key=_order)
        skipped = [o for o in report.outcomes if o.finding.status is Status.SKIPPED]
        context = {
            **admin_site.each_context(request),
            "title": _("Platform health"),
            "report": report,
            "verdict": verdict(report),
            "rows": [_row(o) for o in in_use],
            "skipped": [_row(o) for o in skipped],
            "checked_at": timezone.now(),
        }
        request.current_app = admin_site.name
        return TemplateResponse(request, TEMPLATE, context)

    return admin_site.admin_view(view)
