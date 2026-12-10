# Architecture and code map

## Runtime shape

Stocbay is a single-page browser application backed by a Python API. Local startup uses Python's `ThreadingHTTPServer` and SQLite. Hosted startup uses Gunicorn through the WSGI adapter in `wsgi.py` and a PostgreSQL database when `DATABASE_URL` is set.

```text
Browser
  templates/index.html
  static/app.js ── static/offline.js ── IndexedDB queue
       │ HTTPS/HTTP requests                         │ queued writes
       └──────────────────────┬──────────────────────┘
                              ▼
                    app.py: Handler routes
                    auth, roles, validation,
                    transaction boundaries
                              │
                database.py connection adapter
                      ┌───────┴────────┐
                    SQLite        PostgreSQL
                                  Supabase
```

The service worker (`static/sw.js`) caches the application shell for offline startup. It does not synchronize devices directly; the server is the authority for confirmed data.

## Module map

| Path | Responsibility |
| --- | --- |
| `app.py` | API routes, authentication/session handling, authorization, SQLite schema upgrades, product/sale operations, and local server startup. |
| `database.py` | SQLite/PostgreSQL connection layer and SQL compatibility helpers. |
| `wsgi.py` | Adapts incoming WSGI requests to the existing handler for Gunicorn. |
| `static/app.js` | UI rendering, form handling, local state, API requests, and synchronization orchestration. |
| `static/offline.js` | Browser-local database and queued offline operations. |
| `static/sw.js` | Application shell cache and service-worker lifecycle. |
| `templates/index.html` | Single-page app structure and dialogs. |
| `static/styles.css` | Theme tokens, component styles, responsive behavior, and reduced-motion support. |
| `spreadsheet_import.py` | CSV/XLSX parsing, header normalization, and row validation. |
| `reports.py` | Manual/scheduled report calculations and SMTP delivery CLI. |
| `sheets.py` | Optional company-scoped Google Sheets export. |
| `migrate_sqlite_to_postgres.py` | Guarded one-way transfer into PostgreSQL. |
| `supabase/migrations/` | PostgreSQL schema evolution. |
| `ops/` | Example scheduler and protected report configuration template. |
| `tests/` | Python backend and Node frontend/browser contract tests. |

## Request and data flow

1. The browser sends requests to `/api/...` and includes its session cookie. Mutations also carry a CSRF token.
2. `app.py` resolves the authenticated user and current business membership. Queries and writes include the current company ID.
3. The API validates input and applies related database changes transactionally. A sale and its stock movements are committed together.
4. The browser refreshes confirmed records after server responses. While offline, supported sales and restocks are saved to IndexedDB and replayed in order after reconnecting.
5. Reports use server-confirmed records. Scheduled report emails run as a separate process and access the same SQLite file; they do not keep a web service or database awake.

## Roles and sensitive data

- Owner: manage products, stock, sales, teammates, businesses, and billing; see financial data.
- Manager: manage products and stock, record sales, use reports, and see financial data.
- Staff: record sales and view inventory/sales; cost and profit fields are not returned by product/sales APIs.
- Viewer: read inventory and sales; cost and profit fields are not returned by product/sales APIs.

The browser hides role-specific controls for usability, but the API must enforce each permission. When adding a sensitive field, review API payloads, CSV/Sheets exports, cached browser state, and reports, not only the rendered page.

## Important invariants

- Every tenant-owned database query must be scoped to the active company.
- Stock cannot become negative through a confirmed sale. Sale and stock updates remain atomic.
- Offline writes carry stable product identity and idempotency keys; do not replay an ambiguous request as a new transaction.
- Money is stored as integer hundredths. Unknown cost is not equivalent to zero.
- Historical sale cost is a snapshot. Changing a product's current cost must not rewrite past sales.
- PostgreSQL and SQLite schemas must stay aligned for supported features.
