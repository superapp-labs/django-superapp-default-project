from django.apps import apps
from django.urls import path


def extend_superapp_admin_urlpatterns(main_admin_urlpatterns):
    """The Platform health page; admin-portal calls this hook when it builds its admin site."""
    if not apps.is_installed("superapp.apps.admin_portal"):
        return  # no admin: /healthz, /readyz and the command only

    from superapp.apps.admin_portal.sites import superapp_admin_site

    from .views import platform_health_view

    main_admin_urlpatterns += [
        path("platform-health/", platform_health_view(superapp_admin_site), name="platform_health"),
    ]
