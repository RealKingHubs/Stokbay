import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('sheets', Path(__file__).resolve().parents[1] / 'sheets.py')
sheets = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sheets)

class SheetsTests(unittest.TestCase):
    def test_mapping_must_be_explicit_unique_and_tenant_specific(self):
        with tempfile.TemporaryDirectory() as tmp:
            mapping = Path(tmp) / 'map.json'
            mapping.write_text(json.dumps({'1':'spreadsheet_A','2':'spreadsheet_B'}))
            with patch.dict(os.environ, {'SHEETS_MAPPING_FILE':str(mapping)}):
                self.assertEqual(sheets._spreadsheet_for_company(1), 'spreadsheet_A')
                with self.assertRaises(sheets.SheetExportError): sheets._spreadsheet_for_company(3)
                mapping.write_text(json.dumps({'1':'same','2':'same'}))
                with self.assertRaises(sheets.SheetExportError): sheets._spreadsheet_for_company(1)
    def test_rows_are_literal_and_separate_sales_items(self):
        inventory, sales = sheets._rows(1, 'Company A', [dict(name='=literal',sku='ABC',category='',price_cents=100,quantity=2,reorder_level=1)], [dict(id=1,created_at='today',total_cents=200,created_by='Staff',items=[dict(name='Widget',sku='ABC',quantity=2,unit_price_cents=100)])])
        self.assertEqual(inventory[1][:4], [1,'Company A','=literal','ABC'])
        self.assertEqual(sales[1][2], 1)
        self.assertEqual(sales[1][8:17], [2, '', 100, '', '', '', '', '', ''])
    def test_cost_values_include_zero_unknown_and_negative_profit(self):
        products = [dict(name='Widget',sku='W',category='',price_cents=100,quantity=2,reorder_level=1,average_cost_cents=150,stock_value_cents=300)]
        sales_data = [dict(id=1,created_at='today',total_cents=100,created_by='Staff',items=[dict(name='Widget',sku='W',quantity=1,unit_price_cents=100,cost_total_cents=150,gross_profit_cents=-50)])]
        inventory, sales = sheets._rows(1, 'Company', products, sales_data)
        self.assertEqual(inventory[1][-2:], [150,300])
        self.assertEqual(sales[1][-2:], [150,-50])
        sales_data[0]['items'][0].update(cost_total_cents=0,gross_profit_cents=100)
        self.assertEqual(sheets._rows(1,'Company',products,sales_data)[1][1][-2:],[0,100])

    def test_sales_export_includes_discount_price_basis_and_note(self):
        sale = dict(id=9,created_at='today',total_cents=1800,created_by='Owner',note='Approved discount',items=[dict(name='Widget',sku='W',quantity=2,price_type='retail',unit_price_cents=900,original_price_cents=1000,reference_price_cents=1000,discount_cents=200,cost_total_cents=1200,gross_profit_cents=600)])
        sales = sheets._rows(1,'Company',[],[sale])[1]
        self.assertEqual(sales[0][8:17],['item_quantity','price_type','unit_price_cents','original_retail_price_cents','reference_price_cents','discount_cents','sale_note','item_cost_cents','item_gross_profit_cents'])
        self.assertEqual(sales[1][8:15],[2,'retail',900,1000,1000,200,'Approved discount'])

    def test_missing_mapping_does_not_export(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(sheets.SheetExportError): sheets.export_company(1, 'A', [], [])

if __name__ == '__main__': unittest.main()
