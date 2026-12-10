"""Who may see the Platform health page and what a crashed check says."""

from __future__ import annotations

from typing import Any

PERMISSION = "health.view_health"


def may_view_health(user: Any) -> bool:
    """Active superusers, and active staff users with the ``health.view_health`` permission."""
    if user is None or not getattr(user, "is_active", False) or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True
    return bool(getattr(user, "is_staff", False)) and user.has_perm(PERMISSION)


def may_view_health_request(request: Any) -> bool:
    """``may_view_health`` for the request's user: the sidebar item's ``permission``."""
    return may_view_health(getattr(request, "user", None))
