"""Cost reporting uses immutable per-sale-item totals, not current stock costs."""
from contextlib import closing
from datetime import date, datetime, timezone
import sqlite3
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

import app
import reports


class CostReportTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.execute('PRAGMA foreign_keys=ON')
        self.db.executescript(app.SCHEMA)
        # Some old app schemas do not yet include the cost migration.
        self.db.executescript('''
            CREATE TABLE IF NOT EXISTS product_costs (
                company_id INTEGER NOT NULL, product_id INTEGER NOT NULL,
                stock_value_cents INTEGER,
                PRIMARY KEY (company_id, product_id),
                FOREIGN KEY (product_id, company_id) REFERENCES products(id, company_id)
            );
            CREATE TABLE IF NOT EXISTS sale_item_costs (
                company_id INTEGER NOT NULL, sale_item_id INTEGER NOT NULL,
                cost_total_cents INTEGER,
                PRIMARY KEY (company_id, sale_item_id),
                FOREIGN KEY (sale_item_id) REFERENCES sale_items(id)
            );
        ''')
        self.db.executemany('INSERT INTO companies VALUES (?,?)', [(1, 'Alpha'), (2, 'Beta')])
        self.db.executemany('''INSERT INTO users
            (id,company_id,name,email,password_hash,salt,role,disabled)
            VALUES (?,?,?,?,'x','x','owner',0)''',
            [(1,1,'A','a@example.invalid'), (2,2,'B','b@example.invalid')])
        for i in range(1, 8):
            self.db.execute('INSERT INTO products (id,company_id,name,sku,category,price_cents,quantity,reorder_level) VALUES (?,?,?,?,?,?,?,?)',
                            (i, 1, f'Current {i}', f'SKU{i}', '', 100, 4, 1))
        self.db.execute('INSERT INTO products (id,company_id,name,sku,category,price_cents,quantity,reorder_level) VALUES (8,2,\'Beta private\',\'SKU1\',\'\',100,4,1)')
        self.zone = ZoneInfo('Africa/Lagos')
        self.week = reports.Week(date(2025, 1, 6), date(2025, 1, 13), self.zone)
        self.month = reports.Month(date(2025, 1, 1), date(2025, 2, 1), self.zone)
        self.now = datetime(2025, 2, 1, tzinfo=timezone.utc)

    def sale(self, sale_id, company, product, name, sku, qty, price, cost='missing',
             stamp='2025-01-07T12:00:00Z'):
        self.db.execute('INSERT INTO sales VALUES (?,?,?,?,?,?)',
                        (sale_id, company, stamp, qty * price, 'A', ''))
        item_id = self.db.execute('''INSERT INTO sale_items
            (company_id,sale_id,product_id,name,sku,quantity,unit_price_cents)
            VALUES (?,?,?,?,?,?,?)''', (company, sale_id, product, name, sku, qty, price)).lastrowid
        if cost != 'missing':
            self.db.execute('INSERT INTO sale_item_costs (company_id,sale_item_id,cost_total_cents) VALUES (?,?,?)',
                            (company, item_id, cost))
        return item_id

    def read(self, window=None, company=1):
        self.db.commit()
        return reports.read_reports(self.db, window or self.week, company_id=company, generated_at=self.now)[1][0]

    def test_unknown_null_and_missing_costs_propagate_by_product_and_totals(self):
        self.sale(1, 1, 1, 'Old name', 'OLD', 2, 101, 150)
        self.sale(2, 1, 1, 'Sold name', 'NEW', 3, 99, None)
        self.sale(3, 1, 2, 'Legacy', 'B', 4, 100)
        self.sale(4, 1, 3, 'Free purchase', 'C', 1, 20, 0)
        detail = reports.report_detail(self.read())
        self.assertEqual(detail['unknown_cost_units'], 7)
        self.assertIsNone(detail['total_cost_cents'])
        self.assertIsNone(detail['gross_profit_cents'])
        products = {p['sku']: p for p in detail['product_summary']}
        self.assertEqual(products['NEW'], {'name':'Sold name', 'sku':'NEW', 'units':5,
                         'revenue_cents':499, 'cost_total_cents':None,
                         'gross_profit_cents':None, 'unknown_cost_units':3,
                         'discount_cents':None, 'unknown_discount_units':5})
        self.assertIsNone(products['B']['cost_total_cents'])
        self.assertEqual(products['C']['cost_total_cents'], 0)
        self.assertEqual(products['C']['gross_profit_cents'], 20)
        self.assertNotIn('OLD', products)
        _, body = reports.render_report(self.read(), self.week, self.now, 'NGN')
        self.assertIn('Unknown cost of items sold; Unknown gross profit/loss', body)
        self.assertIn('Known cost of items sold only: NGN 1.50', body)
        self.assertIn('7 items with unknown cost', body)

    def test_full_grouping_known_cost_loss_tenant_and_exact_integer_cents(self):
        for i in range(1, 8):
            self.sale(i, 1, i, f'Sold {i}', f'S{i}', i, 101, 102*i if i == 1 else i)
        self.sale(8, 2, 8, 'Beta secret', 'S1', 2, 999, 4)
        report = self.read()
        detail = reports.report_detail(report)
        self.assertEqual(len(detail['product_summary']), 7)
        self.assertEqual(len(report.top_units), 5)
        self.assertEqual(len(report.top_revenue), 5)
        self.assertEqual(report.units_sold, 28)
        self.assertEqual(report.sales_cents, 2828)
        self.assertEqual(detail['total_cost_cents'], 129)
        self.assertEqual(detail['gross_profit_cents'], 2699)
        first = next(p for p in detail['product_summary'] if p['sku'] == 'S1')
        self.assertEqual(first['gross_profit_cents'], -1)
        beta = reports.report_detail(self.read(company=2))
        self.assertEqual(len(beta['product_summary']), 1)
        self.assertEqual(beta['gross_profit_cents'], 1994)
        _, body = reports.render_report(report, self.week, self.now)
        self.assertIn('Sold 1 (S1): 1 items; 1.01 sales; 1.02 cost of items sold; -0.01 gross profit/loss', body)
        self.assertIn('Sold 7 (S7)', body)
        self.assertIn('Totals: 28 items; 28.28 sales; 1.29 cost of items sold; 26.99 gross profit/loss', body)
        self.assertNotIn('Beta secret', body)

    def test_weekly_and_monthly_email_and_boundaries_without_smtp(self):
        self.sale(1, 1, 1, 'Included', 'I', 1, 101, 51)
        self.sale(2, 1, 2, 'Earlier month', 'M', 2, 100, 99, '2025-01-02T12:00:00Z')
        self.sale(3, 1, 3, 'Outside', 'O', 1, 500, 10, '2025-01-31T23:00:00Z')
        with patch.object(reports.smtplib, 'SMTP', side_effect=AssertionError('network')), \
             patch.object(reports.smtplib, 'SMTP_SSL', side_effect=AssertionError('network')):
            week = self.read(self.week)
            month = self.read(self.month)
            wsubject, wbody = reports.render_report(week, self.week, self.now)
            msubject, mbody = reports.render_report(month, self.month, self.now)
        self.assertIn('Weekly stock report', wsubject)
        self.assertIn('Monthly stock report', msubject)
        self.assertIn('Totals: 1 items; 1.01 sales; 0.51 cost of items sold; 0.50', wbody)
        self.assertIn('Totals: 3 items; 3.01 sales; 1.50 cost of items sold; 1.51', mbody)
        self.assertIn('Earlier month (M)', mbody)
        self.assertNotIn('Outside (O)', mbody)
        self.assertIn('excludes other expenses', wbody)
        self.assertIn('excludes other expenses', mbody)

    def test_old_read_only_schema_without_cost_table_is_explicitly_unknown(self):
        self.sale(1, 1, 1, 'Legacy', 'L', 2, 123)
        self.db.execute('DROP TABLE sale_item_costs')
        self.db.commit()
        self.db.execute('PRAGMA query_only=ON')
        report = self.read()
        self.assertIsNone(reports.report_detail(report)['total_cost_cents'])
        self.assertEqual(report.unknown_cost_units, 2)
        _, body = reports.render_report(report, self.week, self.now)
        self.assertIn('the database needs a cost update', body)

    def test_delivery_contains_the_full_grouped_summary_for_each_period(self):
        for i in range(1, 8):
            self.sale(i, 1, i, f'Sold {i}', f'S{i}', 1, 100, 50)
        self.db.commit()
        self.db.executescript(reports.DELIVERY_SCHEMA + ';' + reports.MONTHLY_DELIVERY_SCHEMA + ';')
        self.db.isolation_level = None  # Matches the report job's autocommit connection.
        config = reports.SMTPConfig('smtp.invalid', 587, 'x', 'x', 'from@example.invalid', 'starttls')
        with patch.object(reports, 'send_email') as send, \
             patch.object(reports.smtplib, 'SMTP', side_effect=AssertionError('network')):
            for window in (self.week, self.month):
                generated, all_reports = reports.read_reports(self.db, window, generated_at=self.now)
                result = reports.deliver(self.db, all_reports, window, generated, None, config)
                self.assertEqual(result, (2, 0, 0))
        alpha = [call.args for call in send.call_args_list if call.args[1] == 'a@example.invalid']
        self.assertEqual(len(alpha), 2)
        for _, _, _, body in alpha:
            self.assertIn('Sold 7 (S7)', body)
            self.assertIn('Totals: 7 items; 7.00 sales; 3.50 cost of items sold; 3.50 gross profit/loss', body)
            self.assertIn('excludes other expenses', body)

    def test_discount_totals_are_explicit_and_legacy_discount_is_unknown(self):
        self.sale(1, 1, 1, 'Discounted', 'D', 2, 900, 600)
        item_id = self.db.execute('SELECT id FROM sale_items WHERE sale_id=1').fetchone()[0]
        self.db.execute('UPDATE sale_items SET reference_price_cents=1000,price_type="retail",discount_cents=200 WHERE id=?',(item_id,))
        self.sale(2, 1, 2, 'Legacy', 'L', 1, 500, 300)
        report = self.read()
        detail = reports.report_detail(report)
        self.assertIsNone(detail['discount_cents'])
        self.assertEqual(report.known_discount_cents, 200)
        self.assertEqual(detail['unknown_discount_units'], 1)
        self.assertIsNone(detail['discount_cents'])
        self.assertIsNone(next(p for p in detail['product_summary'] if p['sku']=='L')['discount_cents'])
        _, body = reports.render_report(report, self.week, self.now)
        self.assertIn('Discounts given: Unknown', body)
        self.assertIn('Sales before discounts: Unknown', body)

    def test_no_sales_has_zero_totals_not_unknown(self):
        detail = reports.report_detail(self.read())
        self.assertEqual(detail, {'product_summary':[], 'total_cost_cents':0,
                                  'gross_profit_cents':0, 'unknown_cost_units':0,
                                  'discount_cents':0, 'unknown_discount_units':0})


if __name__ == '__main__':
    unittest.main()
