# AGENTS.md

This is a Django project built on django-superapp. The project itself is a thin shell: every feature lives in an app
under `superapp/apps/<app>/`, and each app plugs itself into the project's settings and URLs. Shared apps (admin
portal, which brings email with it; authentication, tasks, backups, …) are copies of component repos, kept up to date
with `django_superapp update`.

## Running things

Everything runs in Docker through the Makefile, because settings read the container's environment and services
(PostgreSQL, Redis, Celery):

- `make start-docker` builds the images, runs `scripts/run-migrations.sh` (migrate + collectstatic), then starts the
  stack. Code changes need a rebuild with it.
- `make web-bash`, `make web-logs`, `make makemigrations`, `make migrate`, `make createsuperuser`.
- `make health` runs every app's health checks (the health app); `/readyz` runs the critical ones for probes.
- Other management commands: `docker-compose exec web python manage.py <command>`.
- `make lint` runs `ruff check --fix` and `ruff format` in the web container; `make lint-local` does the same from the
  project venv (`make install-requirements`). Run one before committing. Settings live in `pyproject.toml`
  (line length 120, double quotes, `superapp` sorted as first-party).
- `make check` runs the lint check and `make security-scan`.
- In a git worktree of the project, make uses a compose project of its own (`make compose-project` prints it), so it
  never reaches the main checkout's containers or images.
- Commit subjects follow Conventional Commits, `type(scope)!: summary` (`CHANGELOG.md` lists the types); add an
  `Upgrade-note: …` line for every manual step a project must do after updating. The changelog is generated from
  the commits on merge: never edit it by hand.

## Dependencies and CVEs

Every version is exact: `==X.Y.Z` in `requirements.txt`, images by tag and digest (`Dockerfile`,
`docker-compose.yml`), and `requirements.lock` pins the rest. After changing any `requirements.txt` run `make lock`
and commit the lock.

`make security-scan` builds the web image and scans it and every other compose image with trivy (OS packages,
Python packages, secrets). It does not run in GitHub; run it:

- when you add or upgrade a library or change the `Dockerfile` or `docker-compose.yml`;
- at the end, before contributing (before pushing, opening or updating a pull request);
- before every deployment.

CRITICAL and HIGH findings with a fix fail the scan. Fix each one before going on, by upgrading the package or
bumping the image's tag and digest, or accept it in `.trivyignore.yaml` with a `statement` (why) and an `expired_at`
date. Never silence a finding without both.

## Best practices

The latest django-superapp best practices are downloaded to `.superapp/docs/` at the start of every agent session
(`make docs` refreshes them by hand). Read `.superapp/docs/llms.txt`, the index, and open the pages it links before
building or changing an app.

## How an app is laid out

Create a new app with `django_superapp add-app <name>`: it sets up the app from the app template and prints a
checklist (rename the example, `make makemigrations`, tests, sidebar permission). Follow it.

Apps are discovered automatically: every package in `superapp/apps/` is loaded, in alphabetical order. An app adds
itself through hooks in its own files; the project's `superapp/settings.py` and `urls.py` stay generic.

| To … | Do it like this |
|---|---|
| register the app and its settings | `settings.py`: `def extend_superapp_settings(main_settings): main_settings["INSTALLED_APPS"] += ["superapp.apps.<app>"]` |
| add URLs | `urls.py`: `extend_superapp_urlpatterns(main_urlpatterns)` for site URLs, `extend_superapp_admin_urlpatterns(main_admin_urlpatterns)` for admin pages |
| store something | A model in `models/<model_name>.py`, exported from `models/__init__.py` |
| store a file | A `FileField` on the default storage: the file is private and its `url()` a signed link that expires after an hour (on S3 and on local disk alike; never build a link from `MEDIA_URL`), so show it only to users who may see the record |
| show it in the admin | `admin/<model_name>.py`: `@admin.register(Model, site=superapp_admin_site)` on a `SuperAppModelAdmin` subclass; `autocomplete_fields` for relations; credential fields in `secret_fields` |
| add a sidebar entry | `UNFOLD["SIDEBAR"]["navigation"]` in the app's `settings.py`, each item with a `permission` callable |
| add a custom admin page | A `{"path", "view", "name"}` entry in `extend_superapp_admin_urlpatterns`; it renders inside the admin with the sidebar |
| put business logic somewhere | `services/<service_name>.py`; views and admin actions only call services |
| run work in the background | A Celery task in `tasks/<task_name>.py` |
| check an external dependency (API, broker, bucket) | `health.py`: `@check("<name>", _("Title"), timeout=1)` (from `superapp.apps.health`) returning `Finding.ok/warn/fail/skipped(message, next_step)`; fast and read-only, `critical=True` only when the site can't work without it |
| react to a save | `signals/<model_name>.py`, imported from the app's `AppConfig.ready()` |
| read configuration | Environment variables, read only in a `settings.py`; document each one in `.env.example` and `.env.local.example` |
| add a dependency | The app's own `requirements.txt`, pinned `==X.Y.Z`; then `make lock` |
| show text to users | Wrap it in `gettext_lazy` / `gettext` (`_("…")`) |
| run JavaScript on a page | A static file, or `<script nonce="{{ csp_nonce }}">`; Alpine expressions the CSP build can run (logic in `Alpine.data` components). The enforced Content Security Policy blocks inline scripts without the nonce, inline handlers (`onclick=`) and `eval`, and the image build fails on them. Never load a file from another host (CDN, font service): vendor it into the app's static folder at an exact version (`vendor.json`); `manage.py check` fails otherwise (`admin_portal.E003`) |

Keep each package's `__init__.py` exports current. Migrations come from `make makemigrations`; an applied migration is
only edited to fix a broken one.

## Shared apps

An app with a `.copier-answers.yml` is a copy of a component repo (`_src_path` names it). Local edits to the copy
conflict on every update, so:

- Configure it through settings instead of editing it (for example `SUPERAPP_SITE_NAME` in `.env` names the admin).
- Update with `django_superapp update superapp/apps/<app>`, or `django_superapp update --all` for the project root and
  every app. It prints the template's and the apps' Upgrade notes since the old version: do every item before
  committing. Conflicts are marked inline (or as `*.rej` files); it says how to finish. Never call copier directly.
- Fix and extend shared apps in their component repo. To send a generic change made here back, run
  `django_superapp contribute superapp/apps/<app>`; it offers only this project's own edits and remembers what stays
  local.
- Code that only this project needs belongs in one of the project's own apps.
- Migrations: the app's `superapp.yml` says who owns them. `migrations: shipped`: the app ships them; apply them with
  `make migrate` and never generate migrations for that app here. `migrations: project`: its models depend on this
  project (a tenant foreign key, fields that exist only with another app), so the project generates them with
  `make makemigrations` after adding or updating the app and commits them; `django_superapp update` never touches
  that app's `migrations/` and says when to run it.

## Never commit

`.env` files, credentials, media, database dumps or backups. They are git-ignored; keep it that way.
