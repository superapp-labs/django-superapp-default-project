"""``manage.py health [--all] [--json]``: run the checks that decide readiness; exit 1 when not ready.

For container health checks and operators. ``--all`` runs every check, as the Platform health page does. It runs
as the platform itself (``SYSTEM``): a crashed check shows what crashed.
"""

from __future__ import annotations

import json
from typing import Any

from django.core.management.base import BaseCommand, CommandError

from ...report import run_checks
from ...runner import SYSTEM


class Command(BaseCommand):
    help = "Run the health checks (only the critical ones unless --all); exit 1 when the service isn't ready."

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument("--all", action="store_true", help="Every check, not only those that decide readiness.")
        parser.add_argument("--json", action="store_true", help="Print JSON.")

    def handle(self, *args: Any, **options: Any) -> None:
        report = run_checks(user=SYSTEM, critical_only=not options["all"])
        if options["json"]:
            checks = [
                {
                    "name": o.check.name,
                    "critical": o.check.critical,
                    "status": o.finding.status.value,
                    "message": o.finding.message,
                    "fix": o.finding.fix or None,
                    "milliseconds": o.milliseconds,
                    "timed_out": o.timed_out,
                }
                for o in report.outcomes
            ]
            data = {"status": report.status, "milliseconds": report.milliseconds, "checks": checks}
            self.stdout.write(json.dumps(data, indent=2))
        else:
            for o in report.outcomes:
                fix = f"  -> {o.finding.fix}" if o.finding.fix else ""
                self.stdout.write(
                    f"{o.finding.status.value:8} {o.check.name:24} {o.milliseconds:5d} ms  {o.finding.message}{fix}"
                )
            self.stdout.write(f"status: {report.status} ({len(report.outcomes)} checks in {report.milliseconds} ms)")
        if not report.ready:
            raise CommandError(f"not ready ({report.status})")
