from django.db import models
from django.utils.translation import gettext_lazy as _


class Health(models.Model):
    """No table: only the permission that opens the Platform health page (``health.view_health``)."""

    class Meta:
        managed = False
        default_permissions = ()
        permissions = [("view_health", _("Can view the platform health"))]
        verbose_name = _("Platform health")
        verbose_name_plural = _("Platform health")

    def __str__(self):
        return str(self._meta.verbose_name)
