# Contributing

This guide is for changes to the Stocbay codebase. It assumes a working copy of the repository and a supported Python installation.

## Before editing

1. Read [the development guide](docs/development/README.md) and [the architecture guide](docs/architecture/README.md).
2. Identify the user-visible behavior, affected API routes, roles, offline behavior, and data that must remain compatible.
3. Check the working tree before editing. Keep unrelated user changes intact.

## Make a change

- Keep changes focused and follow the existing module boundaries.
- For behavior changes, update or add a regression test under `tests/`.
- For new configuration, update `.env.example` or `ops/report.env.example` with safe placeholders and update the README configuration table.
- For schema changes, update both `app.py`'s SQLite schema/migration path and the corresponding PostgreSQL migration in `supabase/migrations/`. Keep existing installations upgradeable.
- For UI changes, consider the desktop and narrow-screen layouts, dark/light/system themes, roles, loading/error/empty states, and offline/online transitions.
- Update `USER_GUIDE.md`, `RUNBOOK.md`, or `docs/` when the workflow or operational behavior changes.

## Verify

Run the relevant commands from [the testing guide](docs/testing/README.md). CI runs the complete Python suite, frontend tests, and JavaScript syntax checks on pushes and pull requests to `main`.

Do not run destructive migrations or tests against a database containing real business data. Use a disposable database path, for example:

```sh
mkdir -p .test-tmp
INVENTORY_DB=.test-tmp/dev-check.db python app.py
```

On PowerShell:

```powershell
New-Item -ItemType Directory -Force .test-tmp
$env:INVENTORY_DB = "$PWD\.test-tmp\dev-check.db"
py app.py
```

## Commit and pull request

- Use a short commit subject that describes the change.
- Include the reason for the change, behavior affected, and verification performed in the pull request description.
- Call out schema changes, new environment variables, data compatibility concerns, and deployment steps.
- Do not include `.env`, secrets, user databases, generated reports, or service-account credentials.
