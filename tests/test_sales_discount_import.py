import sqlite3
import unittest

import app


class ImportedSaleDiscountTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.db.row_factory = sqlite3.Row
        self.db.execute('PRAGMA foreign_keys=ON')
        self.db.executescript(app.SCHEMA)
        self.db.execute('INSERT INTO companies(id,name) VALUES(1,"Shop")')
        self.product_id = self.db.execute('''INSERT INTO products
            (company_id,name,sku,category,price_cents,quantity,reorder_level)
            VALUES(1,"Widget","W-1","Test",1000,5,0)''').lastrowid
        self.db.commit()

    def tearDown(self):
        self.db.close()

    def test_imported_sold_price_is_recorded_as_discount_against_reference(self):
        item = {'row_number': 2, 'sku': 'W-1', 'quantity': 2,
                'unit_price_cents': 900, 'cost_total_cents': 1200}
        sale = {'sale_key': 'SALE-1', 'created_at': '2026-12-08T10:00:00Z',
                'created_by': 'Owner', 'note': 'Approved discount', 'items': [item]}
        app.commit_sales_import(self.db, 1, {'name': 'Owner'},
            {'errors': [], 'rows': [item], 'groups': [sale]}, 'hash', False)
        recorded = self.db.execute('''SELECT unit_price_cents,original_price_cents,
            reference_price_cents,price_type,discount_cents FROM sale_items''').fetchone()
        self.assertEqual(tuple(recorded), (900, 1000, 1000, 'retail', 200))


if __name__ == '__main__':
    unittest.main()
