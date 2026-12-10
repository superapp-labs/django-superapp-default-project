# Django SuperApp - Health
[CHANGELOG.md](CHANGELOG.md) lists the changes of every version and the upgrade steps to do by hand after `copier update`.

Every app says what is wrong and the next step in its own `health.py`; this app finds those checks, runs them fast and
shows them: `/healthz` and `/readyz` for probes, `manage.py health` for operators and the Platform health page in the
admin. Requires Python 3.13 and Django 6.0; the page needs admin-portal (without it, the probes and the command work).

### What you get

![Platform health](docs/screenshots/platform-health.png)
**Platform health**: every app's checks on one page, problems first, each with what is wrong, the next step and how
long it took; checks not in use here are folded away at the end.

| A worker is stopped: the check fails in a second, with the next step | Dark theme, checks not in use unfolded |
|---|---|
| ![Degraded](docs/screenshots/platform-health-degraded.png) | ![Dark](docs/screenshots/platform-health-dark.png) |

### A check in your app

Put it in your app's `health.py` (found when Django starts; a broken one stops the start with its name):
```python
from django.utils.translation import gettext_lazy as _

from superapp.apps.health import Finding, check


@check("payments-api", _("Payments API"), timeout=1)
def payments_api() -> Finding:
    if not provider_answers(timeout=0.8):  # give up before the check's timeout: a clean "doesn't answer"
        return Finding.fail(_("The payments API doesn't answer."), _("Check the provider's status page."),
                            link="https://status.example.com", link_text=_("Status page"))
    return Finding.ok(_("The payments API answers."))
```
- A check takes no argument and returns a `Finding`: `ok`, `warn` (works, but needs a look), `fail` or `skipped` (not
  in use here, and that's fine), each with what the check sees now, the single next step and an optional link.
- `@check(name, title=None, *, critical=False, order=0, timeout=2)`. `critical=True`: failing makes the service
  unavailable (`/readyz` answers 503, `manage.py health` exits 1). Make a check critical only when the service
  can't do its work without it; a failed non-critical check makes it degraded.
- Keep it fast and read-only: one cheap call with a timeout of its own below the check's, nothing written that piles
  up, no host name, URL or error text in the message (they go to the log).
- An app that must work without this app wraps the import: `try: from superapp.apps.health import Finding, check`
  / `except ImportError: check = None`, and declares its checks only when `check` is set.
- `unregister("<name>")` in an app's `ready()` removes a check another app brings.

Built in, all critical: `database` (every database answers), `migrations` (the database has every migration of the
code: one query, the code's migrations are read once per process) and `cache` (a value is set and read back; skipped
with the dummy cache). The other components bring theirs in their own `health.py`: admin-portal the file storage,
tasks the Celery broker (critical) and workers, backups the backup storage and the last backup's age, authentication
the directory while directory sign-in is on.

### Fast by design

- Every check has a worker thread of its own. The checks of a run start together, so a run takes as long as its
  slowest check, never longer than 3 seconds (the run's budget), and each check at most its timeout (2 s by default).
  A crash, a timeout or a return value that is no `Finding` is a failed check; the traceback goes to the log.
- Runs of one check never overlap: probes that arrive together share one run. A check that hangs keeps its thread
  (Python can't stop it); until it ends, it is reported as timed out at once instead of piling up threads.
- `/readyz` reuses each result for up to 5 seconds, so probes from several places don't hammer the database, the
  cache or the broker. The page and the command always run every check now.
- A check's thread keeps its own cache and S3 clients between runs; database connections are closed after every run.
- `/healthz` runs no check at all. Under ASGI both endpoints run as async middleware: `/healthz` never leaves the
  event loop and `/readyz` waits in a thread of its own, not in the one that runs every synchronous view.

Measured in a test project with every component (9 checks: database, schema, cache, task broker, workers, file
storage, directory, backup storage, last backup): a full run takes 15 ms in a running process (median of 10; 160 ms
for the very first run of a process, which reads the migrations), the critical checks 13 ms, and a `/readyz` that
reuses results 2 ms. With the workers stopped, `celery-workers` fails after its 1 second ping; with Redis stopped,
the cache and broker checks fail within 0.3 s and `/readyz` answers 503.

### Endpoints, page and command

- **`/healthz`** answers `{"status": "ok"}` while the process runs: liveness, no database.
- **`/readyz`** runs the critical checks and answers 200 `ok` or `degraded`, 503 `unavailable`, and nothing else in
  the body. It answers only `SUPERAPP_READYZ_ALLOWED_NETWORKS` (loopback by default: a container's own health check)
  and 403 to everyone else, because it runs before sign-in. Its middleware comes first in `MIDDLEWARE`, so neither
  endpoint needs `ALLOWED_HOSTS` or HTTPS.
- **Platform health page:** `/portal/platform-health/` (`admin:platform_health`), in the sidebar's Administration
  group. Superusers, and staff users with the permission `health.view_health` ("Can view the platform health"). What
  a crashed check raised is shown only to them and to the command; everyone else reads "Couldn't be checked."
- **`manage.py health [--all] [--json]`** runs the critical checks (every check with `--all`), prints each one's
  result and time, and exits 1 when the service isn't ready.

The only setting, for probes that come from elsewhere (a load balancer, the Docker network):
```python
SUPERAPP_READYZ_ALLOWED_NETWORKS = ["127.0.0.0/8", "::1/128"]  # the default
```

### Coming from admin-portal's health checks

admin-portal 0.4 to 0.9 had these checks itself (`superapp.apps.admin_portal.health`); they live here now, and the old
names are gone.
1. Add this app (`django_superapp add-app health --template https://github.com/superapp-labs/django-superapp-health.git`)
   and update admin-portal to the version without them; run `make migrate` (the page's permission).
2. Rename your apps' `health_checks.py` to `health.py` (`health_checks.py` is no longer found) and import from
   `superapp.apps.health` instead of `superapp.apps.admin_portal.health` (`from superapp.apps.health import Finding,
   check`; `may_view_health` is in `superapp.apps.health.permissions`).
3. A check that took a `user` argument: drop it (checks run once for everyone now).
4. Settings that are gone: `SUPERAPP_HEALTH_PERMISSION` (grant `health.view_health` instead),
   `SUPERAPP_HEALTH_CHECK_TIMEOUT` (pass `timeout=` to a slow check), `SUPERAPP_HEALTHZ_PATH` and
   `SUPERAPP_READYZ_PATH` (always `/healthz` and `/readyz`). The storage check's settings stay with admin-portal.
5. Changed: the cache check is critical; the Celery check moved to the tasks component (`celery-broker`, critical,
   and `celery-workers`).

While an older admin-portal still has its own health checks, `manage.py check` warns (`health.W001`).
