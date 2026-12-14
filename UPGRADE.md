# Upgrade Stocbay without losing your data

This ZIP contains app files, not your business database. The database in your old folder is still needed. Offline changes live in the browser on each device, not in the ZIP or database until they sync.

**These steps are for upgrading the supplied `stockroom-clear-words` version.** If your running copy is older and may have queued changes for deleted or replaced products, use the older-version procedure in `RUNBOOK.md` before syncing.

1. On every device that uses Stocbay, connect and choose **Sync now**. Check for zero pending and blocked changes. If any remain, resolve them or keep the old app running until you can sync; do not reset the browser, use a different browser profile, or clear site data.
2. Stop Stocbay by pressing **Ctrl+C** in the window where `py app.py` is running. Copy the entire old app folder to a backup location. If your database lives outside the folder, back that up separately before continuing.
3. Extract this ZIP to a temporary folder. Open its `stockroom` folder and copy its **contents** into your existing app folder. Choose **Replace the files in the destination** for app files Windows asks about. Do not delete or replace `inventory.db`, `.env`, or your database settings. If you kept your only database inside the old ZIP, retrieve `inventory.db` from that original ZIP first.
4. In PowerShell in that same app folder, run `py -m pip install tzdata` once so Windows can use the report time zone. Then restart with `py app.py`.
5. Open the **same web address and port** as before in the same browser profile. Go online, reload once, and allow a moment for the new page files to install. If you still see the old screen, close all Stocbay tabs and reopen the same address while online. Don’t clear site data: that can erase saved offline changes and drafts.
6. Confirm that your products and sales are present. In **Reports**, create a sales summary and check the totals before sharing it.

## Using reports

Owners and managers can choose **Sales summary**, **Sales by product**, **Top sellers**, or **Low stock**. The first three use the chosen calendar period. **Low stock** uses the current stock count, so it has no period selector. Stock excludes archived products; their past sales still count. Select **Print / Save PDF** and choose **Save as PDF** in your browser’s print window if you want a file.

Reports require an online connection and show only changes the server has confirmed. Sync all devices before creating or refreshing a report. **Unknown** means a price, discount, or cost was not recorded; it does not mean zero. Gross profit excludes other business expenses. Scheduled email is a separate setup; see `RUNBOOK.md`.
