# Testing guide

## Prerequisites

- Python 3.9+ for the Python suite and app syntax checks.
- Node.js 22 for the frontend checks used by CI.
- No npm packages are required; frontend tests use Node's built-in test runner.
- Install `requirements.txt` for CI-equivalent dependency setup or PostgreSQL/Render dependencies. Local SQLite startup itself uses only the standard library.

## Run the CI checks

From the repository root:

```sh
python -m pip install -r requirements.txt
python -m unittest discover -s tests -p 'test_*.py' -v
node --test tests/frontend-*.cjs
node --check static/app.js
node --check static/offline.js
node --check static/sw.js
```

GitHub Actions runs these checks on pushes and pull requests to `main` using Python 3.11 and Node.js 22. See `.github/workflows/ci.yml` for the authoritative workflow.

## Test groups

- `tests/test_*.py`: API behavior, authorization, tenant boundaries, transactions, synchronization, importing, reports, costing, and migration-compatible behavior.
- `tests/frontend-*.cjs`: frontend contract and wording checks using Node's built-in runner.
- `tests/browser-*.cjs`: browser-oriented checks that may need a browser/runtime setup beyond the standard CI job; inspect each script's prerequisites before running.

## Safe test data

Never point a test at a database containing real company data. Use a dedicated temporary path. In PowerShell:

```powershell
New-Item -ItemType Directory -Force .test-tmp
$env:INVENTORY_DB = "$PWD\.test-tmp\local-check.db"
py -m unittest discover -s tests -p 'test_*.py' -v
Remove-Item Env:INVENTORY_DB
```

In macOS/Linux shells:

```sh
mkdir -p .test-tmp
INVENTORY_DB=.test-tmp/local-check.db python3 -m unittest discover -s tests -p 'test_*.py' -v
```

Some tests create temporary databases or use in-process HTTP servers. Let the test runner finish and inspect its final exit code. Do not delete temporary paths while a run is active.

## Manual checks for UI or workflow changes

Use a disposable local database and check the affected workflow in a browser:

1. Test as each relevant role, including an unauthorized direct API request where access control changed.
2. Check empty, success, validation-error, server-error, and narrow-screen states as applicable.
3. For offline-related changes, test queue persistence, reconnect, repeated synchronization, and a conflict response.
4. For data changes, confirm old records remain readable and test both a new database and a migrated database when relevant.
5. Confirm the developer console and server output contain no unexpected errors.

Manual verification complements automated tests; it is not a substitute for review or production security testing.

### Report and offline browser check

With a disposable local server running on port 18765, run `node tests/browser-reports.cjs` with Chromium and `puppeteer-core` installed. Environment variables: `BASE_URL`, `CHROME` (browser executable), `PUPPETEER_MODULE` (module name or absolute path), and optionally `REPORT_PDF` (path for a sample PDF). Do not point this script at a live site or real database. It creates a test business and records a restock and sale.
