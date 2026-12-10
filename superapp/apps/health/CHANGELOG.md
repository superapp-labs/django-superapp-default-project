# Changelog

Generated on every merge to main from the commit messages: one file per version in `changelog/` (table below), and
the same notes on the GitHub release. Never edit these files by hand.

Every commit subject follows Conventional Commits, `type(scope)!: summary`, so it lands in the right section:

| Type | Section | | Type | Section |
|---|---|---|---|---|
| `feat` | Added | | `deprecate` | Deprecated |
| `fix` | Fixed | | `remove` | Removed |
| `perf`, `refactor`, `deps` | Changed | | `docs` | Documentation |
| `security` | Security | | `chore`, `ci`, `test`, `style`, `build` | left out |

Add a trailer line `Upgrade-note: <what a project must do by hand after updating>` for every manual step, and
`BREAKING CHANGE: <what breaks>` (or `!` after the type) when it breaks something. Versions: breaking → major (minor
while 0.x), `feat` → minor, anything else → patch; the pull request labels `release:minor` / `release:major` override.
Example:

    feat(admin): secret fields render masked

    Upgrade-note: list credential fields in secret_fields on each admin

After updating, read every version newer than the one you had and do each step under Upgrade notes. For a long
explanation that doesn't fit a commit, a pull request may also add `changelog/unreleased/<short-name>.md`.

| Version | Date | Pull request |
|---|---|---|
| [v0.1.0](changelog/v0.1.0.md) | 2026-12-09 | #1 |
