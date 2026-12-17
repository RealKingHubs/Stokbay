# Stocbay: everyday guide

## Start the app

1. Open the Stocbay address given to you by your administrator.
2. Sign in with your email and password. If you are setting up a new company, choose **Create a workspace** while online. Each company starts in its own workspace; ask your owner to add you to an existing workspace if your company already has one.
3. Use **Products**, **Sales**, **Reports** and **Team** in the menu. Some options appear only for owners or managers.
4. If your account has access to more than one business, use the business selector in the sidebar to switch. Each business has its own inventory, sales, team and reports. Use **Account** for sign-in details, **Businesses** to create or switch workspaces, and **Billing** to compare Basic (one business), Standard (two to five businesses) or Premium (unlimited). New accounts receive a three-month Standard trial. In development, business creation is open for testing. An owner with multiple businesses can permanently delete one from this page. Deletion requires typing its exact name and checking the confirmation box; it erases this business and removes teammate accounts that have no access to another business. Sync every device first. At least one owned business must remain.

For a local test, see `README.md`. This is a starter app. It needs secure hosting and a security review before real companies use it.

## Install Stocbay on your device

Stocbay can be added to a phone, tablet or computer from its browser; no app-store account is required. Open the production Stocbay site over HTTPS and choose **Install app** on the landing page, or open your profile menu and choose **Install app** after signing in. Follow the browser prompt. On iPhone or iPad, open Stocbay in Safari, tap **Share**, choose **Add to Home Screen**, then tap **Add**. On Android, use the browser menu and choose **Install app** or **Add to Home screen**. On desktop, use the install icon in the address bar or the browser menu when available.

The installed app uses the same account as the website, so your business data syncs when you are online. Offline sales and eligible stock changes stay on the device where you entered them until that device reconnects and syncs.

## Add a product

While online, choose **Products → Add product** and enter:

- **Product name** and **Product code**: a name and code to identify the product.
- **How many items do you have now?**: how many items you have now when you add the product.
- **How much will you sell each item for?**: the regular retail price.
- **Wholesale price / item**: calculated as the cost price plus half the difference between cost and retail price. Type another value to override it, or choose **Use calculated price** to return to the formula. The calculated cost uses the current average cost of stock.
- **What did you pay for each item?**: what you paid for one item. Leave it blank if you don't know; enter zero only if it really cost nothing.
- **Show stock as low when this many items are left**: the number of items left at which you want the dashboard to mark the product as low. It is marked low when the number left is at or below this number.

For example:

1. Enter **10** as the number of items you have now: you have 10 items now.
2. Set the number at which stock is marked low to **3**, then save the product.
3. When 3, 2, 1 or 0 items are left, the dashboard includes it under **Needs attention**. At 0, its status says **Out of stock**. With 4 or more left, it is not marked low.

**Estimated stock** is the number of items the device thinks you have now; it may be wrong until all devices sync. This dashboard flag does not send an automatic push notification or low-stock email. Optional scheduled report emails can include low-stock products if an administrator has set them up.

### Import products from a spreadsheet

Owners and managers can choose **Products → Import spreadsheet** while online. Download the sample template or use the app's inventory CSV export directly. The importer auto-matches common heading synonyms for product name, SKU/model, category, quantity, selling price, and purchase cost; unrelated columns are ignored. Wrapped names are normalized. Blank or repeated SKU/model values receive stable generated codes, and identical duplicate rows are combined. Products whose SKU already exists are not added again; if the spreadsheet includes a different cost price, the saved cost price and current stock valuation are updated and shown in the preview. Prices and costs in decimal columns are in the company's currency; `price_cents`, `purchase_cost_cents` and `cost_price_cents` columns use integer hundredths. Blank selling prices and costs stay unknown and can be filled in by editing the product later; purchase cost is never substituted for selling price. Products without a selling price cannot be sold until the selling price is added. The whole import is validated before it is committed, and imported products refresh this device's offline catalog.

### Delete a product

Owners and managers can choose **Delete** on an individual product. If it has confirmed sales, the app asks you to confirm removal from the active product list. Confirmed sales and stock movement history stay available for records and reports; the product can no longer be sold. Sync this and other devices first so saved offline changes are not left behind.

### Delete all products

The business owner can use **Delete all products** to remove the current catalog and stock movement history in one operation. The owner must type the exact business name and acknowledge the permanent deletion. Confirmed sales history is preserved; if any product is linked to a sale, the bulk deletion stops without deleting any products. Connect and sync devices first because offline changes for deleted products may not be accepted later.

## Add more stock

Owners and managers choose **Products → Adjust / restock**, enter a positive quantity and a reason, then save. The cost price is optional: leave it blank to keep the saved cost price, or enter a new one to update it. This can be done offline after the device has been set up for offline use. The change is saved on this device first; it is not confirmed until it syncs. To reduce stock, connect and resolve any saved changes first.

The saved **Cost Price** remains available when stock reaches zero. Entering a new cost during restock updates it; leaving cost blank keeps it. The app also calculates an average cost for stock bought at different prices. For example, 10 items at 2.00 plus 10 items at 4.00 have an average cost of 3.00 per item. The app uses that average to calculate the cost of items sold. Small rounding differences may occur.

## Record a sale

Choose **Sales → New sale or resume draft**, select a product and quantity, and review the sale before saving it to the device. Enter the discount in **Discount / item** and the final **Sold price / item** updates automatically. You can also enter the final sold price directly; the discount amount updates to match. Add a note explaining any discount; the app requires one before it lets you continue. The sale can be saved offline. When it syncs, the server validates stock and price. After sync, **Sales history** shows the actual sold price, reference and original retail prices, discount amount, and note. Only owners and managers can see cost and profit details.

**Gross profit** is money from sales minus the purchase cost of the items sold. It does not include rent, salaries, taxes or other expenses. If you sell three items for 5.00 each and their average cost is 3.00 each, gross profit is 15.00 − 9.00 = 6.00. A negative result is a loss before other expenses.

### Import sales from a spreadsheet

Owners and managers can choose **Sales → Import spreadsheet** while online. Use the sample template or another compatible sales spreadsheet. Each row needs a SKU and quantity. Optional columns include `sale_id` (rows with the same ID are one sale), `date` (ISO date/time), `unit_price` or `unit_price_cents`, `note`, and `cost_total_cents`. If price is blank, the product's current selling price is used. Blank cost stays **Unknown**, so reports do not invent historical profit. If date is blank, the import time is used. Choose **Sales → Export CSV** to download confirmed sale records, one row per sold item; owners and managers also receive cost and gross-profit columns.

The **Also subtract imported quantities from current stock** box is off by default. Leave it off when your current stock already reflects these past sales. Turn it on only when the uploaded quantities still need to come out of stock; the app checks available stock and records movements. Imports require an empty saved-change queue on this device. The whole spreadsheet is validated and committed together. Importing the exact same file again in the same business will not duplicate its records. Imported transactions are server-confirmed; they are not placed in the offline queue.

## Use a device offline

1. While online, sign in on each private device and choose **Enable offline access**. Wait until the app says it is ready.
2. Open **Products** to browse the saved list, search it, and filter by category while offline. Owners and managers can also record positive restocks; adding, editing, importing, exporting and deleting products require a connection. You can record sales and positive restocks for products on that device. Wait until the app says a change is saved before closing it.
3. Reopen the same site in the same browser profile after a restart. Keep the app open when the internet returns, or reopen it online. It tries to sync on its own. You can also select **Check connection and send saved changes**.
4. Check **Sales → On this device**. If a change is blocked, later changes wait. Check the reason and compare it with sales or stock history before removing or re-entering it. A change whose response was lost may already be recorded.

Devices cannot see each other's offline changes until they sync. Your stock number is an estimate while other devices are offline. Do not clear browser data: unsynced changes can be lost. Syncing does not run while the browser is closed, and browser storage can be lost or cleared. A compatible browser with Web Locks is needed for sync. Use a private device and browser profile.

## Reports

Owners and managers can open **Reports**, choose a view, then select **Create report**. Choose a period for sales views. **Low stock** always shows stock now. Use **Print / Save PDF** to share a report. Sync all devices first: unsynced changes do not appear. **Unknown** means the information wasn’t recorded, not that the amount is zero.

An administrator can also schedule weekly and monthly emails for owners and managers. Those reports cover completed periods.

## Set a cost for existing stock

While online, an owner or manager can choose **Cost Price** on a product. Enter a saved cost price **per item**, confirm the warning, and save. It remains available even when no stock is on hand. Sync every device and resolve blocked changes first. This sets an estimate for current stock; it does not change the cost of past sales. Changing it replaces the estimated cost of current stock; it does not change the cost of past sales.

## Moving from an older version

Read **Upgrade from an earlier ZIP** in `RUNBOOK.md` before upgrading. Earlier versions could apply an offline change to the wrong product if a deleted product's number was reused. This version blocks changes it cannot safely match. Keep pending changes on each device, back up the database, and check blocked entries against your records before removing them. The update cannot automatically repair any past mistakes.

## Track expenses

Expense tracking is optional and is switched on for each business.

1. An owner opens **Businesses** and turns on **Track expenses**. Turning it off hides the feature but keeps every saved expense.
2. Owners and managers then see **Expenses** in the menu. Enter the date, a category, an optional note and the amount, then choose **Add expense**.
3. Pick a period (today, last 3 days, this week, this month or this year) to see the total, the amount by category and every entry. Use **Delete** to remove a wrong entry.
4. Choose **Print / Save PDF** on the Expenses screen, or open **Reports**, pick **Expenses**, create the report and print it from there. Both give the same printable page.
5. Use **Export CSV** to download every expense in the selected period. Owners and managers can choose **Import spreadsheet**, download the sample template, and upload a CSV or `.xlsx` file. The importer recognizes common headings; if yours differ, match your date, category, amount, and optional note columns in the mapping step. Choose whether custom amount columns contain currency values or integer minor units. Review the validation preview before importing. Importing the same file again will not duplicate its entries.
6. To clear a date range, choose a duration under **Delete from the last** and select **Delete expenses**. Review the number, total and exact dates before confirming. This permanently removes matching expenses for the current business.

Reports can also be exported as CSV after you create them. Each report export contains the rows and summary currently shown in that report; expense exports on the Expenses screen include the full selected period even when the on-screen list is capped.

Expenses need a connection. They are not saved offline, and they do not change the sales or profit reports.
