# Stocbay

Stocbay is a multi-business inventory and point-of-sale application. It uses a browser interface, a Python HTTP API, and SQLite for local development. Hosted deployments can use Supabase PostgreSQL.

## Features

- Separate business workspaces with owner, manager, staff, and viewer roles.
- Product catalog, stock adjustments, CSV/XLSX product and sales imports, and inventory CSV export.
- Sales entry with stock validation, per-line discounts, required notes for discounted sales, and sale history.
- Moving weighted-average stock costing; cost and profit details are restricted to owners and managers.
- Offline sales and eligible restocks queued in the browser and synchronized when connected.
- Printable reports and optional scheduled weekly/monthly email reports.
- Optional one-way Google Sheets snapshots.
- Render deployment configuration, Supabase PostgreSQL schema, and a guarded SQLite migration tool.

## Prerequisites

- Python 3.9 or newer for local use.
- A current browser with JavaScript and IndexedDB enabled. Offline features require the app to be served over HTTPS, except on localhost.
- Node.js 22 only if you want to run the frontend checks used by CI.
- Optional hosted database: a Supabase PostgreSQL connection string and the Python packages in `requirements.txt`.
- Optional Sheets export: Google Sheets API access, service-account credentials, and `requirements-sheets.txt`.

The local app uses Python's standard library and SQLite; no package installation is needed to launch it locally.

## Quick Start

### Windows

1. Install Python from [python.org](https://www.python.org/downloads/windows/) and enable **Add python.exe to PATH**.
2. Open PowerShell in the project folder and run `py app.py`.
3. Open <http://127.0.0.1:8000> and create a workspace and owner account.
4. Keep the terminal window open while using Stocbay. Press **Ctrl+C** in it to stop the server.

### macOS or Linux

```sh
python3 app.py
```

Then open <http://127.0.0.1:8000>. With SQLite selected, the app creates `inventory.db` beside `app.py` on first startup unless `INVENTORY_DB` selects another path. When `DATABASE_URL` is set, the app uses PostgreSQL instead. Treat database files as confidential business data.

## Configuration

The app loads a local `.env` file at startup without overriding variables already set in the process. Copy `.env.example` to `.env` for local configuration. Do not commit `.env`, database files, credentials, or real secrets.

| Variable | Default | Purpose |
| --- | --- | --- |
| `HOST` | `127.0.0.1` | Address for the local development server. Avoid exposing it on an untrusted network. |
| `PORT` | `8000` | Local development server port. Render supplies its own `PORT` to Gunicorn. |
| `INVENTORY_DB` | `inventory.db` beside `app.py` | SQLite database path. The report job must use the same file. |
| `DATABASE_URL` | Unset | PostgreSQL connection string. Set this for Supabase/hosted use; it takes precedence over SQLite. Keep it in the host's secret settings. |
| `APP_ENV` | `development` | Set to `production` for production behavior. |
| `REGISTRATION_ENABLED` | `1` | Allows new workspace registration. Set to `0` to disable public registration. |
| `SECURE_COOKIE` | `0` | Set to `1` only when served through correctly configured HTTPS. |
| `SITE_BASE_URL` | Unset | Public HTTPS origin used for payment callback URLs. Set it before enabling Paystack checkout. |
| `PAYSTACK_ENFORCE_SUBSCRIPTION` | `0` | Subscription gate is enforced only when this is enabled and `APP_ENV=production`. |
| `PAYSTACK_SECRET_KEY` | Unset | Paystack API secret. Store as a host secret; never expose it to browser code. |
| `PAYSTACK_WEBHOOK_SECRET` | Unset | Secret used to verify Paystack webhooks. |
| `PAYSTACK_PLAN_BASIC_MONTHLY` / `PAYSTACK_PLAN_BASIC_ANNUALLY` | Unset | Paystack plan codes for Basic billing intervals. |
| `PAYSTACK_PLAN_STANDARD_MONTHLY` / `PAYSTACK_PLAN_STANDARD_ANNUALLY` | Unset | Paystack plan codes for Standard billing intervals. |
| `PAYSTACK_PLAN_PREMIUM_MONTHLY` / `PAYSTACK_PLAN_PREMIUM_ANNUALLY` | Unset | Paystack plan codes for Premium billing intervals. |
| `PAYSTACK_PLAN_SINGLE_MONTHLY` / `PAYSTACK_PLAN_SINGLE_ANNUALLY` | Unset | Legacy aliases for Standard plan codes. |
| `PAYSTACK_PLAN_MULTI_MONTHLY` / `PAYSTACK_PLAN_MULTI_ANNUALLY` | Unset | Legacy aliases for Premium plan codes. |
| `REPORT_TIMEZONE` | `Africa/Lagos` | IANA timezone used by manual and scheduled reports. |
| `REPORT_CURRENCY` | Unset | Optional three-letter currency label for email reports. It does not convert amounts; set it only if all businesses use that currency. |
| `REPORT_SMTP_HOST` | Unset | SMTP hostname for scheduled report email. |
| `REPORT_SMTP_PORT` | Unset | SMTP port, commonly `587` for STARTTLS or `465` for SSL. |
| `REPORT_SMTP_TLS` | `starttls` | SMTP security mode: `starttls` or `ssl`. |
| `REPORT_SMTP_USERNAME` / `REPORT_SMTP_PASSWORD` | Unset | SMTP credentials. Keep them in the protected report environment file. |
| `REPORT_FROM_EMAIL` | Unset | Verified sender address for scheduled reports. |
| `STOCBAY_REPORT_ENV` | `/etc/stocbay/report.env` | Optional path to the protected settings file loaded by `ops/weekly-report.sh`. The previous `STOCKROOM_REPORT_ENV` name remains supported. |
| `STOCBAY_PYTHON` | `python3` | Optional Python executable override for the report wrapper. The previous `STOCKROOM_PYTHON` name remains supported. |
| `SHEETS_MAPPING_FILE` | Unset | Path to the operator-managed JSON mapping of company IDs to dedicated spreadsheet IDs. |
| `GOOGLE_APPLICATION_CREDENTIALS` | Unset | Path to Google credentials used by optional Sheets export. Keep the file outside the repository. |

The report CLI reads environment variables directly; it does not load the app's `.env`. Use `ops/report.env.example` as the template for its protected configuration.

## Developer Documentation

- [Documentation index](docs/README.md)
- [Development setup and change guide](docs/development/README.md)
- [Architecture and code map](docs/architecture/README.md)
- [Testing guide](docs/testing/README.md)
- [Contribution workflow](CONTRIBUTING.md)
- [Operations and deployment runbook](RUNBOOK.md)
- [Everyday user guide](USER_GUIDE.md)

Browser storage and synchronization retain their original internal keys so existing theme preferences and offline queues continue to work after the name change. These keys do not affect the product name.

## Deployment notes

For hosted use, configure `DATABASE_URL` with PostgreSQL; the Render service is configured to refuse local SQLite storage. Free hosting tiers can sleep, have ephemeral app storage, or pause inactive databases. A scheduled database cleanup job is maintenance and does not keep the web service awake. Review [RUNBOOK.md](RUNBOOK.md) for migration, backups, SMTP, Sheets, and deployment limitations. This repository has not had an independent production security audit.

## Contributing

Before changing behavior, read the [architecture guide](docs/architecture/README.md) and [change guide](docs/development/README.md). Make a focused change, add or update tests when behavior changes, and run the relevant checks in the [testing guide](docs/testing/README.md). Keep documentation and `.env.example` files in sync with code changes. Never commit secrets, production data, or generated database files.

Pull requests to `main` run GitHub Actions checks defined in `.github/workflows/ci.yml`. The Render Blueprint in `render.yaml` deploys after configured checks pass. Hosted deployment, migration, backup, and operational limitations are documented in [RUNBOOK.md](RUNBOOK.md).

## Repository Layout

```text
app.py                         HTTP API, authentication, authorization, transactions
database.py                    SQLite/PostgreSQL connection adapter
reports.py                     Report generation and scheduled email CLI
spreadsheet_import.py          CSV/XLSX parsing and validation
sheets.py                      Optional Google Sheets snapshot exporter
wsgi.py                        WSGI adapter used by Gunicorn
templates/                     HTML page shell
static/                        Browser app, styles, service worker, offline storage
tests/                         Python and JavaScript automated tests
ops/                           Report scheduler examples and environment template
supabase/migrations/           PostgreSQL schema migrations
supabase/cron.sql              Optional database housekeeping job
docs/                          Developer documentation
```
