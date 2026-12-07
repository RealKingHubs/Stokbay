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
        self.assertEqual(sales[1][-4:], [2, 100, '', ''])
    def test_cost_values_include_zero_unknown_and_negative_profit(self):
        products = [dict(name='Widget',sku='W',category='',price_cents=100,quantity=2,reorder_level=1,average_cost_cents=150,stock_value_cents=300)]
        sales_data = [dict(id=1,created_at='today',total_cents=100,created_by='Staff',items=[dict(name='Widget',sku='W',quantity=1,unit_price_cents=100,cost_total_cents=150,gross_profit_cents=-50)])]
        inventory, sales = sheets._rows(1, 'Company', products, sales_data)
        self.assertEqual(inventory[1][-2:], [150,300])
        self.assertEqual(sales[1][-2:], [150,-50])
        sales_data[0]['items'][0].update(cost_total_cents=0,gross_profit_cents=100)
        self.assertEqual(sheets._rows(1,'Company',products,sales_data)[1][1][-2:],[0,100])

    def test_missing_mapping_does_not_export(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(sheets.SheetExportError): sheets.export_company(1, 'A', [], [])

if __name__ == '__main__': unittest.main()
