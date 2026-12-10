#!/bin/sh
# Compiles every locale/*/LC_MESSAGES/*.po under the current directory to .mo with GNU msgfmt (what Django's
# compilemessages does, without loading settings). Runs where gettext is installed: the image's builder stage, at
# build time (Dockerfile) and from `make compilemessages`. With a directory argument it also copies each .mo there,
# keeping its path.
set -e
copy_to="$1"
find . -path ./venv -prune -o -path ./.venv -prune -o -path '*/node_modules' -prune -o \
  -name '*.po' -path '*/LC_MESSAGES/*' -print | while read -r po; do
  msgfmt --check-format -o "${po%.po}.mo" "$po"
  if [ -n "$copy_to" ]; then
    mkdir -p "$copy_to/$(dirname "$po")"
    cp "${po%.po}.mo" "$copy_to/${po%.po}.mo"
  fi
done
