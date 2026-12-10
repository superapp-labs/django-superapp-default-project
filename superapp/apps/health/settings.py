from django.urls import reverse_lazy
from django.utils.translation import gettext_lazy as _

MIDDLEWARE = "superapp.apps.health.middleware.HealthEndpointsMiddleware"
SIDEBAR_GROUP = "administration"
PERMISSION = "superapp.apps.health.permissions.may_view_health_request"  # an import path: unfold calls it


def extend_superapp_settings(main_settings):
    main_settings["INSTALLED_APPS"] += ["superapp.apps.health"]

    # /healthz and /readyz (middleware.py), first of all: the answer needs no session, no ALLOWED_HOSTS check and no
    # HTTPS redirect. /readyz answers only SUPERAPP_READYZ_ALLOWED_NETWORKS (default: loopback).
    middleware = main_settings["MIDDLEWARE"]
    if MIDDLEWARE in middleware:
        middleware.remove(MIDDLEWARE)
    middleware.insert(0, MIDDLEWARE)

    # The Platform health page in the admin's "Administration" group, for those who may see it.
    item = {
        "title": _("Platform health"),
        "icon": "monitor_heart",
        "link": reverse_lazy("admin:platform_health"),
        "permission": PERMISSION,
    }
    try:
        from superapp.apps.admin_portal.sidebar import add_sidebar_item, register_sidebar_group
    except ImportError:
        if "superapp.apps.admin_portal" in main_settings["INSTALLED_APPS"]:
            # admin-portal before its sidebar builder: a group of its own, appended.
            main_settings.setdefault("UNFOLD", {}).setdefault("SIDEBAR", {}).setdefault("navigation", []).append(
                {"title": _("Administration"), "items": [item]}
            )
        return  # without admin-portal there is no admin page: /healthz, /readyz and the command only
    # Declared with the same title and order by every component that uses it; the project's
    # SUPERAPP_SIDEBAR_GROUPS wins over this.
    register_sidebar_group(main_settings, SIDEBAR_GROUP, _("Administration"), order=900)
    add_sidebar_item(main_settings, SIDEBAR_GROUP, item, order=80)
