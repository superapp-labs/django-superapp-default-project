"""Answers ``/healthz`` (liveness) and ``/readyz`` (readiness) before any other middleware.

Callers get only the status, never what a check found (that is on the Platform health page):

- ``/healthz``: ``{"status": "ok"}``, the process answers; no database, no check at all.
- ``/readyz``: ``{"status": "ok"}`` or ``"degraded"`` (200), ``"unavailable"`` (503); only the critical checks, each
  result reused for up to 5 seconds. Only from ``SUPERAPP_READYZ_ALLOWED_NETWORKS`` (default: loopback, the
  container's own health check), 403 ``{"status": "refused"}`` otherwise: it runs before sign-in, so a link or an
  ``<img>`` elsewhere must not make browsers run the checks.

First in ``MIDDLEWARE``: the answer needs no session, no host check (``ALLOWED_HOSTS`` is never asked, so a probe
by IP works) and no HTTPS redirect (a plain-HTTP probe inside the container gets its answer, not a 301). Under ASGI
it runs as async middleware: ``/healthz`` never leaves the event loop, and ``/readyz`` waits in a thread of its own
instead of the one thread that runs every synchronous view.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Callable

from asgiref.sync import iscoroutinefunction, markcoroutinefunction, sync_to_async
from django.conf import settings
from django.http import HttpRequest, HttpResponse, JsonResponse

from .report import PROBE_MAX_AGE, Report, run_checks

HEALTHZ = "/healthz"
READYZ = "/readyz"
DEFAULT_ALLOWED_NETWORKS = ("127.0.0.0/8", "::1/128")


def readyz_allowed(address: str | None) -> bool:
    try:
        found = ipaddress.ip_address(address or "")
    except ValueError:
        return False
    if found.version == 6 and found.ipv4_mapped:
        found = found.ipv4_mapped
    networks = getattr(settings, "SUPERAPP_READYZ_ALLOWED_NETWORKS", DEFAULT_ALLOWED_NETWORKS)
    return any(found in ipaddress.ip_network(network, strict=False) for network in networks or ())


def _answer(status: str, code: int = 200) -> JsonResponse:
    response = JsonResponse({"status": status}, status=code)
    response["Cache-Control"] = "no-store"
    return response


def _readiness() -> Report:
    # user=None: whatever a check found or why it crashed never leaves the process.
    return run_checks(critical_only=True, user=None, max_age=PROBE_MAX_AGE)


def _ready_answer(report: Report) -> JsonResponse:
    return _answer(report.status, 200 if report.ready else 503)


def _endpoint(request: HttpRequest) -> str | None:
    path = request.path_info.rstrip("/")
    return path if path in (HEALTHZ, READYZ) else None


class HealthEndpointsMiddleware:
    sync_capable = True
    async_capable = True

    def __init__(self, get_response: Callable) -> None:
        self.get_response = get_response
        self.is_async = iscoroutinefunction(get_response)
        if self.is_async:
            markcoroutinefunction(self)

    def __call__(self, request: HttpRequest):
        if self.is_async:
            return self._acall(request)
        endpoint = _endpoint(request)
        if endpoint == HEALTHZ:
            return _answer("ok")
        if endpoint == READYZ:
            if not readyz_allowed(request.META.get("REMOTE_ADDR")):
                return _answer("refused", 403)
            return _ready_answer(_readiness())
        return self.get_response(request)

    async def _acall(self, request: HttpRequest) -> HttpResponse:
        endpoint = _endpoint(request)
        if endpoint == HEALTHZ:
            return _answer("ok")
        if endpoint == READYZ:
            if not readyz_allowed(request.META.get("REMOTE_ADDR")):
                return _answer("refused", 403)
            return _ready_answer(await sync_to_async(_readiness, thread_sensitive=False)())
        return await self.get_response(request)
