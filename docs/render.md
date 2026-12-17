# Deploy Stocbay to Render

This guide deploys the Stocbay web service on Render with Supabase PostgreSQL as its database. The repository's [`render.yaml`](../render.yaml) defines the web service; it does **not** create a database. Use a separate production database and keep its connection string in Render's secret environment settings.

The repository's `render.yaml` Blueprint defaults to a Free web service for evaluation. Render Free services can sleep, use an ephemeral filesystem, and cannot send outbound SMTP on ports 25, 465, or 587. Free Render Postgres databases expire after 30 days. Use paid, non-expiring hosting and a managed production database for a real launch. See Render's [Free instance limits](https://render.com/docs/free) and [cron job limits and billing](https://render.com/docs/cronjobs).

## Before you start

Have these ready:

- A GitHub repository containing this project and its `render.yaml` file at the repository root.
- A Supabase project intended for production, with its database password available.
- A Render account connected to the GitHub account or organization that owns the repository.
- A custom domain if you plan to use one.
- Paystack live credentials and six live plans only if you plan to charge subscriptions at launch.
- SMTP credentials only if the business owners will use scheduled email reports.

Do not commit `.env`, database connection strings, Paystack keys, SMTP passwords, or exports containing business data.

## 1. Prepare the production database

1. Create a new Supabase project for production. Choose a region close to the Render service and keep the database password in a password manager.
2. In Supabase, open **Connect** and copy a PostgreSQL connection string suitable for a long-running backend. Render services use IPv4. If your Supabase direct endpoint is not reachable over IPv4, use the Supabase **Session pooler** connection string. Do not use the transaction pooler for this app. Supabase explains its [connection options](https://supabase.com/docs/guides/database/connecting-to-postgres).
3. Replace any password placeholder in the copied string. Percent-encode reserved characters in the password, such as `#`, `?`, `&`, or spaces.
4. Keep the connection string private. You will enter it as `DATABASE_URL` in Render; do not put it in `render.yaml` or a committed file.

The app applies the checked-in PostgreSQL migrations when it starts with `DATABASE_URL` configured. This creates or updates the app schema. Take a database backup before deploying schema changes to an existing production database.

## 2. Create the Render web service

The menu in your screenshot is the standard **New** menu. Choose **Web Service** there; this app runs Python server code and should not be created as a Static Site. This guide uses the manual service setup, so enter the values below in Render's form. The repository's `render.yaml` is a Blueprint configuration and is not automatically applied when you create a Web Service manually.

1. Push the reviewed code to the Git branch you intend to deploy.
2. In the [Render Dashboard](https://dashboard.render.com/), select **New > Web Service**.
3. Connect GitHub if prompted, choose this repository, and click **Connect**.
4. Fill in the service form:

   | Field | Value |
   | --- | --- |
   | Name | `stocbay` (or another available service name) |
   | Region | Choose the region nearest your users and production database |
   | Branch | The reviewed production branch |
   | Language | `Python 3` |
   | Build Command | `pip install -r requirements.txt` |
   | Start Command | `gunicorn --workers 1 --threads 8 --bind 0.0.0.0:$PORT wsgi:application` |
   | Instance Type | Choose a paid instance for production; Free is for evaluation and has important limitations |

   Leave **Root Directory** blank because the app is at the repository root. Do not set a fixed port; Render supplies `PORT`.
5. Expand **Advanced** and add the environment variables from the next section. At minimum, add `DATABASE_URL` and `SITE_BASE_URL` before the first deploy so the app starts with its production database configuration.
6. Click **Deploy Web Service** and watch the build and startup logs in the service's **Events** or **Logs** page. Render's dashboard flow and required fields are documented in [Your First Render Deploy](https://render.com/docs/your-first-deploy) and [Web Services](https://render.com/docs/web-services).

Set `APP_ENV=production`, `SECURE_COOKIE=1`, and disable public registration as described in the next section. Render supplies the service's `PORT` and `RENDER` environment variables; do not copy local `HOST` or `PORT` settings from `.env` into production. The start command already binds to `0.0.0.0:$PORT`.

## 3. Set production environment variables

Open the web service's **Environment** page. Add or confirm these values, then choose **Save, rebuild, and deploy** so the running service uses them. Render documents [environment variables and secrets](https://render.com/docs/configure-environment-variables).

| Variable | Production value |
| --- | --- |
| `DATABASE_URL` | Supabase production PostgreSQL connection string. Required; the app refuses SQLite on Render. |
| `APP_ENV` | `production` |
| `SECURE_COOKIE` | `1`; keep this enabled when using HTTPS. |
| `REGISTRATION_ENABLED` | Keep `0` after creating the first owner. Enable public registration only if you intentionally want anyone to create a workspace. |
| `SITE_BASE_URL` | Final public HTTPS origin, such as `https://inventory.example.com`, without a trailing slash. |
| `PAYSTACK_ENFORCE_SUBSCRIPTION` | `0` until live billing is fully configured. Use `1` only when the live plans, keys, callback, and webhook are ready. |
| `BILLING_EXEMPT_EMAILS` | Optional comma-separated owner account emails that should receive premium access without subscription prompts or business-count limits. Matching is exact and case-insensitive. |
| `PAYSTACK_SECRET_KEY`, `PAYSTACK_WEBHOOK_SECRET`, plan codes | Live Paystack values only if subscription checkout will be enabled. |
| `REPORT_TIMEZONE` | Optional IANA timezone for report periods; default is `Africa/Lagos`. |
| `REPORT_CURRENCY` | Optional three-letter display label, such as `NGN`. It does not convert values. |
| `REPORT_SMTP_HOST`, `REPORT_SMTP_PORT`, `REPORT_SMTP_TLS`, `REPORT_SMTP_USERNAME`, `REPORT_SMTP_PASSWORD`, `REPORT_FROM_EMAIL` | Optional SMTP provider settings for scheduled report emails. Never put these values in source control. |

After changing environment variables, make sure a deploy applies them. Saving variables without deploying does not change the environment of the currently running build.

## 4. Create the first owner account

Set `REGISTRATION_ENABLED=0` for the first deploy so public registration is closed by default.

1. In the Render service's **Environment** page, temporarily set `REGISTRATION_ENABLED=1` and deploy.
2. Open the service URL over HTTPS, register the initial business and owner account, then sign in and confirm that the owner can add products and a teammate.
3. Set `REGISTRATION_ENABLED=0` and deploy again. The owner can invite teammates from **Team**. Re-enable registration only if you want public workspace signups.

If subscription enforcement will be enabled, complete the Paystack setup before turning it on; otherwise the owner may be blocked from using the workspace when the trial ends.

## 5. Add a custom domain

You can use the Render `onrender.com` hostname or attach your own domain.

1. In the Render service, open **Settings → Custom Domains**, add your domain, and save.
2. Add the DNS records Render shows at your domain provider. Use those exact values; do not guess the target record. Remove conflicting `AAAA` records if Render's domain instructions call that out.
3. Return to Render and verify the domain. Wait until Render reports the domain as verified and HTTPS loads successfully. Render provisions and renews TLS certificates for [custom domains](https://render.com/docs/custom-domains).
4. Update `SITE_BASE_URL` to the final HTTPS origin, save, and deploy. Keep `SECURE_COOKIE=1`.
5. If using Paystack, update its callback and webhook URLs to the final domain.

## 6. Configure Paystack if using subscriptions

Skip this section if all workspaces will use development or non-enforced billing.

1. Create the Basic, Standard, and Premium monthly and annual plans in the Paystack **Live** dashboard.
2. Add the six plan codes, the live secret key, and the live webhook signing secret to the Render service's environment. Keep secret values out of `render.yaml` and Git.
3. Set the public base URL to the final HTTPS origin. Configure the Paystack webhook URL as `https://your-domain/api/paystack/webhook`.
4. Complete a controlled live checkout and verify the subscription callback and webhook update the account.
5. Only after that verification, set `PAYSTACK_ENFORCE_SUBSCRIPTION=1` and deploy. Leave it at `0` if the app should not gate workspace access on Paystack.

## 7. Configure scheduled report emails if needed

Scheduled report delivery is configured by the server operator. The current job sends to each business's active owner and active managers; there is no per-business schedule or recipient setting in the app yet. The server needs SMTP credentials and a scheduler to deliver reports.

1. Add the SMTP provider settings to Render's environment and verify the sender address with the provider. Set `REPORT_SMTP_TLS=starttls` for the provider's STARTTLS port or `ssl` for its implicit TLS port.
2. Render Free web services cannot send outbound SMTP on ports 25, 465, or 587. Use a paid service and a provider/port supported by Render, or leave scheduled email reports disabled.
3. Create Render **Cron Jobs** from this repository for the weekly and monthly cadences. Use the same branch, build command `pip install -r requirements.txt`, and the commands below. Cron jobs are separate, billable Render services; see [Render Cron Jobs](https://render.com/docs/cronjobs).
4. Give each cron job the same `DATABASE_URL`, SMTP settings, `REPORT_TIMEZONE`, and optional `REPORT_CURRENCY` as the web service. An environment group can hold values shared by the web and cron services.
5. Use the UTC schedules from [`ops/crontab.example`](../ops/crontab.example). Configure the weekly job with `python reports.py --period weekly` and the monthly job with `python reports.py --period monthly`. Run each dry run manually before enabling its schedule, for example `python reports.py --period monthly --dry-run`.
6. Confirm the cron job logs show completed sends. The current application sends reports to all active owners and managers for the business. SMTP acceptance does not guarantee inbox delivery; check provider delivery and bounce logs.

If report emails are not needed, omit the SMTP variables and cron jobs. Without SMTP and scheduled jobs, no scheduled emails are sent.

## 8. Verify the production deployment

Use non-sensitive sample data for the first verification.

1. Open the final HTTPS domain and check that the landing page and sign-in screen load without certificate warnings.
2. Register or sign in with the initial owner. Confirm the business name, owner role, and team permissions.
3. Add a sample product, record a sample sale, and check the product quantity and sales history. Download the inventory and sales CSV files.
4. Generate and print a manual report. If scheduled email reports are configured, run the corresponding cron job and confirm the expected recipients receive it.
5. Test login and the main workflows in a second browser. If offline use matters, test a queued sale and confirm it syncs after reconnecting.
6. Check Render deploy and runtime logs for migration errors, startup errors, and repeated database connection failures. Do not paste secrets or private report previews into logs or support tickets.
7. Confirm registration is disabled if public signup is not intended, and verify that the database backup process is active.

## 9. Updates, backups, and rollback

- Render deploys from the connected repository according to the service's auto-deploy setting. Review checks before merging to the production branch.
- The app applies ordered SQL migrations from `supabase/migrations/` during startup. Back up production before deploying schema changes and review the migration before release.
- Configure and test database backups in Supabase. Keep a copy independent of the Render web service; its local filesystem is not the production database.
- To roll back application code, use Render's deploy history to redeploy a known-good commit. A code rollback does not automatically reverse database migrations or restore lost rows; use a database restore plan for data recovery.
- Keep staging separate: use a different Render service and database, and never point local development or CI at production `DATABASE_URL`.

For data migration, recovery, and operational limitations, also read the [operations runbook](../RUNBOOK.md). For app configuration outside Render, see the [root README](../README.md).
