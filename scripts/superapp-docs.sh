#!/usr/bin/env bash
# Downloads the latest django-superapp best practices into .superapp/docs and prints the index (.superapp/docs/llms.txt).
# Runs at the start of every coding agent session (.claude/settings.json) and from `make docs`; never fails the caller.
cd "$(dirname "$0")/.." || exit 0
args=("$@")
for cli in venv/bin/django_superapp .venv/bin/django_superapp "$(command -v django_superapp 2>/dev/null)" "$HOME/.local/bin/django_superapp"; do
    if [ -n "$cli" ] && [ -x "$cli" ]; then
        if "$cli" docs --help >/dev/null 2>&1; then
            "$cli" docs "${args[@]}" || true
            exit 0
        fi
        old_cli=1
    fi
done
if [ -n "${old_cli:-}" ] && [ ! -f .superapp/docs/llms.txt ]; then
    echo "The installed django_superapp is too old to download the latest best practices." \
        "Update it (make install-requirements), then run 'make docs'."
    exit 0
fi
if [ -f .superapp/docs/llms.txt ]; then
    cat .superapp/docs/llms.txt
else
    echo "django_superapp is not installed here, so the latest best practices could not be downloaded." \
        "Run 'make install-requirements' (or pipx install django-superapp), then 'make docs'."
fi
exit 0
