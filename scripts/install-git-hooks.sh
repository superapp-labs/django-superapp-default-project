#!/bin/bash
# Points git at the versioned hooks in scripts/git-hooks (core.hooksPath): commit-msg checks the Conventional Commits
# subject. Run by `make hooks`, `make install-requirements` and `make start-docker`.
# Idempotent; does nothing outside a git work tree, and never replaces hooks that are already set up another way.
set -euo pipefail

cd "$(dirname "$0")/.."
command -v git >/dev/null 2>&1 || exit 0
git rev-parse --is-inside-work-tree >/dev/null 2>&1 || exit 0

# Relative to the repository root, where git runs hooks: the project may sit in a subfolder.
wanted="$(git rev-parse --show-prefix)scripts/git-hooks"
current=$(git config --get core.hooksPath || true)
[ "$current" = "$wanted" ] && exit 0

if [ -n "$current" ]; then
  echo "!!! git hooks: core.hooksPath is already '${current}', so ${wanted} (the commit message check) is not" \
       "active. Call it from your hooks, or run: git config core.hooksPath ${wanted}"
  exit 0
fi
hooks_dir=$(git rev-parse --path-format=absolute --git-path hooks 2>/dev/null || git rev-parse --git-path hooks)
own_hooks=$(find "$hooks_dir" -maxdepth 1 -type f ! -name '*.sample' 2>/dev/null | sed 's|.*/||' | paste -sd ' ' -)
if [ -n "$own_hooks" ]; then
  echo "!!! git hooks: ${hooks_dir} has hooks of its own (${own_hooks}); core.hooksPath would turn them off." \
       "Move them to ${wanted}, then run: make hooks"
  exit 0
fi

chmod +x scripts/git-hooks/*
git config core.hooksPath "$wanted"
echo "git hooks: core.hooksPath = ${wanted} (commit-msg: Conventional Commits)"
