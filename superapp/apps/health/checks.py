"""System checks of the health app."""

import importlib.util

from django.apps import apps
from django.core import checks


def old_admin_portal_health() -> bool:
    """admin-portal 0.4 to 0.9 had health checks of its own (the health package this app replaces)."""
    if not apps.is_installed("superapp.apps.admin_portal"):
        return False
    try:
        return importlib.util.find_spec("superapp.apps.admin_portal.health.registry") is not None
    except ImportError:  # admin_portal.health is a module (its own checks for this app), not the old package
        return False


@checks.register()
def check_old_admin_portal(app_configs=None, **kwargs):
    if not old_admin_portal_health():
        return []
    return [
        checks.Warning(
            "admin-portal still has its own health checks: /healthz, /readyz, the Platform health page and the "
            "health command come from both apps, and its checks don't show here.",
            hint="Update admin-portal (django_superapp update superapp/apps/admin_portal).",
            id="health.W001",
        )
    ]
