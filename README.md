# Django SuperApp - Default Project

The copier template of a new django-superapp project: a thin Django 6.0 / Python 3.13 shell in which every feature is
an app under `superapp/apps/<app>/`, with the Docker Compose stack, Makefile, security scan and release workflow that
every project shares. This README and `docs/screenshots/` stay in the template; projects don't get them.

## What you get

A new project comes with the health app (`superapp/apps/health`: `/healthz`, `/readyz`, `manage.py health` and,
with admin-portal, the Platform health page). Here with the admin-portal, authentication and tasks apps added, signed
in as a superuser:

![Sign-in page](docs/screenshots/sign-in.png)
**Sign-in**: email and password (or a code by mail), then the second factor every staff account must have.

![Admin home](docs/screenshots/admin-home.png)
**Admin**: the django-unfold admin under `/portal/`, with the sidebar groups the installed apps add.

![Admin home, dark theme](docs/screenshots/admin-home-dark.png)
**Dark theme**: unfold's light, dark and system themes; `SUPERAPP_SITE_NAME` in `.env` names the site.

## Create a project

```bash
django_superapp bootstrap-project   # creates the project from this template
django_superapp docs                # downloads the latest best practices to .superapp/docs/
```

Then add the shared apps (admin-portal, which brings email with it; authentication, tasks, backups, …) and your own
with `django_superapp add-app <name>`; `django_superapp update --all` keeps the project and the shared apps current.

## What is inside

- `superapp/settings.py`, `superapp/urls.py`: generic; each app extends them through its own `settings.py` and
  `urls.py` hooks, loaded in alphabetical order.
- `docker-compose.yml`: `web` (uvicorn on port 8080, bound to loopback), `postgres`, `redis`, and the Celery
  `worker` and `priority-worker` in the `workers` profile, which `make start-docker` enables when the tasks app is
  installed. Images are pinned by tag and digest.
- `Makefile`: `start-docker` (build, migrate, collectstatic, start), `web-bash`, `makemigrations`, `migrate`,
  `createsuperuser`, `lint` / `lint-local` (ruff), `lock` (`requirements.lock`), `security-scan` (trivy on every
  image), `check` (lint check and scan) and `hooks` (the commit-msg hook for Conventional Commits).
- `.env.example` and `.env.local.example`: every environment variable the settings read.
- File storage (`STORAGES` in `superapp/settings.py`): static files are public; uploads (media) are private and
  served through signed URLs that expire after an hour, from the S3_PRIVATE bucket (S3_PUBLIC without it), unless
  `S3_MEDIA_PUBLIC=true`. Without S3, uploads stay in `media/`, behind the same kind of signed links
  (`superapp/media.py`), which never let an upload run in the browser.
- A Content Security Policy, enforced (`SECURE_CSP` in `superapp/settings.py`, Django's own middleware): scripts only
  from the site, the static files on S3 (`static/` in the S3_PUBLIC bucket, never where media is) or with the request's
  nonce (`nonce="{{ csp_nonce }}"`), no inline handlers, no `eval`. The admin runs Alpine's CSP build, and the
  `ui-assets` image stage fails on an Alpine expression or inline script in any app's template that the policy would
  block. No page loads anything from another host (no CDN, no font service: GraphiQL and the API docs included), so a
  project runs without internet access; `manage.py check` reports a template or stylesheet that would
  (`admin_portal.E003`), and third-party files are vendored into an app's static folder (`vendor.json`).
- `AGENTS.md`: how a project is laid out and run, for people and coding agents.
- `.github/workflows/`: the release workflow (changelog and release from Conventional Commits on every merge to
  main) and the commit message check.
- `docs/SERVER_HARDENING.md` and `scripts/harden-host.sh`: hardening the server the stack runs on.
- `superapp/apps/health/`: the health component, copied into every new project and from then on updated as a shared
  app (`django_superapp update superapp/apps/health`). web's container health check asks its `/readyz`; `make
  health` runs every app's checks.

To bring the bundled health app to a newer release (in this template; projects update theirs themselves):
```bash
rm -rf superapp/apps/health
copier copy --trust --defaults --vcs-ref <version> https://github.com/superapp-labs/django-superapp-health.git superapp/apps/health
```

[CHANGELOG.md](CHANGELOG.md) lists the template's versions; their notes include the upgrade steps to do by hand after
`django_superapp update`.
