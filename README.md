# Stocbay — multi-company inventory & sales

A starter application for separate company workspaces. A company can register an owner account and invite teammates; the server scopes inventory, sales, users and activity to the signed-in company. It includes a Python API, SQLite persistence, user roles, transaction-safe sales, weighted-average purchase costing, offline sales and restocking, printable reports, optional scheduled weekly and monthly email reports and an optional one-way Google Sheets export.

> **Important:** This is a functional starter, not a production-certified SaaS product. It has not had an independent security audit or a live Google Sheets integration test. The bundled Python HTTP server is for local development, not direct public internet deployment. Start with `USER_GUIDE.md` for day-to-day use. Read `RUNBOOK.md` before deploying or using real company data.

## GitHub CI and Render deployment

GitHub Actions runs the Python backend suite, frontend contract checks and JavaScript syntax checks on pushes and pull requests to `main`. The Render Blueprint in `render.yaml` deploys the linked `main` branch only after GitHub checks pass. To publish this project, create an empty GitHub repository, then from this folder run:

```sh
git remote add origin https://github.com/YOUR-ACCOUNT/YOUR-REPOSITORY.git
git commit -m "Prepare Stocbay for GitHub CI and Render"
git push -u origin main
```

If Git asks for an author identity, configure your own name and email with `git config --global user.name` and `git config --global user.email`. Connect the GitHub repository to Render and sync the Blueprint. Set `DATABASE_URL` and `SITE_BASE_URL` in Render's environment settings; keep live credentials there, never in Git. The local `inventory.db` and `.env` are ignored by Git.

## Start here (Windows)

You do not need to install libraries or run `pip install` for the inventory app.

1. Install Python **3.9 or newer** from [python.org](https://www.python.org/downloads/windows/). In the installer, select **Add python.exe to PATH**.
2. Open this project folder in File Explorer and double-click **`RUN_STOCKROOM.bat`**. Keep the black window open while using Stocbay.
3. If Windows asks which app to use, right-click the file and choose **Open**. If SmartScreen appears, choose **More info → Run anyway** only when you trust the copy of this project.
4. Open **http://127.0.0.1:8000** in your browser. Choose **Create a workspace** and register your company and first owner. Passwords need at least 6 characters.
5. Add products, record sales and create teammate accounts from **Team**.
6. To stop Stocbay, click the black window and press **Ctrl+C**.

If the browser says it cannot connect, make sure the black window is still open. If it shows a Python error, copy the full error message and ask a developer for help. If port 8000 is already in use, close the other Stocbay window first.

### Account, businesses and billing

The sign-in account is separate from business workspaces. Account settings manage the shared name, email and password; a business has its own products, stock, sales and team. New accounts begin on a three-month Standard trial. **Basic** is for one business, **Standard** is for two to five, and **Premium** is unlimited. Paid plans can be billed monthly or annually through Paystack. Open **Businesses** to create and switch workspaces, and **Billing** to compare plans. Development mode keeps business creation open for testing; production payment gates activate only when `APP_ENV=production` and subscription enforcement is enabled.

For Paystack checkout, copy `.env.example` to `.env`, create recurring plans for Basic, Standard and Premium with monthly and annual billing, then paste the six plan codes and your Paystack test keys into `.env`. The app fetches the configured prices from Paystack. See the setup in `RUNBOOK.md` before enabling live payments.
### Start from a terminal (any operating system)

Open a terminal in this folder and run `python app.py` (Windows) or `python3 app.py` (macOS/Linux). Then visit **http://127.0.0.1:8000**. No third-party packages are needed for the core app. `requirements-sheets.txt` is only for the optional Google Sheets export.

To try a fresh empty database, set `INVENTORY_DB` to a new file path before starting the app. The bundled `inventory.db` may contain data; do not delete or replace it unless you have a backup.

Data persists in `inventory.db` in the application folder. That database contains private company data, password hashes and sessions; treat it as sensitive. To start with a different location, set `INVENTORY_DB` before starting the server. The ZIP contains no sample database or accounts. Email addresses are globally unique; an existing account can be invited into another workspace and then switch between the businesses it belongs to.

### Roles

| Permission | Owner | Manager | Staff | Viewer |
|---|---:|---:|---:|---:|
| View inventory, activity and sales; download inventory CSV | Yes | Yes | Yes | Yes |
| Create, edit or delete products; adjust stock | Yes | Yes | No | No |
| Record sales | Yes | Yes | Yes | No |
| Manage teammates and trigger Google Sheets export | Yes | No | No | No |

An owner creates teammate accounts with initial passwords and may change the role or disable access of non-owner teammates. There is one owner per company; transfer, password resets and self-service account recovery are not implemented. Share initial passwords through a secure channel. User creation is not an emailed invitation, and there is no email verification.

### Inventory and sales

- Prices use integer hundredths (shown without a currency symbol). Agree on one currency per company; no currency conversion or company currency settings are included.
- When creating a product, **How many items do you have now?** means how many items you have now. **How much will you sell each item for?** means what you charge for one item; **purchase cost per unit** means what you paid for one item. Enter the purchase cost if you know it. Every positive restock asks for the purchase cost per item. Zero is allowed if the item cost nothing; an unknown cost is different from zero.
- **Moving weighted average:** the server combines the total cost of the existing stock and the new restock, then divides by total units. It assigns a proportionate cost to each sale and keeps the remaining cost with the remaining stock. Rounding is performed in integer hundredths and the full residual is allocated when the last units are sold.
- Record a sale with one or more products. Enter a per-item discount to calculate the final sold price automatically, or enter the final sold price directly. Add a required note for discounts. The server checks the price and available quantities, then saves the sold price, reference price, discount, and stock changes in one transaction. Sale history and reports show net sales after discount.
- Products with recorded sales cannot be deleted. Deleting an eligible product also deletes its stock activity history, after confirmation.
- **Show stock as low when this many items are left** means the number of items left at which the dashboard marks a product as low. The product is included under **Needs attention** when the number left is at or below that number; at zero its status is **Out of stock**. **Estimated stock** is the number of items the device thinks you have now, and may be wrong until devices sync. This dashboard flag does not send a push notification or a low-stock email. Optional scheduled report emails can include low-stock products. Activity shows the latest 100 stock movements.
- Sales are records, **not payment processing**; returns, refunds, taxes, purchase orders and invoice printing are not implemented.
- Export inventory CSV from the interface. The optional **Export to Sheets** button writes a company snapshot to an operator-configured spreadsheet; see `RUNBOOK.md`.
- Owners and managers can import products from CSV or Excel spreadsheets. Header synonyms are mapped to product fields; existing SKUs are skipped, wrapped names are normalized, and stable SKUs are generated for blank or repeated model values. Blank prices and costs remain unknown for later editing, and purchase cost is never used as selling price. The inventory CSV export can be imported directly, including its cost columns.
- Owners can delete a whole product catalog in one action after typing the exact business name and acknowledging permanent deletion. Catalogs with products linked to confirmed sales are protected; sales history is preserved.
- Owners and managers can import sales from CSV or Excel. Rows with the same `sale_id` become one sale; optional dates, unit prices and item costs preserve source history. By default, imports add history without changing current stock, which avoids subtracting past sales twice. The user can explicitly choose to deduct imported quantities; missing historical costs remain **Unknown** in reports. Import requires a connection and an empty local offline queue.

### Low-stock example

1. Add a product and enter **10** in **How many items do you have now?**: you have 10 items now.
2. Enter **3** for **Show stock as low when this many items are left** and save.
3. The dashboard includes it under **Needs attention** when 3, 2, 1 or 0 items are left; at 0 its status says **Out of stock**. With 4 or more left, it is not low. The dashboard flag does not send a push notification or low-stock email automatically. An optional scheduled report email can include it if email reporting is configured.

## Offline across devices

Each device opens the **same HTTPS site** and signs in while connected first. On private devices, select **Enable offline access** and wait for confirmation. Then you can view the last downloaded inventory, create or resume a sale, and (as owner or manager) record a positive restock while offline. A sale or restock saved to the local queue is kept in that browser profile after closing or restarting the device. When you reconnect with the app open, or reopen it after reconnecting, it attempts to sync automatically. Use **Check connection and send saved changes** to trigger sync manually. Sign in to the original account if its session expired. Other devices see transactions only after the server confirms them; devices do not sync directly with one another. New products, negative corrections, product edits, team management, reports and exports require a connection.

## Reports and email

Owners and managers can use **Reports** to generate and print a company report for today, the last three calendar days including today, this week to date, this month to date, or this year to date. Reporting requires a connection and includes only server-confirmed transactions. Inventory figures are a current snapshot. Reports group every sold product with the number sold, sales, purchase cost of the items sold and gross profit or loss, plus totals. Gross profit or loss is sales minus the purchase cost of items sold, before rent, salaries, taxes and other expenses. Historical sales without a recorded cost, and totals containing those sales, show **Unknown** rather than a false profit. Manual reports are not sent by email.

The included `reports.py` and scheduler examples can optionally email each active owner and manager a company report for the last completed week or month, grouped by product, with gross profit or loss. These reports include current stock when the report is created, not the stock at the end of the sales period. Follow `RUNBOOK.md` to configure SMTP and both scheduler jobs. No mail is sent until the job is configured and run.

## Tests

```sh
python3 -m unittest discover -s tests -v
```

The automated tests exercise authorization, company isolation, sales transactions and concurrent stock control. Automated tests cannot prove overall security or replace browser, production-load and independent security testing. Google Sheets requires additional configuration and dependencies and has not been tested against a live Google account. Email delivery has only been tested with a mock SMTP server.

## Project files

- `app.py` — HTTP API, auth, tenant isolation, SQLite and transaction logic
- `database.py` — local SQLite and hosted Supabase Postgres connection layer
- `wsgi.py`, `requirements.txt`, `render.yaml` — Render web-service entry point and blueprint
- `migrate_sqlite_to_postgres.py`, `supabase/migrations/` — guarded data transfer and Postgres schema
- `spreadsheet_import.py` — bounded CSV and XLSX reader used by product and sales imports
- `RUN_STOCKROOM.bat` — Windows one-click local launcher
- `.env.example` — safe template for local Paystack configuration; copy to `.env`
- `templates/index.html`, `static/styles.css`, `static/app.js` — separate connected interface files
- `sheets.py` — optional one-way Sheets snapshot exporter
- `requirements-sheets.txt` — optional dependencies for Google Sheets only
- `tests/` — automated tests
- `reports.py`, `ops/` — report job and example scheduler/configuration
- `static/offline.js`, `static/sw.js` — device storage and offline shell
- `USER_GUIDE.md` — plain-language guide for daily work
- `RUNBOOK.md` — setup, operations, backup, recovery and deployment limitations

## Existing products and costs

Existing stock and sales from earlier versions do not have a known purchase cost. They remain **Unknown**; the upgrade does not invent costs or rewrite old sales. An owner or manager can use **Cost Price** on a product, while online and with this device’s queue empty, to enter an estimated purchase cost per item for **all current items**. This does not change prior sales. Check that all other devices have synced first. A later cost correction also changes only the current stock valuation. Treat these as estimates and seek accounting advice before relying on the figures for tax or financial statements.

## Upgrading from an earlier version

Back up the database and read the upgrade steps in `RUNBOOK.md` before using this version with existing data. Earlier versions could apply a saved offline change to the wrong product if a product was deleted and its ID was reused. This version blocks saved changes when it cannot safely match the product. Do not clear browser data or discard a blocked change until you have checked it. Earlier damage, if any, needs manual review; the upgrade cannot identify or repair it automatically.
