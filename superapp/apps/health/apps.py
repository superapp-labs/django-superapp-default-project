from django.apps import AppConfig
from django.utils.translation import gettext_lazy as _


class HealthConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "superapp.apps.health"
    label = "health"
    verbose_name = _("Health")

    def ready(self):
        from . import checks  # noqa: F401  (registers the system checks)
        from .registry import discover

        # Every installed app's health.py (this app's built-in checks too): a broken one stops the start here.
        discover()
