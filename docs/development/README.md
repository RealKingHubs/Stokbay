# Development workflow

## Local setup

Core local development uses Python 3.9+ and the Python standard library. SQLite is created automatically. You do not need Node.js to run the app; Node.js 22 is used for frontend checks.

1. Create a branch for the change.
2. Start Stocbay with `py app.py` on Windows or `python3 app.py` on macOS/Linux.
3. Open <http://127.0.0.1:8000> and use a disposable local database when testing changes that may alter data.
4. Read the affected modules in the [code map](../architecture/README.md) and check related tests before editing.

For optional PostgreSQL development, install `requirements.txt` and set `DATABASE_URL` to a development Supabase/PostgreSQL database. Startup applies the checked-in schema migrations. Never use a production database for local experiments.

## Change workflow

1. **Describe the behavior.** Note which roles can perform it, what happens online/offline, how errors appear, and whether saved data changes.
2. **Trace the full path.** Follow the browser event in `static/app.js`, the route in `app.py`, and the persistence code in `database.py` or `reports.py` as applicable.
3. **Check authorization at the server.** Hiding a button is not access control. Require the appropriate role in the API route and avoid returning restricted fields to unauthorized roles.
4. **Preserve data invariants.** Keep stock updates, sale lines, cost snapshots, and audit/history rows transactionally consistent. Review SQLite and PostgreSQL behavior when touching SQL.
5. **Cover behavior.** Add or update automated tests for changed logic and error paths. Use the commands in [the testing guide](../testing/README.md).
6. **Update docs/config.** Keep README tables, examples, and operations/user guides consistent with the implementation.
7. **Review the diff.** Check for secrets, database files, unrelated formatting changes, and accidental destructive operations.

## Where changes belong

| Change | Primary files |
| --- | --- |
| API route, authentication, role checks, sale/product behavior | `app.py` |
| SQLite/PostgreSQL query compatibility | `database.py` |
| PostgreSQL table or index change | `supabase/migrations/` and SQLite setup/migration code in `app.py` |
| Browser interactions, client state, rendering, offline queue | `static/app.js`, `static/offline.js` |
| Page structure and accessible labels | `templates/index.html` |
| Visual design, responsive layout, themes | `static/styles.css` |
| Offline cache and app-shell behavior | `static/sw.js`, `static/offline.js` |
| CSV/XLSX import rules | `spreadsheet_import.py`, `app.py`, import fixtures/tests |
| Report math and scheduled email delivery | `reports.py` |
| Google Sheets export | `sheets.py`, `requirements-sheets.txt` |
| Render startup and hosted environment | `wsgi.py`, `render.yaml`, `RUNBOOK.md` |
| Runtime and test dependencies | `requirements.txt`, `requirements-sheets.txt`, CI workflow |

## Data and migrations

- SQLite is the local default. `INVENTORY_DB` selects a different file.
- When `DATABASE_URL` is set, the app uses PostgreSQL. `database.py` translates the small DB-API subset used by the app; keep SQL portable or account for adapter behavior.
- PostgreSQL migrations are ordered, numbered SQL files in `supabase/migrations/`. Make migrations safe to apply during startup and compatible with existing rows.
- The SQLite schema and upgrade path live in `app.py`. A change to a table may require an explicit SQLite upgrade path as well as a PostgreSQL migration.
- Treat monetary values as integer hundredths. Keep unknown values distinct from zero.
- The SQLite-to-PostgreSQL tool is intentionally one-way and refuses to merge into a non-empty target. Follow [RUNBOOK.md](../../RUNBOOK.md) before migration.

## Secrets and private data

`.env`, database files, user exports, SMTP configuration, Google credentials, and report previews may contain secrets or business data. They should not be committed, attached to issues, or copied into test fixtures. Use synthetic data for tests and support examples.
