SHELL := /bin/bash
# Before .env.local can set it: a COMPOSE_PROJECT_NAME from the environment or the make command line (see below).
COMPOSE_PROJECT_NAME_GIVEN := $(if $(filter environment% command%,$(origin COMPOSE_PROJECT_NAME)),$(COMPOSE_PROJECT_NAME))
ifneq ("$(wildcard .env.local)","")
include .env.local
export $(shell sed 's/=.*//' .env.local)

# Update PATH variable
PATH := $(shell sed -n 's/^PATH=//p' .env.local):$(PATH):/home/linuxbrew/.linuxbrew/bin:/home/linuxbrew/.linuxbrew/sbin
endif

# A linked git worktree (git worktree add) is a compose project of its own. Compose names containers, volumes, networks
# and the images it builds after COMPOSE_PROJECT_NAME (.env, .env.local) or the folder, and a worktree has the same of
# both as the main checkout: make lint, security-scan or start-docker there reached or retagged the main checkout's
# stack. Here the name gets _wt_ and a hash of the worktree's path, unless COMPOSE_PROJECT_NAME comes from the
# environment or the make command line (also how recursive make calls keep it). The main checkout (and a submodule)
# is left exactly as before.
GIT_DIR_REAL := $(shell d=$$(git rev-parse --git-dir 2>/dev/null) && cd "$$d" && pwd -P)
GIT_COMMON_DIR_REAL := $(shell d=$$(git rev-parse --git-common-dir 2>/dev/null) && cd "$$d" && pwd -P)
ifneq ($(GIT_DIR_REAL),$(GIT_COMMON_DIR_REAL))
ifneq ($(COMPOSE_PROJECT_NAME_GIVEN),)
export COMPOSE_PROJECT_NAME := $(COMPOSE_PROJECT_NAME_GIVEN)
else
COMPOSE_BASE_NAME := $(or $(COMPOSE_PROJECT_NAME),$(shell sed -n 's/^COMPOSE_PROJECT_NAME=//p' .env 2>/dev/null),$(notdir $(CURDIR)))
COMPOSE_WORKTREE_ID := $(shell printf '%s' '$(CURDIR)' | git hash-object --stdin | cut -c1-8)
export COMPOSE_PROJECT_NAME := $(shell printf '%s' '$(COMPOSE_BASE_NAME)' | tr 'A-Z' 'a-z' | tr -c 'a-z0-9_-' '_')_wt_$(COMPOSE_WORKTREE_ID)
endif
endif

# The compose project this checkout uses.
compose-project:
	@echo "$${COMPOSE_PROJECT_NAME:-$$(sed -n 's/^COMPOSE_PROJECT_NAME=//p' .env 2>/dev/null)}"

venv: venv/touchfile

venv/touchfile: requirements.txt
	test -d venv || virtualenv venv
	touch venv/touchfile

install-requirements: venv/touchfile
	@./scripts/install-git-hooks.sh
	. venv/bin/activate && ./scripts/generate-requirements.sh \
		| python scripts/apply-lock.py requirements.lock venv/constraints.txt > venv/requirements.txt \
		&& pip install -r venv/requirements.txt -c venv/constraints.txt; \
	cd superapp/apps/admin_portal/tailwind && npm install

# Pins every package the image installs, transitive ones included: resolves the requirements of the project and all
# its apps without the old lock and writes requirements.lock. Commit it. Run after changing any requirements.txt.
lock:
	DOCKER_BUILDKIT=1 docker build --target lock --build-arg IGNORE_LOCK=true --output type=local,dest=. .
	@echo "requirements.lock written; commit it and run make security-scan."

setup-sample-env:
	cp .env.local.example .env.local;
	cp .env.example .env;

web-bash:
	docker-compose exec -ti web bash

# The Celery workers (compose profile "workers") start only when the tasks app is installed.
DOCKER_COMPOSE_PROFILES := $(if $(wildcard superapp/apps/tasks),--profile workers,)

logs:
	docker-compose $(DOCKER_COMPOSE_PROFILES) logs -f -n 1000

web-logs:
	docker-compose logs -f web -n 1000

worker-logs:
	docker-compose $(DOCKER_COMPOSE_PROFILES) logs -f worker priority-worker -n 1000

# Every health check of every app (health app): status, time, what is wrong and the next step; exits 1 when not ready.
health:
	docker-compose exec web python manage.py health --all

# Host firewall (ufw: SSH only, plus ALLOW_PORTS) and checks that container ports are loopback-bound and containers
# are healthy. Idempotent; run on every server. PUBLIC_URL=https://... adds an end-to-end check.
# See docs/SERVER_HARDENING.md.
harden-host:
	sudo SSH_PORT="$(SSH_PORT)" ALLOW_PORTS="$(ALLOW_PORTS)" PRIVATE_PORTS="$(PRIVATE_PORTS)" PUBLIC_URL="$(PUBLIC_URL)" \
		./scripts/harden-host.sh

# Migrations and collectstatic run once per deploy here, not in every container's entrypoint. Build, migrate (with the
# new image; `run` starts web's dependencies first), then start: on a fresh database the workers started before
# migrate, Celery beat crashed on its missing tables and the worker ran without beat until restarted.
start-docker:
	@./scripts/install-git-hooks.sh
	$(MAKE) compilemessages
	$(MAKE) ui-css
	docker-compose $(DOCKER_COMPOSE_PROFILES) build
	docker-compose run --rm web ./scripts/run-migrations.sh
	docker-compose $(DOCKER_COMPOSE_PROFILES) up -d

force-start-docker:
	@./scripts/install-git-hooks.sh
	$(MAKE) compilemessages
	$(MAKE) ui-css
	docker-compose $(DOCKER_COMPOSE_PROFILES) build
	docker-compose run --rm web ./scripts/run-migrations.sh
	docker-compose $(DOCKER_COMPOSE_PROFILES) up -d --force-recreate

# Known CVEs in what ships: builds the web image and scans its OS packages, Python packages and files with trivy
# (local binary or the pinned Docker image), with a vulnerability DB at most 6 hours old (downloaded first when older).
# Fails on CRITICAL/HIGH findings that have a fix; accepted risks go into .trivyignore.yaml with a reason and an expiry.
# Run it after every dependency or Dockerfile change.
security-scan:
	./scripts/security-scan.sh

docs:
	./scripts/superapp-docs.sh --refresh

# Lint (read-only, no running stack needed) and the security scan.
check: lint-check security-scan

# Installs the versioned git hooks (scripts/git-hooks): commit-msg checks the Conventional Commits subject the
# changelog is generated from. make install-requirements and make start-docker run it too. Idempotent.
hooks:
	@./scripts/install-git-hooks.sh

stop-docker:
	docker-compose $(DOCKER_COMPOSE_PROFILES) stop

destroy-docker:
	docker-compose $(DOCKER_COMPOSE_PROFILES) stop
	docker-compose $(DOCKER_COMPOSE_PROFILES) down -v

makemigrations:
	docker-compose run web python3 manage.py makemigrations

migrate:
	docker-compose run web python3 manage.py migrate

createsuperuser:
	docker-compose run web python3 manage.py createsuperuser

# The admin theme's stylesheet with the Tailwind classes of every template under superapp/ (Dockerfile ui-assets
# stage, Node only there), written to superapp/static/admin_portal/theme/ui.css (git-ignored): compose mounts the
# working tree over /app, so the file must be there too. start-docker runs it; run it after changing templates.
ui-css:
	docker build --quiet --target ui-css --output type=local,dest=superapp/static/admin_portal/theme . >/dev/null
	@# The exporter creates the folders for its own user only: the containers' user must read them.
	chmod 755 superapp/static/admin_portal superapp/static/admin_portal/theme
	find superapp/static/admin_portal/theme -type f -exec chmod 644 {} +

collectstatic:
	docker-compose exec web python3 manage.py collectstatic --no-input

start-tailwind-watch:
	cd superapp/apps/admin_portal/tailwind; \
	npm run tailwind:watch

list_all_permissions:
	docker-compose exec web python3 manage.py list_all_permissions

list_all_urls_patterns:
	docker-compose exec web python3 manage.py list_all_urls_patterns

# gettext lives only in the image's builder stage: translations run in a throwaway container from it, with the project
# mounted, so the .mo files land in the working tree (which compose mounts over /app).
BUILDER_IMAGE := $(or $(COMPOSE_PROJECT_NAME),$(shell sed -n 's/^COMPOSE_PROJECT_NAME=//p' .env 2>/dev/null),superapp)-builder
BUILDER_RUN = docker build --quiet --target builder -t $(BUILDER_IMAGE) . >/dev/null && \
	docker run --rm --user "$$(id -u):$$(id -g)" -v "$(CURDIR):/app" -w /app $(BUILDER_IMAGE)

makemessages:
	mkdir -p site-packages
	ln -s venv/lib/python3.13/site-packages/unfold site-packages/unfold
	ln -s venv/lib/python3.13/site-packages/django site-packages/django
	$(BUILDER_RUN) --env-file .env python manage.py makemessages -l ro -l en -i venv -s
	rm -rf site-packages

compilemessages:
	$(BUILDER_RUN) ./scripts/compile-messages.sh

generate_django_translations:
	docker-compose exec web python3 manage.py generate_django_translations

generate_material_variant_prices:
	docker-compose exec web python3 manage.py generate_material_variant_prices

generate_translation_values:
	docker-compose exec web python3 manage.py generate_translation_values


create-fixtures:
	docker-compose exec web python3 manage.py dumpdata --natural-foreign --natural-primary --indent 2 --output fixtures/fixtures.json

load-fixtures:
	docker-compose exec web python3 manage.py loaddata \
		fixtures/fixtures

# In a throwaway container of this checkout (no running stack needed, never another checkout's container).
lint:
	@echo "Running ruff linter..."
	docker-compose run --rm --no-deps web ruff check . --fix
	@echo "Running ruff formatter..."
	docker-compose run --rm --no-deps web ruff format .
	@echo "Linting complete!"

lint-check:
	docker-compose run --rm --no-deps web sh -c "ruff check . && ruff format --check ."

lint-local:
	@echo "Running ruff linter locally..."
	. venv/bin/activate && ruff check . --fix
	@echo "Running ruff formatter locally..."
	. venv/bin/activate && ruff format .
	@echo "Linting complete!"
