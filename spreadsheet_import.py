"""Small, bounded CSV/XLSX reader for Stockroom bulk imports."""
from __future__ import annotations

import csv
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import hashlib
from io import BytesIO, StringIO
import os
from pathlib import Path
import re
import zipfile
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from urllib.parse import unquote


MAX_UPLOAD_BYTES = 5 * 1024 * 1024
MAX_ROWS = 2000
MAX_COLUMNS = 32
MAX_XLSX_UNPACKED = 20 * 1024 * 1024
_NS = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
_REL_NS = '{http://schemas.openxmlformats.org/officeDocument/2006/relationships}'
_PKG_REL_NS = '{http://schemas.openxmlformats.org/package/2006/relationships}'


class SpreadsheetError(ValueError):
    pass


def _cell_text(value):
    if value is None:
        return ''
    if hasattr(value, 'isoformat'):
        return value.isoformat()
    return str(value).strip()


def _normalize_header(value):
    value = re.sub(r'[^a-z0-9]+', '_', _cell_text(value).strip().lower()).strip('_')
    aliases = {
        'product_name': 'name', 'item_name': 'name', 'product': 'name',
        'product_code': 'sku', 'product_sku': 'sku', 'item_sku': 'sku',
        'item_code': 'sku', 'stock_code': 'sku', 'model': 'sku', 'code': 'sku',
        'initial_stock': 'quantity', 'opening_quantity': 'quantity',
        'current_stock': 'quantity', 'qty': 'quantity', 'stock_quantity': 'quantity',
        'quantity_on_hand': 'quantity', 'selling_price': 'price',
        'sales_price': 'price', 'sale_price': 'price', 'retail_price': 'price',
        'sale_price_max': 'price_max', 'sales_price_max': 'price_max',
        'selling_price_max': 'price_max', 'maximum_sale_price': 'price_max',
        'sale_price_min': 'price_min', 'sales_price_min': 'price_min',
        'selling_price_min': 'price_min', 'minimum_sale_price': 'price_min',
        'sales_price_ngn': 'price', 'sale_price_ngn': 'price',
        'sales_price_n': 'price', 'sale_price_n': 'price',
        'selling_price_ngn': 'price', 'unit_selling_price_ngn': 'price',
        'cost_price': 'purchase_cost', 'cost_price_min': 'purchase_cost',
        'unit_cost': 'purchase_cost',
        'purchase_price': 'purchase_cost', 'cost_price_ngn': 'purchase_cost',
        'cost_price_n': 'purchase_cost',
        'purchase_price_ngn': 'purchase_cost', 'categories': 'category',
        'description': 'description',
        'transaction_id': 'sale_id', 'sale_number': 'sale_id',
        'seller': 'created_by', 'salesperson': 'created_by',
        'sold_at': 'date', 'created_at': 'date', 'quantity_sold': 'quantity',
        'item_quantity': 'quantity',
        'unit_selling_price_cents': 'unit_price_cents',
        'unit_selling_price': 'unit_price',
        'item_cost_cents': 'cost_total_cents',
        'cost_cents': 'cost_total_cents',
        'average_purchase_cost_cents': 'purchase_cost_cents', 'cost_price_cents': 'purchase_cost_cents',
        'purchase_cost_per_unit': 'purchase_cost',
        'expense_date': 'date', 'spent_on': 'date',
        'expense_category': 'category', 'notes': 'note', 'memo': 'note',
        'amount_ngn': 'amount', 'expense_amount': 'amount',
    }
    return aliases.get(value, value)


def _read_csv(content):
    try:
        text = content.decode('utf-8-sig')
    except UnicodeDecodeError:
        raise SpreadsheetError('Save the CSV as UTF-8, then try again.') from None
    try:
        rows = list(csv.reader(StringIO(text, newline='')))
    except csv.Error:
        raise SpreadsheetError('The CSV file could not be read.') from None
    return rows


def _read_xlsx(content):
    try:
        archive = zipfile.ZipFile(BytesIO(content))
        entries = archive.infolist()
        if len(entries) > 1000 or sum(item.file_size for item in entries) > MAX_XLSX_UNPACKED:
            archive.close()
            raise SpreadsheetError('The Excel file is too large to import.')
        names = set(archive.namelist())

        def xml_file(path):
            data = archive.read(path)
            if b'<!DOCTYPE' in data.upper() or b'<!ENTITY' in data.upper():
                raise SpreadsheetError('The Excel file contains unsupported XML.')
            return data

        workbook = ET.fromstring(xml_file('xl/workbook.xml'))
        workbook_properties = workbook.find(f'{_NS}workbookPr')
        date_epoch = (datetime(1904,1,1) if workbook_properties is not None and
                      workbook_properties.attrib.get('date1904') in ('1','true','TRUE')
                      else datetime(1899,12,30))
        sheet = workbook.find(f'.//{_NS}sheet')
        if sheet is None:
            raise SpreadsheetError('The Excel workbook has no worksheets.')
        rel_id = sheet.attrib.get(_REL_NS + 'id')
        rels = ET.fromstring(xml_file('xl/_rels/workbook.xml.rels'))
        target = next((rel.attrib.get('Target') for rel in rels.findall(f'{_PKG_REL_NS}Relationship')
                       if rel.attrib.get('Id') == rel_id), None)
        if not target:
            raise SpreadsheetError('The first worksheet could not be found.')
        target = unquote(target)
        target = target.lstrip('/') if target.startswith('/') else 'xl/' + target
        target = target.replace('xl/../', '')
        if target not in names or not target.startswith('xl/worksheets/'):
            raise SpreadsheetError('The first worksheet could not be found.')

        shared = []
        if 'xl/sharedStrings.xml' in names:
            root = ET.fromstring(xml_file('xl/sharedStrings.xml'))
            shared = [''.join(node.text or '' for node in item.iter(_NS + 't'))
                      for item in root.findall(f'{_NS}si')]

        date_formats = {14,15,16,17,18,19,20,21,22,45,46,47}
        if 'xl/styles.xml' in names:
            styles = ET.fromstring(xml_file('xl/styles.xml'))
            custom = {int(item.attrib['numFmtId']):item.attrib.get('formatCode','').lower()
                      for item in styles.findall(f'.//{_NS}numFmt') if 'numFmtId' in item.attrib}
            date_formats.update(num for num, fmt in custom.items()
                                if any(char in fmt for char in ('y','d','h','s')))
            xfs = styles.find(f'{_NS}cellXfs')
            style_ids = [int(item.attrib.get('numFmtId','0')) for item in xfs] if xfs is not None else []
        else:
            style_ids = []

        def col_index(reference):
            value = 0
            for char in reference:
                if not char.isalpha():
                    break
                value = value * 26 + ord(char.upper()) - 64
            return value - 1

        from datetime import timedelta
        rows = []
        sheet_xml = xml_file(target)
        with BytesIO(sheet_xml) as sheet_stream:
            for _, element in ET.iterparse(sheet_stream, events=('end',)):
                if element.tag != _NS + 'row':
                    continue
                row_number = int(element.attrib.get('r', len(rows) + 1))
                if row_number > MAX_ROWS + 1:
                    raise SpreadsheetError(f'A spreadsheet can contain at most {MAX_ROWS} data rows.')
                values = {}
                for cell in element.findall(f'{_NS}c'):
                    index = col_index(cell.attrib.get('r',''))
                    if index < 0 or index >= MAX_COLUMNS:
                        raise SpreadsheetError(f'A spreadsheet can contain at most {MAX_COLUMNS} columns.')
                    value_node = cell.find(f'{_NS}v')
                    value = value_node.text if value_node is not None else ''
                    cell_type = cell.attrib.get('t')
                    if cell_type == 's' and value:
                        value = shared[int(value)]
                    elif cell_type == 'inlineStr':
                        value = ''.join(node.text or '' for node in cell.iter(_NS + 't'))
                    elif cell_type == 'b':
                        value = 'TRUE' if value == '1' else 'FALSE'
                    elif cell_type == 'e':
                        raise SpreadsheetError(f'Row {row_number}: remove Excel error cells before importing.')
                    elif cell_type == 'd':
                        value = value
                    elif value and cell_type not in ('str','s'):
                        style = int(cell.attrib.get('s','0'))
                        num_fmt = style_ids[style] if style < len(style_ids) else 0
                        if num_fmt in date_formats:
                            stamp = date_epoch + timedelta(days=float(value))
                            value = stamp.isoformat()
                    values[index] = value
                if row_number > len(rows) + 1:
                    rows.extend([[] for _ in range(row_number - len(rows) - 1)])
                if row_number == len(rows) + 1:
                    width = max(values, default=-1) + 1
                    rows.append([values.get(i,'') for i in range(width)])
                else:
                    width = max(values, default=-1) + 1
                    rows[row_number - 1] = [values.get(i,'') for i in range(width)]
                element.clear()
        archive.close()
        return rows
    except SpreadsheetError:
        raise
    except (zipfile.BadZipFile, OSError):
        raise SpreadsheetError('The Excel file is invalid or damaged.') from None
    except Exception:
        raise SpreadsheetError('The Excel file is invalid, unsupported, or damaged.') from None


def read_spreadsheet(filename, content):
    if not isinstance(filename, str) or Path(filename).suffix.lower() not in ('.csv', '.xlsx'):
        raise SpreadsheetError('Choose a .csv or .xlsx spreadsheet.')
    if not isinstance(content, bytes) or not content or len(content) > MAX_UPLOAD_BYTES:
        raise SpreadsheetError('Choose a non-empty file up to 5 MB.')
    rows = _read_csv(content) if filename.lower().endswith('.csv') else _read_xlsx(content)
    if not rows:
        raise SpreadsheetError('The spreadsheet is empty.')
    if len(rows) > MAX_ROWS + 1:
        raise SpreadsheetError(f'A spreadsheet can contain at most {MAX_ROWS} data rows.')
    header = [_normalize_header(value) for value in rows[0]]
    while header and not header[-1]:
        header.pop()
    if not header or len(header) > MAX_COLUMNS or any(not name for name in header):
        raise SpreadsheetError('The first row must contain unique column headings.')
    if len(set(header)) != len(header):
        raise SpreadsheetError('The spreadsheet has duplicate column headings.')
    result = []
    for index, row in enumerate(rows[1:], start=2):
        values = list(row[:len(header)]) + [None] * max(0, len(header) - len(row))
        if not any(_cell_text(value) for value in values):
            continue
        result.append({'row_number': index, **{name: _cell_text(value) for name, value in zip(header, values)}})
    if not result:
        raise SpreadsheetError('The spreadsheet has headings but no data rows.')
    return header, result


def _whole_number(value, label, row_number, minimum=0, maximum=1_000_000_000):
    try:
        number = Decimal(value)
    except (InvalidOperation, ValueError):
        raise SpreadsheetError(f'Row {row_number}: enter a whole number for {label}.') from None
    if not number.is_finite() or number != number.to_integral_value() or not minimum <= number <= maximum:
        raise SpreadsheetError(f'Row {row_number}: enter a whole number for {label}.')
    return int(number)


def _money_cents(value, label, row_number, allow_blank=False, maximum=1_000_000_000):
    if not value and allow_blank:
        return None
    try:
        cleaned = value.strip().replace(',', '').replace('₦', '').strip()
        cleaned = re.sub(r'^(?:NGN|N)\s*', '', cleaned, flags=re.I)
        amount = Decimal(cleaned)
    except (InvalidOperation, ValueError):
        raise SpreadsheetError(f'Row {row_number}: enter a valid amount for {label}.') from None
    if not amount.is_finite() or amount < 0 or amount * 100 > maximum:
        raise SpreadsheetError(f'Row {row_number}: enter a valid amount for {label}.')
    cents = int((amount * 100).quantize(Decimal('1'), rounding=ROUND_HALF_UP))
    return cents


def _timestamp(value, row_number):
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if moment.tzinfo is None:
            zone_name = os.environ.get('REPORT_TIMEZONE', 'Africa/Lagos')
            moment = moment.replace(tzinfo=ZoneInfo(zone_name))
        moment = moment.astimezone(timezone.utc)
    except (ValueError, ZoneInfoNotFoundError):
        raise SpreadsheetError(f'Row {row_number}: use an ISO date or date and time (for example 2026-12-06).') from None
    return moment.isoformat(timespec='milliseconds').replace('+00:00', 'Z')


def parse_products(headers, rows):
    if not {'name', 'quantity'} <= set(headers):
        raise SpreadsheetError('Product sheet needs name and quantity headings. Selling price and purchase cost may be left blank.')
    if 'price' in headers and 'price_cents' in headers:
        raise SpreadsheetError('Use either price or price_cents, not both.')
    if 'purchase_cost' in headers and 'purchase_cost_cents' in headers:
        raise SpreadsheetError('Use either purchase_cost or purchase_cost_cents, not both.')
    if 'stock_value_at_cost_cents' in headers and 'purchase_cost' in headers:
        raise SpreadsheetError('Use purchase_cost with no stock value column, or import the exported stock_value_at_cost_cents.')
    candidates, errors = [], []
    for row in rows:
        n = row['row_number']
        try:
            name = ' '.join(row.get('name', '').split())
            category = ' '.join(row.get('category', '').split())
            model = ' '.join(row.get('sku', '').split())
            specification = ' '.join(row.get('specification', '').split())
            if not name or len(name) > 200 or any(ord(ch) < 32 for ch in name):
                raise SpreadsheetError(f'Row {n}: enter a product name up to 200 characters.')
            if len(model) > 100 or any(ord(ch) < 32 for ch in model):
                raise SpreadsheetError(f'Row {n}: model/SKU must be 100 characters or fewer.')
            if 'price_cents' in headers and row.get('price_cents'):
                price = _whole_number(row['price_cents'], 'price_cents', n, 0, 1_000_000_000)
            elif 'price' in headers and row.get('price'):
                price = _money_cents(row['price'], 'price', n)
            else:
                price = None
                for price_column in ('price_max','price_min'):
                    if price_column in headers and row.get(price_column):
                        price = _money_cents(row[price_column], price_column, n)
                        break
            quantity = _whole_number(row.get('quantity', ''), 'quantity', n)
            reorder = _whole_number(row.get('reorder_level', '0') or '0', 'reorder_level', n)
            if 'purchase_cost_cents' in headers:
                cost = _whole_number(row.get('purchase_cost_cents', ''), 'purchase_cost_cents', n, 0, 9223372036854775807) if row.get('purchase_cost_cents') else None
            elif 'purchase_cost' in headers:
                cost = _money_cents(row.get('purchase_cost', ''), 'purchase_cost', n, allow_blank=True)
            else:
                cost = None
            stock_value = (_whole_number(row.get('stock_value_at_cost_cents', ''),
                                         'stock_value_at_cost_cents', n, 0, 9223372036854775807)
                           if 'stock_value_at_cost_cents' in headers and row.get('stock_value_at_cost_cents') else None)
            if cost is not None and quantity and cost * quantity > 9223372036854775807:
                raise SpreadsheetError(f'Row {n}: opening stock value is too large.')
            if stock_value is not None and quantity == 0 and stock_value != 0:
                raise SpreadsheetError(f'Row {n}: stock value must be zero when quantity is zero.')
            if len(category) > 100 or any(ord(ch) < 32 for ch in category):
                raise SpreadsheetError(f'Row {n}: category must be 100 characters or fewer.')
            candidates.append({'row_number': n, 'name': name, 'source_model':model,
                           'category': category, 'specification':specification,
                           'price_cents': price, 'quantity': quantity,
                           'reorder_level': reorder, 'purchase_cost_cents': cost,
                           'stock_value_cents':stock_value})
        except SpreadsheetError as exc:
            errors.append(str(exc))

    model_counts = {}
    for product in candidates:
        if product['source_model']:
            key = product['source_model'].casefold()
            model_counts[key] = model_counts.get(key, 0) + 1

    output, seen = [], {}
    for product in candidates:
        model = product.pop('source_model')
        duplicate_model = bool(model and model_counts.get(model.casefold(), 0) > 1)
        generated = not model or duplicate_model
        if generated:
            identity = '|'.join((model.casefold(), product['category'].casefold(),
                                 product['name'].casefold(), product.pop('specification').casefold()))
            sku = 'AUTO-' + hashlib.sha256(identity.encode('utf-8')).hexdigest()[:16].upper()
        else:
            product.pop('specification')
            sku = model
        product['sku'] = sku
        product['sku_generated'] = generated
        product['source_model'] = model
        product['source_rows'] = [product['row_number']]
        prior = seen.get(sku.casefold())
        if prior is None:
            seen[sku.casefold()] = product
            output.append(product)
            continue
        identity_fields = ('name','category','price_cents','reorder_level','purchase_cost_cents')
        if any(prior[key] != product[key] for key in identity_fields):
            errors.append(f"Row {product['row_number']}: this product identifier has conflicting name or price details.")
            continue
        combined_quantity = prior['quantity'] + product['quantity']
        if combined_quantity > 1_000_000_000:
            errors.append(f"Row {product['row_number']}: combined quantity for this product is too large.")
            continue
        if prior['stock_value_cents'] is not None or product['stock_value_cents'] is not None:
            if prior['stock_value_cents'] is None or product['stock_value_cents'] is None:
                errors.append(f"Row {product['row_number']}: duplicate product rows must both include stock value or both leave it blank.")
                continue
            prior['stock_value_cents'] += product['stock_value_cents']
        prior['quantity'] = combined_quantity
        prior['source_rows'].extend(product['source_rows'])
    return output, errors


def parse_sales(headers, rows):
    if not {'sku', 'quantity'} <= set(headers):
        raise SpreadsheetError('Sales sheet needs sku and quantity headings.')
    if 'unit_price' in headers and 'unit_price_cents' in headers:
        raise SpreadsheetError('Use either unit_price or unit_price_cents, not both.')
    output, errors, line_keys = [], [], set()
    for row in rows:
        n = row['row_number']
        try:
            sku = row.get('sku', '').strip()
            if not sku or len(sku) > 100 or any(ord(ch) < 32 for ch in sku):
                raise SpreadsheetError(f'Row {n}: enter a SKU of up to 100 characters.')
            quantity = _whole_number(row.get('quantity', ''), 'quantity', n, 1)
            if 'unit_price_cents' in headers:
                price = _whole_number(row.get('unit_price_cents', ''), 'unit_price_cents', n, 0, 1_000_000_000) if row.get('unit_price_cents') else None
            elif 'unit_price' in headers:
                price = _money_cents(row.get('unit_price', ''), 'unit_price', n, allow_blank=True)
            else:
                price = None
            cost = (_whole_number(row.get('cost_total_cents', ''), 'cost_total_cents', n, 0, 9223372036854775807)
                    if 'cost_total_cents' in headers and row.get('cost_total_cents') else None)
            sale_key = row.get('sale_id', '').strip() or f'row-{n}'
            if len(sale_key) > 100 or any(ord(ch) < 32 for ch in sale_key):
                raise SpreadsheetError(f'Row {n}: sale_id must be 100 characters or fewer.')
            timestamp = _timestamp(row.get('date', '').strip(), n)
            note = row.get('note', '').strip()[:500]
            if len(row.get('note', '').strip()) > 500 or any(ord(ch) < 32 for ch in note):
                raise SpreadsheetError(f'Row {n}: note must be 500 characters or fewer.')
            key = (sale_key, sku.casefold())
            if key in line_keys:
                raise SpreadsheetError(f'Row {n}: a sale cannot contain the same SKU twice; combine its quantity.')
            line_keys.add(key)
            created_by = row.get('created_by','').strip()
            if len(created_by) > 200 or any(ord(ch) < 32 for ch in created_by):
                raise SpreadsheetError(f'Row {n}: created_by must be 200 characters or fewer.')
            output.append({'row_number': n, 'sale_key': sale_key,
                           'created_at': timestamp, 'note': note, 'sku': sku,
                           'quantity': quantity, 'unit_price_cents': price,
                           'cost_total_cents':cost, 'created_by':created_by})
        except SpreadsheetError as exc:
            errors.append(str(exc))
    return output, errors


def parse_expenses(headers, rows, today, max_cents):
    if not {'date', 'category'} <= set(headers) or not ({'amount', 'amount_cents'} & set(headers)):
        raise SpreadsheetError('Expense sheet needs date, category and either amount or amount_cents headings.')
    if {'amount', 'amount_cents'} <= set(headers):
        raise SpreadsheetError('Use either amount or amount_cents, not both.')
    output, errors = [], []
    for row in rows:
        n = row['row_number']
        try:
            raw_date = row.get('date', '').strip()
            numeric_date = re.match(r'^(\d{1,2}[/-]\d{1,2}[/-]\d{2,4})(?:[ T].+)$', raw_date)
            if numeric_date:
                raw_date = numeric_date.group(1)
            spent_on = None
            # Spreadsheet exports commonly use the business locale (for
            # example 17/12/2026) rather than ISO dates. Prefer day-first for
            # ambiguous slash dates, while still accepting clear US dates such
            # as 12/17/2026.
            try:
                if len(raw_date) >= 10 and raw_date[4:5] == '-' and raw_date[7:8] == '-':
                    spent_on = date.fromisoformat(raw_date[:10])
                    if len(raw_date) > 10 and raw_date[10] not in ('T', ' '):
                        spent_on = None
            except ValueError:
                spent_on = None
            if spent_on is None:
                for pattern in ('%d/%m/%Y','%d-%m-%Y','%d.%m.%Y','%Y/%m/%d','%Y.%m.%d','%d/%m/%y',
                                '%d-%m-%y','%m/%d/%Y','%m-%d-%Y','%m/%d/%y',
                                '%d %b %Y','%d %B %Y','%b %d, %Y','%B %d, %Y'):
                    try:
                        spent_on = datetime.strptime(raw_date, pattern).date()
                        break
                    except ValueError:
                        continue
            if spent_on is None:
                try:
                    serial = Decimal(raw_date)
                    if serial.is_finite() and 1 <= serial <= 80000:
                        spent_on = (datetime(1899, 12, 30) + timedelta(days=float(serial))).date()
                except (InvalidOperation, ValueError, OverflowError):
                    pass
            if spent_on is None or spent_on < date(2000, 1, 1) or spent_on > today + timedelta(days=1):
                raise SpreadsheetError(f'Row {n}: use a valid expense date such as 2026-12-17 or 17/12/2026.')
            category = ' '.join(row.get('category', '').split())
            note = ' '.join(row.get('note', '').split())
            if not category or len(category) > 40 or any(ord(ch) < 32 for ch in category):
                raise SpreadsheetError(f'Row {n}: enter an expense category up to 40 characters.')
            if len(note) > 200 or any(ord(ch) < 32 for ch in note):
                raise SpreadsheetError(f'Row {n}: note must be 200 characters or fewer.')
            if 'amount_cents' in headers:
                amount = _whole_number(row.get('amount_cents', ''), 'amount_cents', n, 1, max_cents)
            else:
                amount = _money_cents(row.get('amount', ''), 'amount', n, maximum=max_cents)
                if amount < 1:
                    raise SpreadsheetError(f'Row {n}: expense amount must be above zero.')
            output.append({'row_number': n, 'spent_on': spent_on.isoformat(), 'category': category,
                           'note': note, 'amount_cents': amount})
        except SpreadsheetError as exc:
            errors.append(str(exc))
    return output, errors
