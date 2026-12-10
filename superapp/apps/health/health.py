"""The built-in health checks: database, database schema and cache, all critical (``/readyz``).

Every app's own ``health.py`` is found the same way. None of these checks puts a host name, a URL or an error text
in what it says: details go to the log. A project removes one with ``unregister("<name>")`` in its own app's
``ready()``.
"""

from __future__ import annotations

import logging
import os
import socket
import threading
import uuid

from django.core.cache import DEFAULT_CACHE_ALIAS, caches
from django.db import DEFAULT_DB_ALIAS, DatabaseError, connections
from django.db.migrations.loader import MigrationLoader
from django.db.migrations.recorder import MigrationRecorder
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy, ngettext

from .finding import Finding
from .registry import check

logger = logging.getLogger(__name__)


@check("database", gettext_lazy("Database"), critical=True, order=-100)
def database() -> Finding:
    for alias in connections:
        try:
            with connections[alias].cursor() as cursor:
                cursor.execute("SELECT 1")
        except DatabaseError:
            logger.warning("Health check: the database %r doesn't answer", alias, exc_info=True)
            return Finding.fail(
                _("The database “%(alias)s” doesn't answer.") % {"alias": alias},
                _("Check that the database service runs and that this service may reach it; its log says why."),
            )
    count = len(connections.all(initialized_only=False))
    return Finding.ok(ngettext("The database answers.", "All %(count)d databases answer.", count) % {"count": count})


_graph_lock = threading.Lock()
_graph: tuple[frozenset, dict] | None = None


def _migrations_on_disk() -> tuple[frozenset, dict]:
    """The migrations the code has, and what each squashed one replaces: read from disk once per process (they
    change only with a deploy, which restarts it)."""
    global _graph
    with _graph_lock:
        if _graph is None:
            loader = MigrationLoader(None, ignore_no_migrations=True)
            _graph = (frozenset(loader.graph.nodes), {key: m.replaces for key, m in loader.replacements.items()})
        return _graph


def pending_migrations(alias: str = DEFAULT_DB_ALIAS) -> int:
    """How many of the code's migrations the database lacks: one query, not a migration plan."""
    nodes, replacements = _migrations_on_disk()
    applied = set(MigrationRecorder(connections[alias]).applied_migrations())
    return sum(
        1
        for key in nodes
        if key not in applied and not (key in replacements and all(r in applied for r in replacements[key]))
    )


@check("migrations", gettext_lazy("Database schema"), critical=True, order=-90)
def migrations() -> Finding:
    try:
        pending = pending_migrations()
    except DatabaseError:
        logger.warning("Health check: the migration state can't be read", exc_info=True)
        return Finding.fail(_("The schema can't be read."), _("Fix the database first."))
    if pending:
        return Finding.fail(
            ngettext(
                "%(count)d database migration is not applied yet.",
                "%(count)d database migrations are not applied yet.",
                pending,
            )
            % {"count": pending},
            _("Run manage.py migrate (make migrate)."),
        )
    return Finding.ok(_("The schema is up to date."))


# One key per process, overwritten on every run: nothing piles up in the cache.
CACHE_PROBE_KEY = f"superapp-health-probe:{socket.gethostname()}:{os.getpid()}"


@check("cache", gettext_lazy("Cache"), critical=True, order=-50)
def cache() -> Finding:
    """Critical: with the cache down, Django raises on every cache call, and the pages that use it fail."""
    backend = caches[DEFAULT_CACHE_ALIAS]
    if type(backend).__name__ == "DummyCache":
        return Finding.skipped(_("No cache is configured (dummy cache)."))
    value = uuid.uuid4().hex
    try:
        backend.set(CACHE_PROBE_KEY, value, timeout=60)
        found = backend.get(CACHE_PROBE_KEY)
    except Exception:  # noqa: BLE001 - any backend's connection error
        logger.warning("Health check: the cache doesn't answer", exc_info=True)
        return Finding.fail(
            _("The cache doesn't answer."),
            _("Check that the cache service (e.g. Redis) runs and that this service may reach it."),
        )
    if found != value:
        return Finding.warn(
            _("The cache accepts values but doesn't return them."),
            _("Check the cache's memory limit and eviction settings."),
        )
    return Finding.ok(_("The cache answers (%(backend)s).") % {"backend": type(backend).__name__})
