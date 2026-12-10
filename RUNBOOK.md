# Stocbay operations runbook

## 1. Scope and deployment warning

The included application is a functional **starter** for evaluating multiple-company workflows. Server-side queries are company scoped. Local use defaults to SQLite; hosted use can connect to Supabase Postgres through the adapter. This project has not received an independent security review, a real-world penetration test, browser compatibility testing, load testing or a live Google Sheets test or live SMTP delivery test. Do not treat the free hosted trial as a reviewed production service for sensitive customer data.

The included `http.server` is a development server, not a hardened public application server. For a public multi-company service, engage a developer/security engineer to migrate to a production-supported web framework and server, put HTTPS and appropriate proxy/host validation in front, move to a managed transactional database such as PostgreSQL for higher concurrent write loads, implement robust per-client rate limiting, monitoring and backups, security headers, account recovery and email verification, audit logging, user/organization lifecycle management, legal/privacy controls, and review the isolation model. Conduct security and load tests before onboarding companies. Do not expose the default application directly to the internet or set `HOST=0.0.0.0` on an untrusted network.

SQLite serializes writers: the included test checks concurrent oversell protection on one server, but that is not a guarantee of throughput or scale. Avoid multiple app servers sharing a SQLite file over a network filesystem. Email addresses are globally unique. Owners can add separate businesses under one account on the Standard or Premium plan; existing accounts can also be invited to another company workspace. Authentication requires passwords; there is no MFA, email verification, password reset, owner transfer, or reactivation interface. Registering a company is public by default. Do not use this as a customer-facing SaaS without addressing these limitations.

### Free hosted trial: Render and Supabase

The repository includes a Render Free web-service manifest and a Supabase Postgres schema. Set `DATABASE_URL` in Render to the Supabase Postgres connection string from the Supabase project dashboard; never commit it. Render refuses to start with its temporary local SQLite file when deployed there. Local `py app.py` continues to use `inventory.db` by default. The hosted app uses Gunicorn, and startup applies the idempotent SQL in `supabase/migrations/`.

To move existing data, first deploy once so the Supabase schema is created. New registration is disabled by the Render manifest during this step. Stop all writes to the local app, sync all browser queues, back up `inventory.db`, and run `py migrate_sqlite_to_postgres.py --source inventory.db` from this folder with `DATABASE_URL` set in the PowerShell environment. The importer refuses a non-empty target, preserves product identities and IDs, checks row counts, and keeps the source file unchanged. Deploy again, confirm the migrated data is present, then enable `REGISTRATION_ENABLED=1` in Render if you want public sign-up. Check login, workspace separation, inventory, offline queue synchronization, sales, and reports with non-sensitive data.

This is a **free-tier trial**, not a reliability guarantee for business-critical records. Render Free sleeps after inactivity and has ephemeral local storage; Supabase Free may pause projects with too little database activity. Neither UptimeRobot nor a Supabase cron job guarantees that either service stays available. Offline sales remain in the browser until the hosted service wakes and accepts sync. Keep independent backups and expect cold starts or manual project resume. The included Supabase cron cleans expired sessions and old login-throttle rows; it is maintenance, not a keepalive guarantee.

The app still uses its own password/session implementation rather than Supabase Auth. The PostgreSQL migration retains that behavior. Account recovery, email verification, MFA, security review, monitoring, and tested backups are still required before handling customer data.

After the first successful start, open the Supabase SQL Editor and run `supabase/cron.sql` once to schedule cleanup of expired sessions and old login-throttle rows. The job is optional housekeeping; it is not a service keepalive, and it has no effect on browser-local offline queues. Supabase can still pause an inactive Free project.

## 2. Local startup

Prerequisite: Python 3.9 or later. On Windows, install Python with **Add python.exe to PATH** enabled, open PowerShell in the app folder, and run `py app.py`. Keep the terminal open while using Stocbay; press Ctrl+C there to stop it. On macOS or Linux, run `python3 app.py` from the app folder.

From a terminal on Windows, macOS or Linux, start the app in the extracted folder with:

```sh
python3 app.py
```

Open `http://127.0.0.1:8000`. Select **Create a workspace**, enter the company name, owner name, email and a password of at least 6 characters. Each registration creates an isolated company and its owner. In the workspace, the owner can add teammates via Team, record their initial password securely, and assign manager, staff or viewer roles. Owners can disable non-owner teammates; disabled sessions are invalidated.

### Multi-business accounts and Paystack

One account can switch between separate business workspaces. Each workspace has its own products, stock, sales, teammates and reports. The **Account**, **Businesses** and **Billing** pages are separate. New owner accounts receive a three-calendar-month Standard trial. Basic covers one owned business, Standard covers two to five, and Premium allows unlimited owned businesses. Paid plans support monthly or annual billing. Development permits testing several businesses without payment or plan limits. In production, Basic permits one owned business, Standard permits two to five, and Premium permits unlimited businesses. In-app tier changes are not enabled: cancel the existing recurring plan in Paystack first, then choose the replacement plan. Owners can delete an extra business from this page with a typed-name confirmation and explicit acknowledgement. Deletion permanently erases that workspace's inventory, sales, stock history, report delivery state and memberships; teammate accounts used only by that business are removed. Sync all devices before deleting. The last owned business cannot be deleted.

The app reads a local `.env` file when it starts. Copy `.env.example` to `.env` and keep the real file private. In Paystack, create six recurring plans: Basic, Standard and Premium, each monthly and annual. Put each plan code and the Paystack test secret key in `.env`. Set `SITE_BASE_URL` to the URL people use to open the app. The plan amounts shown in the app are fetched from Paystack; checkout is hosted by Paystack.

Set `PAYSTACK_WEBHOOK_SECRET` from Paystack's webhook signing-secret setting and configure the dashboard webhook URL as `https://your-domain/api/paystack/webhook`. The handler verifies the raw request body and signature before updating subscription status. For a localhost trial, complete checkout in the browser; Paystack cannot send webhooks directly to localhost. The webhook endpoint must be publicly reachable for recurring payment failures and subscription changes to update reliably. Development mode (`APP_ENV=development`, the default) always allows owners to create multiple businesses and use isolated workspaces without payment or plan limits, even if `PAYSTACK_ENFORCE_SUBSCRIPTION=1` was left in `.env`. Configured Paystack test keys can still exercise checkout. To require payment in a deployment, set `APP_ENV=production` and `PAYSTACK_ENFORCE_SUBSCRIPTION=1` only after all six plans, callbacks and webhooks are configured. New accounts can use inventory during the three-month Standard trial. After it expires, an active plan is required for inventory access; Basic allows one owned business, Standard allows two to five, and Premium has no business-count limit. Restart the server after changing `.env`. Test the full cycle with Paystack test mode before using live keys. Paystack subscriptions use plan codes and recurring intervals; the app initializes checkout with the selected plan and verifies the returned payment server-side. See [Paystack subscription setup](https://paystack.com/docs/payments/subscriptions/) and [webhook signature verification](https://paystack.com/docs/payments/webhooks/).

To change port or database (macOS/Linux):

```sh
export PORT=8080
export INVENTORY_DB="$HOME/stocbay-data/inventory.db"
mkdir -p "$(dirname "$INVENTORY_DB")"
python3 app.py
```

PowerShell equivalent:

```powershell
$env:PORT = '8080'
$env:INVENTORY_DB = "$HOME\stocbay-data\inventory.db"
New-Item -ItemType Directory -Force (Split-Path $env:INVENTORY_DB)
py app.py
```

`HOST` defaults to `127.0.0.1`; `PORT` defaults to `8000`; `INVENTORY_DB` defaults to `inventory.db` next to `app.py`. `REGISTRATION_ENABLED=0` disables new company registration; existing users can still log in. If you register a company and then disable registration, restart the server after changing the variable. Set `SECURE_COOKIE=1` only when running behind correctly configured HTTPS: the browser will not send a Secure cookie over plain HTTP.

Logins are throttled by source IP **and** email, with a 15-minute block after five failures. Behind a reverse proxy, all users may appear to come from the proxy's IP, so this basic limiter is not suitable for shared production deployment. Do not bypass it by blindly trusting forwarded IP headers.

## 3. Everyday procedures

- **Add stock:** Products → Add product. Give it a unique SKU within its company and enter how many items you have now, the price you sell each item for, what you paid for each item if known, and the number at which stock should be marked low. Leave an unknown purchase cost blank; do not enter zero unless zero is the actual cost.
- **Record stock received or corrections:** Products → Adjust / restock. Owners and managers can enter a positive restock while online or offline; it is saved on the device and synced in queue order. Negative corrections require an online connection and an empty queue. A server-side change that would make stock negative is rejected.
- **Record a sale:** Sales → New sale; select distinct products and quantities. Edit **Sold price / item** for a discount and add the required note. The displayed total uses the sold prices; the server rechecks price and availability at submission. All sale lines and stock movements commit together. The app does not collect payment.
- **View history:** Sales shows recorded sales; Overview shows recent stock changes. Movement history is limited to the most recent 100 in the API. Product deletion removes the product's movement history; products with sales cannot be deleted.
- **Manage access:** An owner uses Team to create a teammate or change their role. Disable access when someone leaves. Managers manage inventory and record sales; staff record sales; viewers read. All roles can view sales and inventory and download the inventory CSV. Cost price and profit are restricted to owners and managers in the UI, API responses, and CSV export.
- **Export inventory CSV:** use Export CSV. The file contains all company products, not sales. Escape values are used to mitigate spreadsheet formula injection.
- **Export to Google Sheets:** An owner selects Team → Export to Sheets after the operator has configured that company's spreadsheet as described below. The service must be able to access Google over HTTPS.

## 4. Google Sheets: one-way snapshots

**The database remains the source of truth.** Sheets is optional, one-way and manually triggered; editing a spreadsheet does not change the application. Each export replaces all values on tabs named exactly **Inventory** and **Sales** in that company's mapped sheet. Other tabs are not cleared. The Sales tab has one row per sale item, so the sale total repeats for multi-item sales; do not sum that column without grouping by sale ID. Monetary values are integer cents/hundredths. The Inventory tab includes weighted average purchase cost and stock value at cost, and the Sales tab includes each item’s cost and gross profit/loss. Blank cost/profit cells mean unknown, not zero. Snapshots are limited to roughly 1.8 MB per request; Google Sheets quotas and limits also apply.

**Export is destructive to values on those two tabs.** Give each company a dedicated spreadsheet, and do not put manual data on its Inventory or Sales tabs. Cross-tab updates and clearing/writing are not atomic: a failed or concurrent export can leave partial, empty or inconsistent tabs. Exports are not serialized against each other, so avoid concurrent exports and editing those tabs during export. Retry after resolving the problem and inspect both tabs. The database remains unchanged. Product and sales reads may occur at different moments during an export, so avoid recording sales during export if a single point-in-time snapshot is needed.

### Operator configuration

1. In Google Cloud, create or choose a project and enable the **Google Sheets API**. Create a service account and obtain credentials through an appropriate secure administrative process. Treat credentials as secrets: store them outside the project and ZIP, with restricted OS permissions. Never put credentials into the app UI, browser, Git or chat. Service account key files have security risks; prefer centrally managed short-lived credentials where possible. This starter uses a credential file referenced by `GOOGLE_APPLICATION_CREDENTIALS` and has not been tested against every credential type.
2. Create one Google spreadsheet **per company** and share it with the service account email, granting only the access necessary to write that sheet. Verify you are granting access to the correct organization. The app cannot prove spreadsheet ownership. The Google service account may be able to access all sheets shared with it; protect the account and mapping file.
3. Install the optional dependencies in an isolated environment:
   ```sh
   python3 -m venv .venv
   . .venv/bin/activate
   python3 -m pip install -r requirements-sheets.txt
   ```
   On Windows activate with `.venv\Scripts\Activate.ps1` and use `py -m pip install -r requirements-sheets.txt`.
4. Determine each internal company ID from the operator's database. Stop the server first or use a protected copy, and run this from the app directory (never expose the database or results publicly):
   ```sh
   python3 -c 'import os,sqlite3; c=sqlite3.connect(os.environ.get("INVENTORY_DB","inventory.db")); print("\n".join(str(x) for x in c.execute("SELECT id,name FROM companies ORDER BY id")))'
   ```
5. Create a protected operator-owned JSON file **outside the app folder**, mapping each company ID (as a string) to its unique spreadsheet ID. Example only; replace the placeholders with real IDs:
   ```json
   {"1": "YOUR_FIRST_SPREADSHEET_ID", "2": "YOUR_SECOND_SPREADSHEET_ID"}
   ```
   The spreadsheet ID is the long identifier in the sheet's Google URL between `/d/` and `/edit`. Never map two companies to the same spreadsheet. The exporter rejects duplicate IDs, but an operator must independently verify ownership and access. Do not allow tenants to edit the mapping file.
6. Start the server with the two paths configured (macOS/Linux example):
   ```sh
   export GOOGLE_APPLICATION_CREDENTIALS="$HOME/private/stocbay-service-account.json"
   export SHEETS_MAPPING_FILE="$HOME/private/stocbay-sheet-map.json"
   python3 app.py
   ```
   On PowerShell use `$env:GOOGLE_APPLICATION_CREDENTIALS = 'C:\private\stocbay-service-account.json'` and `$env:SHEETS_MAPPING_FILE = 'C:\private\stocbay-sheet-map.json'`, then `py app.py` in the activated environment.
7. As the company owner, open **Team → Export to Sheets**. Check the configured sheet's Inventory and Sales tabs. Use a test company and non-sensitive data for the first verification.

### Troubleshooting Sheets

- **Not configured / no spreadsheet mapped:** check `SHEETS_MAPPING_FILE`, the company's numeric ID and unique mapping; restart with the environment variables present.
- **Dependencies missing:** activate the intended virtual environment and install `requirements-sheets.txt`.
- **Credentials could not be used / export failed:** check credential path, API enabled, spreadsheet ID and service account sharing permissions. Verify outbound HTTPS access, Sheets quotas and request size. Inspect both destination tabs because a failure can occur after values were cleared. Do not paste credentials in support requests.
- **Unexpected rows / missing changes:** ensure the correct company mapping; rerun after edits stop. This is a point-in-time-ish snapshot, not a live sync. Other tabs are not intentionally touched.

## 5. Backups and restore

The database is sensitive. Store encrypted backups off the application machine with strictly controlled access and a retention policy. Include your protected mapping and credentials separately in a secure secrets-management process; never bundle them with the application download. Test restore regularly.

For a simple local backup, stop the app (Ctrl+C), copy `inventory.db` to a secure location, then restart. Copying a live SQLite file with ordinary file copy can produce an inconsistent backup; for a live instance use SQLite's online backup API. Example with the database path configured and an existing protected directory, without overwriting a previous backup:

```sh
python3 - <<'PY'
import os, sqlite3, pathlib, datetime
source = os.environ.get('INVENTORY_DB', 'inventory.db')
directory = pathlib.Path.home() / 'stocbay-backups'
directory.mkdir(mode=0o700, parents=True, exist_ok=True)
target = directory / ('inventory-' + datetime.datetime.now().strftime('%Y%m%d-%H%M%S-%f') + '.db')
with sqlite3.connect(source) as src, sqlite3.connect(str(target)) as dst:
    src.backup(dst)
print('Backup created:', target)
PY
```

A real deployment must add encryption, off-site backup, monitoring and retention. To restore: stop the app; preserve the existing database for investigation; restore a verified backup into the configured database location; restart; verify login, inventory and sales. If recovering from data compromise, rotate affected credentials and invalidate sessions as part of an incident response. The restore also restores the old session state; consult a security engineer before re-enabling the service.

## 6. Testing and known operational limits

Run `python3 -m unittest discover -s tests -v`. Tests include two-company isolation, authorization, CSRF, negative stock, concurrent sales, CSV formula escaping and persistence. `node --check static/app.js` checks JavaScript syntax when Node.js is installed. Neither proves all threats are covered. Offline browser flows were smoke-tested in Chromium; the packaged automated tests do not require a browser. SMTP is mocked in tests; there is no live Google API or SMTP test in this package.

The service has no uptime monitoring, alerts, structured audit trail, email delivery for account invitations and recovery, customer signup verification, or refund and tax workflows. Spreadsheet imports support products and sales; sales import is online-only and explicitly offers history-only or stock-deduction behavior. The Render/Supabase path is intended for a no-cost trial, with cold starts, possible project pauses, limited resources and no included backup guarantee. Keep database schema migrations and deployment changes under version control and rehearse them on a backup. Before actual launch with sensitive customer data, have an engineer evaluate accessibility, privacy, security, backups, dependency vulnerabilities, load and applicable regulations.

## 7. Offline operation and recovery

**Architecture.** Each browser stores its own last downloaded product catalog, draft and queued sales/restocks in IndexedDB. The service worker caches the page's static files only; authenticated API responses are not placed in the service-worker cache. The device uses the real server session on reconnect. Sync checks the user and company, and each queued sale or restock has a unique key so a lost response can be retried without a second stock change. The server remains the source of truth for price, stock, and permissions.

**Set up each device.** Open the same Stocbay address on each computer, phone or tablet. Use HTTPS for a shared host (localhost works for testing on that machine only). Sign in online, select **Enable offline access**, and wait for the offline-ready message. Enable this only in a private, trusted browser profile on a device protected by a screen lock. Offline access is based on the last online session seen on that browser; it is not local password authentication. Account changes on the server cannot immediately hide data on a device that is offline. Protect the device and browser profile accordingly. Bookmark the same address; a different URL or browser profile cannot recover this queue.

**When offline.** Open the bookmarked site and work from the last downloaded catalog. In Sales, choose **New or resume sale** and wait for **Draft saved** before closing the page if you want to continue later. Choose **Save to sync queue** and wait for the sale to show as pending before treating it as saved on this device. Owners and managers may also open Products → Restock, enter a **positive** quantity, purchase cost per unit and reason, and wait for confirmation it was queued. Restocks and sales share a FIFO queue on each browser. Confirmed sales history, new products, product editing, negative stock corrections, team changes, reports and exports require a connection. The local catalog is an estimate: other devices cannot see changes until synchronization. If an attempted transaction may already be on the server, affected quantities may show Unknown until reconciled. Temporary offline sales do not reserve shared inventory. A power loss before a save finishes can lose the changes still being written; normal power-off/restart after a completed save should retain them. Browser clearing, private browsing, storage eviction, profile deletion, lost devices and disk damage can remove local unsynced data. Storage persistence is requested where supported, not guaranteed. Pending sales are not included in database backups.

**When back online.** Leave the app open or reopen it in the same profile. It attempts sync on reconnect, app start, focus or periodically while open. Use **Check connection and send saved changes** to trigger it manually. The browser must support Web Locks for safe cross-tab ordering; if it does not, pending transactions stay on the device until opened in a compatible browser profile. If the session expired, sign back in with the same user and company. No background sync is promised while the browser/app is closed or suspended. Other devices see sales and restocks only after confirmation and refreshing their own data. Signing out clears the offline access hint and product snapshot, not the saved draft or queued sales for that account. Do not clear browser data or move to another device expecting pending sales to come with you.

**Resolve a blocked sale.** Open Sales → On this device. A sale or restock rejected for insufficient stock, permissions, a deleted product or another permanent conflict stays visible as blocked. Later operations on that device wait; they are not silently reordered. Check current stock and sales history, reconcile the transaction, and, if appropriate, discard the blocked entry and enter a corrected sale. Never recreate a merely **pending** sale without verifying it was not already recorded: the server might have accepted it while the response was lost. Current server prices are used at synchronization and may differ from the cached estimate. A revoked account cannot sync; arrange reconciliation with an authorized manager before deleting any local data.

## 8. Weekly and monthly report emails

**What it covers.** The scheduled weekly report covers the last completed Monday-to-Monday calendar week, and the scheduled monthly report covers the last completed calendar month, in `Africa/Lagos` by default. It includes confirmed sales count, total sales value, units sold, average value per sale, every sold product grouped with quantity, revenue, cost and gross profit/loss and totals, top products, current units and inventory value, and low-stock products. Missing costs make the associated profit and aggregate cost/profit unknown. Stock figures are a snapshot at generation, not the historical balance at the end of the reporting period. Offline sales count in the week or month the server confirms them, not the period when they were entered on the device. No financial conversion, tax or profit calculation is performed. Recipients are the company's active owner and all active managers, individually addressed; companies never share a report.

### Enable delivery on the server

1. On the host that opens the application's SQLite database, configure a transactional SMTP provider and verify its sender address. Do not paste credentials into the application UI or chat. If the OS lacks IANA timezone data (e.g. some Windows installs), install `tzdata` into the job's Python environment.
2. Copy `ops/report.env.example` to a private configuration file outside the project, such as `/etc/stocbay/report.env`. Set `INVENTORY_DB` to the same absolute path the app uses. Set `REPORT_SMTP_HOST`, `REPORT_SMTP_PORT`, `REPORT_SMTP_USERNAME`, `REPORT_SMTP_PASSWORD` and `REPORT_FROM_EMAIL`. Use `REPORT_SMTP_TLS=starttls` (often port 587) or `ssl` (often 465). Protect the file so the service user can read it but unrelated users cannot write or read it. `REPORT_TIMEZONE` is global; keep it stable for retries. Leave `REPORT_CURRENCY` unset unless all companies use the same currency; setting it labels the amounts, it does not convert them.
3. Preview a test company's data from a private terminal on the server (previews contain confidential data and do not send anything):
   ```sh
   /srv/stocbay/ops/weekly-report.sh --dry-run
   ```
   If the config lives elsewhere, set `STOCBAY_REPORT_ENV` to its absolute path. The previous `STOCKROOM_REPORT_ENV` variable name is also supported. Replace `/srv/stocbay` with the installation path. For a live verification, use a test database and test recipients you control. Ensure the host permits outbound TLS SMTP to the provider.
4. Add `ops/crontab.example` to the Stocbay service user's crontab, adjusting the path. The example assumes a scheduler running in **UTC** and runs the weekly report Monday at 07:00 Lagos time and the monthly report on the first day of each month at 07:15 Lagos time, with two later retry opportunities for each. If your scheduler uses a different timezone, adjust the trigger accordingly. On Windows use Task Scheduler with equivalent environment configuration and `py reports.py`. A server that is asleep or off cannot run the job, even if the inventory app is open elsewhere. Check that the scheduler records a successful run; the job runs independently of the web app.
5. Monitor exit status and the reported sent/failed/skipped counts. Never put `--dry-run` in a shared or persistent log. To recover a missed or partially failed week, run:
   ```sh
   /srv/stocbay/ops/weekly-report.sh --period weekly --week-start YYYY-MM-DD
   /srv/stocbay/ops/weekly-report.sh --period monthly --month-start YYYY-MM-01
   ```
   Use the local Monday date for a completed week or the first day of a completed calendar month. The job skips recipients already marked sent for that report period and retries unsuccessful deliveries. If SMTP accepted an email before the success was saved, retries can send a duplicate. SMTP acceptance is not a guarantee of inbox delivery; check provider delivery and bounce logs. The sibling `.weekly-report.lock` file is needed to coordinate jobs on the same host; don't remove it while a job may be running.


## 9. Manually generate and print reports

When connected, an owner or manager opens **Reports**, selects a period and clicks **Generate report**, then **Print report**. Periods use the server's `REPORT_TIMEZONE` (default Africa/Lagos): **Today** starts at local midnight; **Last 3 days** includes today and the two previous calendar days; **This week** starts Monday; **This month** starts on the first; **This year** starts January 1. All manual periods run through the generation time, inclusive. Printed documents show the period, timezone, generation time, totals, product rankings and low-stock snapshot. Reports are not generated from local offline data and must be generated online.

Only confirmed server transactions are included. The current device's pending count is shown; other devices can have unsynced work the report cannot see. Sync all devices before generating a report when completeness matters, and regenerate after additional synchronization. Manual printing does not send an email. Scheduled emails are a separate server job and cover completed weeks/months rather than the current period.

## 10. Upgrade from an earlier ZIP — important safety steps

Earlier versions had a bug: if a product was deleted and a new product reused its number, an offline sale or restock saved for the old product could be applied to the new one. **Do not run the old version's pending sync without first checking for deleted or replaced products.** The new version checks product identity and blocks a change it cannot safely match, but it cannot find or repair an earlier mistake automatically.

1. Keep every device's saved changes and drafts. Do not clear its browser data. Ask users to note or photograph pending entries on each device without recording passwords. Close all old Stocbay tabs, and stop the old app and its report scheduler so old code cannot keep changing data.
2. Back up the database using section 5 and store the backup securely. Keep the old application files for investigation or rollback, but do not run the old server on the live database after the upgrade. Review prior changes and sales if products were deleted or replaced; seek help reconciling anything uncertain.
3. Extract the new ZIP into a **new** folder. Configure it to use the existing `INVENTORY_DB` and existing protected Sheets and SMTP files. Start the new server. It gives current products permanent identifiers without changing their existing numbers or sales history. Restore the weekly and monthly scheduler jobs.
4. On each device, reopen the same HTTPS address in the same browser profile while online. Allow the updated page and offline worker to install; close and reopen tabs if needed. The same browser profile and address are needed to retain saved changes. Never clear site data as an upgrade step.
5. The new server will block older unsent changes that cannot be linked safely to a product. Check each blocked entry against sales and stock history, and determine whether it already happened. Only after checking should an authorized person remove the blocked entry and, if needed, enter a corrected sale or restock. Confirmed changes whose response was lost can be recognized and will not be applied twice. Later entries wait behind a blocked one. Do not automatically attach the current product's identity to older entries.
6. Verify login, products, purchase costs, a test sale and report with non-sensitive data. For real deployment, rehearse the migration and recovery on a copied staging database, have the upgrade reviewed, and make sure you can restore the backup.

## 11. Purchase costs and weighted-average profit

**What to enter.** On product creation enter the selling price and the purchase cost **for one unit** of the opening stock. You may leave the purchase cost blank only when it is unknown. On a positive restock, enter the quantity and the purchase cost per unit of that restock. Do not enter the whole restock bill as the per-unit cost. Negative stock corrections do not require a purchase cost. The offline restock queue saves that cost on the device and transmits it when the server confirms the restock. Prices and costs may be sensitive; existing read permissions, CSV exports, and configured Google Sheets expose them to authorized users, so review access before use.

**Moving weighted average.** Stock is stored as units plus aggregate purchase cost in integer hundredths. When 10 units cost 2.00 each and another 10 cost 4.00 each, the aggregate cost is 60.00 for 20 units, or 3.00 per unit. If 3 units are sold at 5.00 each, revenue is 15.00, cost of goods sold is 9.00, and gross profit is 6.00. The server allocates the proportional aggregate cost to each sale, rounds to the nearest hundredth (half up), and keeps the remainder in stock; when all units are sold, all remaining cost is allocated. The displayed average is rounded, while cost allocation uses the unrounded aggregate, so totals can differ by a cent from multiplying the displayed average.

The server applies transactions in confirmation order, not necessarily the time entered on disconnected devices. It validates each entered sold price against the selected current retail or wholesale price and stores the original retail price plus any sale note. Weighted-average cost at server confirmation determines each sale's cost. Concurrent offline sales do not reserve stock; conflicts must be reconciled. Confirm the customer's actual selling price separately if the offline estimate differs from the server price. The current report groups every product sold and shows its units, revenue, allocated cost, and gross profit/loss, with totals. Gross profit excludes rent, salaries, transport, taxes and other expenses; it is not net profit or a tax calculation. Returns, refunds and purchase orders are not implemented. Have a qualified accountant assess suitability before using reports for financial or tax decisions.

**Unknown historical costs.** Upgrading does not guess purchase costs for existing stock, old restocks without recorded unit costs, or old sales. If cost is unknown for any units in a group, the group's cost and gross profit are Unknown; if any sold item has unknown cost, the period's overall cost and gross profit are Unknown. Revenue and units remain available. Email reports also identify the known cost portion and number of unknown units. A restock with a known cost does not make mixed existing unknown-cost stock known. Once that unknown balance is depleted, a later restock with a known cost can establish a known valuation.

**Set or correct current stock cost.** After syncing all devices and resolving blocked queues, an owner or manager can select **Set cost** or **Correct cost** on a product online. Enter an estimated per-unit cost and confirm that it revalues **all current units**, replacing the previous current stock valuation; this action is recorded in the database cost event table. It does not change historical sales or repair their unknown costs, and it does not represent a purchase. Only this browser's queue can be checked automatically; ensure other devices have synced before making the change. Use this only when an informed estimate or correction is appropriate.

**Exports.** CSV includes unit selling price, average purchase cost and current stock value at cost in hundredths; unknown is blank. The Google Sheets Inventory and Sales tabs also include the added cost fields and gross profit for each sale line. A zero is a real zero; a blank is unknown. Existing Sheets formulas that assume the old column positions should be checked before exporting. Both exports use server-confirmed data. Google Sheets and SMTP have not been validated against live accounts in this package.

**Large amounts:** The browser refuses to display a monetary integer outside JavaScript’s safe integer range rather than presenting an inaccurate figure. Exact server calculations use integer hundredths; use the server export or email report with appropriate access when an amount exceeds the browser display limit. Counts and business data at very large scale have not been load-tested.
