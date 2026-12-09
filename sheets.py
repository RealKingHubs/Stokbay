"""One-way, company-scoped export to an operator-configured Google Sheet.

The caller is responsible for authorizing the user and passing data belonging to
only the requested company. The operator must ensure each mapped spreadsheet is
owned by or shared appropriately for that company; an ID mapping cannot prove
ownership. Each export replaces *all values* on exactly Inventory and Sales.
"""

import json
import os
import re


class SheetExportError(Exception):
    """An export failure with a safe message suitable for an end user."""


_SCOPE = "https://www.googleapis.com/auth/spreadsheets"
_TIMEOUT_SECONDS = 30
# Keep requests below the Sheets API's recommended ~2 MB payload size. This
# implementation deliberately does not chunk a snapshot across multiple writes.
_MAX_PAYLOAD_BYTES = 1_800_000


def _spreadsheet_for_company(company_id):
    if isinstance(company_id, bool) or not isinstance(company_id, int) or company_id <= 0:
        raise SheetExportError("A valid company is required for Sheets export.")
    path = os.environ.get("SHEETS_MAPPING_FILE")
    if not path:
        raise SheetExportError("Sheets export is not configured. Contact your administrator.")
    try:
        with open(path, "r", encoding="utf-8") as mapping_file:
            mapping = json.load(mapping_file)
    except (OSError, ValueError, UnicodeError):
        raise SheetExportError("Sheets export configuration could not be read. Contact your administrator.") from None
    if not isinstance(mapping, dict):
        raise SheetExportError("Sheets export configuration is invalid. Contact your administrator.")
    spreadsheet_id = mapping.get(str(company_id))
    if not isinstance(spreadsheet_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", spreadsheet_id):
        raise SheetExportError("No valid spreadsheet is configured for this company. Contact your administrator.")
    # Replacing a sheet shared by two mappings would overwrite another tenant.
    if any(key != str(company_id) and value == spreadsheet_id for key, value in mapping.items()):
        raise SheetExportError("Spreadsheet mappings must be unique to each company. Contact your administrator.")
    return spreadsheet_id


def _rows(company_id, company_name, products, sales):
    inventory = [["company_id", "company_name", "name", "sku", "category",
                  "price_cents", "quantity", "reorder_level", "average_purchase_cost_cents", "stock_value_at_cost_cents"]]
    sales_rows = [["company_id", "company_name", "sale_id", "created_at",
                   "total_cents", "created_by", "item_name", "item_sku",
                   "item_quantity", "price_type", "unit_price_cents", "original_retail_price_cents",
                   "reference_price_cents", "discount_cents", "sale_note", "item_cost_cents", "item_gross_profit_cents"]]
    for product in products:
        inventory.append([company_id, company_name, product["name"], product["sku"],
                          product["category"], product["price_cents"],
                          product["quantity"], product["reorder_level"],
                          product.get("average_cost_cents") if product.get("average_cost_cents") is not None else "",
                          product.get("stock_value_cents") if product.get("stock_value_cents") is not None else ""])
    for sale in sales:
        # Preserve a sale even if it has no items. Normally sales have items.
        for item in sale["items"] or [None]:
            sales_rows.append([company_id, company_name, sale["id"], sale["created_at"],
                               sale["total_cents"], sale["created_by"],
                               item["name"] if item else "", item["sku"] if item else "",
                               item["quantity"] if item else "",
                               item.get("price_type") or "" if item else "",
                               item["unit_price_cents"] if item else "",
                               item.get("original_price_cents") if item and item.get("original_price_cents") is not None else "",
                               item.get("reference_price_cents") if item and item.get("reference_price_cents") is not None else "",
                               item.get("discount_cents") if item and item.get("discount_cents") is not None else "",
                               sale.get("note", ""),
                               item.get("cost_total_cents") if item and item.get("cost_total_cents") is not None else "",
                               item.get("gross_profit_cents") if item and item.get("gross_profit_cents") is not None else ""])
    return inventory, sales_rows


def export_company(company_id, company_name, products, sales):
    """Replace Inventory and Sales values in the configured company spreadsheet.

    Money remains in integer cents; Sales contains one row per sale item, with
    sale totals repeated. A sale with no items is retained as an empty item row.
    There is no cross-tab transaction: errors or concurrent edits can leave a
    partial snapshot. The caller must provide an already tenant-filtered snapshot.
    """
    spreadsheet_id = _spreadsheet_for_company(company_id)
    credentials_path = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS")
    if not credentials_path:
        raise SheetExportError("Google credentials are not configured. Contact your administrator.")

    try:
        inventory, sales_rows = _rows(company_id, company_name, products, sales)
        data = [
            {"range": "'Inventory'!A1", "majorDimension": "ROWS", "values": inventory},
            {"range": "'Sales'!A1", "majorDimension": "ROWS", "values": sales_rows},
        ]
        body = {"valueInputOption": "RAW", "data": data}
        if len(json.dumps(body, ensure_ascii=True, allow_nan=False).encode("utf-8")) > _MAX_PAYLOAD_BYTES:
            raise SheetExportError("This export is too large for a single Sheets update. Contact your administrator.")
    except SheetExportError:
        raise
    except (KeyError, TypeError, ValueError, OverflowError):
        raise SheetExportError("The company data could not be prepared for export.") from None

    try:
        import google.auth
        import google_auth_httplib2
        import httplib2
        from googleapiclient.discovery import build
    except ImportError:
        raise SheetExportError("Sheets export dependencies are not installed. Contact your administrator.") from None

    try:
        credentials, _ = google.auth.load_credentials_from_file(credentials_path, scopes=[_SCOPE])
        http = google_auth_httplib2.AuthorizedHttp(
            credentials, http=httplib2.Http(timeout=_TIMEOUT_SECONDS))
        service = build("sheets", "v4", http=http, cache_discovery=False, static_discovery=True)
    except Exception:
        raise SheetExportError("Google Sheets credentials could not be used. Contact your administrator.") from None

    try:
        spreadsheets = service.spreadsheets()
        metadata = spreadsheets.get(
            spreadsheetId=spreadsheet_id,
            fields="sheets(properties(sheetId,title,sheetType,gridProperties(rowCount,columnCount)))",
        ).execute(num_retries=0)
        by_title = {s["properties"]["title"]: s["properties"]
                    for s in metadata.get("sheets", [])}
        requests = []
        for title, rows in (("Inventory", inventory), ("Sales", sales_rows)):
            current = by_title.get(title)
            if current is None:
                requests.append({"addSheet": {"properties": {
                    "title": title, "gridProperties": {
                        "rowCount": max(1000, len(rows)), "columnCount": max(26, len(rows[0]))}}}})
                continue
            if current.get("sheetType", "GRID") != "GRID":
                raise SheetExportError("An export tab is not a standard sheet. Contact your administrator.")
            grid = current["gridProperties"]
            for dimension, needed, available in (
                ("ROWS", len(rows), grid["rowCount"]),
                ("COLUMNS", len(rows[0]), grid["columnCount"]),
            ):
                if needed > available:
                    requests.append({"appendDimension": {"sheetId": current["sheetId"],
                        "dimension": dimension, "length": needed - available}})
        if requests:
            spreadsheets.batchUpdate(spreadsheetId=spreadsheet_id,
                                     body={"requests": requests}).execute(num_retries=0)
        # Quoted exact sheet names address the entire tabs, not arbitrary tabs.
        spreadsheets.values().batchClear(spreadsheetId=spreadsheet_id,
            body={"ranges": ["'Inventory'", "'Sales'"]}).execute(num_retries=0)
        spreadsheets.values().batchUpdate(spreadsheetId=spreadsheet_id,
                                          body=body).execute(num_retries=0)
    except SheetExportError:
        raise
    except Exception:
        # A network error does not prove whether Google applied the operation.
        raise SheetExportError("Sheets export failed; the export tabs may be partially updated. Please retry or contact your administrator.") from None

    return {
        "status": "exported",
        "inventory_rows": len(inventory) - 1,
        "sales": len(sales),
        "sales_rows": len(sales_rows) - 1,
        "tabs": ["Inventory", "Sales"],
        "limitations": [
            "Export replaces all values in Inventory and Sales; other tabs are not cleared.",
            "Updates across tabs are not atomic; a failure or concurrent edit can leave a partial or inconsistent snapshot.",
            "Sales has one row per item with sale totals repeated; monetary amounts are in cents.",
            "Large snapshots may exceed the single-request export limit or Google Sheets limits.",
        ],
    }
