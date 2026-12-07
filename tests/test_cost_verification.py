"""Independent, offline-only integration verification of weighted costing and exports."""
import csv
import http.client
import io
import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from uuid import uuid4

import app
import sheets


class CostVerification(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        previous_db = app.DB
        app.DB = str(Path(self.tmp.name) / 'verify.sqlite')
        self.addCleanup(setattr, app, 'DB', previous_db)
        app.init_db()
        with app.connect() as db:
            db.execute("INSERT INTO companies VALUES (1,'Local')")
            db.execute("INSERT INTO users VALUES (1,1,'Owner','owner@example.invalid','x','x','owner',0)")
            db.execute('INSERT INTO sessions VALUES (?,?,?,?)', (app.token_hash('a' * 43), 1, 'csrf', 4102444800))
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': .01}, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def call(self, method, path, body=None, sync=False):
        headers = {'Cookie': 'session=' + 'a' * 43, 'X-CSRF-Token': 'csrf'}
        if sync:
            headers.update({'X-Sync-Company': '1', 'X-Sync-User': '1'})
        if body is not None:
            headers['Content-Type'] = 'application/json'
            body = json.dumps(body)
        conn = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=10)
        try:
            conn.request(method, path, body, headers)
            response = conn.getresponse()
            raw = response.read().decode('utf-8')
            if path != '/api/export.csv':
                raw = json.loads(raw)
            return response.status, raw
        finally:
            conn.close()

    def product(self, sku, qty, cost=None):
        body = {'name': sku, 'sku': sku, 'quantity': qty, 'reorder_level': 0, 'price_cents': 500}
        if cost is not None:
            body['purchase_cost_cents'] = cost
        status, product = self.call('POST', '/api/products', body)
        self.assertEqual(status, 201, product)
        return product

    def sale(self, pid, quantity):
        status, result = self.call('POST', '/api/sales', {'items': [{'product_id': pid, 'quantity': quantity}]})
        self.assertEqual(status, 201, result)
        return result

    def test_costs_reports_and_exports(self):
        # Exercise exactly the payload used to sync an offline restock, and replay it.
        p = self.product('WEIGHTED', 10, 200)
        self.assertEqual((p['stock_value_cents'], p['average_cost_cents']), (2000, 200))
        adjustment = {'delta': 10, 'reason': 'Delivery', 'purchase_cost_cents': 400,
                      'client_adjustment_id': str(uuid4()), 'product_token': p['product_token']}
        path = f"/api/products/{p['id']}/adjust"
        status, first = self.call('POST', path, adjustment, sync=True)
        self.assertEqual((status, first['quantity'], first['replayed']), (200, 20, False))
        status, repeat = self.call('POST', path, adjustment, sync=True)
        self.assertEqual((status, repeat['quantity'], repeat['replayed']), (200, 20, True))
        items = self.call('GET', '/api/products')[1]
        current = next(item for item in items if item['id'] == p['id'])
        self.assertEqual((current['quantity'], current['stock_value_cents'], current['average_cost_cents']), (20, 6000, 300))
        self.assertEqual(self.sale(p['id'], 3)['total_cents'], 1500)
        line = self.call('GET', '/api/sales')[1][0]['items'][0]
        self.assertEqual((line['cost_total_cents'], line['gross_profit_cents']), (900, 600))
        current = next(item for item in self.call('GET', '/api/products')[1] if item['id'] == p['id'])
        self.assertEqual((current['quantity'], current['stock_value_cents'], current['average_cost_cents']), (17, 5100, 300))

        # A legacy missing sale-cost row and unknown old stock must remain unknown;
        # later correction must not rewrite either historical sale.
        legacy = self.product('LEGACY', 3)
        self.sale(legacy['id'], 1)
        with app.connect() as db:
            db.execute('DELETE FROM sale_item_costs WHERE sale_item_id=(SELECT max(id) FROM sale_items)')
        status, _ = self.call('POST', f"/api/products/{legacy['id']}/adjust",
                              {'delta': 1, 'reason': 'New batch', 'purchase_cost_cents': 400})
        self.assertEqual(status, 200)
        current = next(item for item in self.call('GET', '/api/products')[1] if item['id'] == legacy['id'])
        self.assertIsNone(current['stock_value_cents'])
        self.sale(legacy['id'], 1)
        status, _ = self.call('POST', f"/api/products/{legacy['id']}/set-cost", {'purchase_cost_cents': 100})
        self.assertEqual(status, 200)
        self.sale(legacy['id'], 1)
        sales = self.call('GET', '/api/sales')[1]
        legacy_lines = [s['items'][0] for s in sales if s['items'][0]['sku'] == 'LEGACY']
        self.assertEqual([(x['cost_total_cents'], x['gross_profit_cents']) for x in legacy_lines],
                         [(100, 400), (None, None), (None, None)])

        # Prove the grouped report is not truncated to top five products.
        for n in range(5):
            extra = self.product(f'EXTRA{n}', 1, 0)
            self.sale(extra['id'], 1)
        status, report = self.call('GET', '/api/reports?period=day')
        self.assertEqual(status, 200, report)
        by_sku = {x['sku']: x for x in report['product_summary']}
        self.assertEqual(len(by_sku), 7)
        self.assertEqual((by_sku['WEIGHTED']['units'], by_sku['WEIGHTED']['revenue_cents'],
                          by_sku['WEIGHTED']['cost_total_cents'], by_sku['WEIGHTED']['gross_profit_cents']),
                         (3, 1500, 900, 600))
        self.assertEqual((by_sku['LEGACY']['unknown_cost_units'], by_sku['LEGACY']['cost_total_cents'],
                          by_sku['LEGACY']['gross_profit_cents']), (2, None, None))
        self.assertEqual((report['unknown_cost_units'], report['total_cost_cents'], report['gross_profit_cents']), (2, None, None))

        status, raw = self.call('GET', '/api/export.csv')
        self.assertEqual(status, 200)
        csv_rows = {r['sku']: r for r in csv.DictReader(io.StringIO(raw))}
        self.assertEqual((csv_rows['WEIGHTED']['average_purchase_cost_cents'], csv_rows['WEIGHTED']['stock_value_at_cost_cents']), ('300', '5100'))
        # Directly generate Sheets rows from live API outputs; no Sheets request.
        products = self.call('GET', '/api/products')[1]
        inventory_rows, sale_rows = sheets._rows(1, 'Local', products, self.call('GET', '/api/sales')[1])
        inventory = [dict(zip(inventory_rows[0], row)) for row in inventory_rows[1:]]
        exported_sales = [dict(zip(sale_rows[0], row)) for row in sale_rows[1:]]
        weighted = next(row for row in inventory if row['sku'] == 'WEIGHTED')
        weighted_sale = next(row for row in exported_sales if row['item_sku'] == 'WEIGHTED')
        self.assertEqual((weighted['average_purchase_cost_cents'], weighted['stock_value_at_cost_cents']), (300, 5100))
        self.assertEqual((weighted_sale['item_cost_cents'], weighted_sale['item_gross_profit_cents']), (900, 600))
        unknown = [r for r in exported_sales if r['item_sku'] == 'LEGACY' and r['item_cost_cents'] == '']
        self.assertEqual(len(unknown), 2)
        self.assertTrue(all(r['item_gross_profit_cents'] == '' for r in unknown))


    def test_queued_restock_does_not_apply_to_replacement_product(self):
        """A queued restock cannot affect a replacement product with the same ID."""
        old = self.product('OLD', 10, 200)
        queued = {'delta': 10, 'reason': 'Delivery for OLD', 'purchase_cost_cents': 400,
                  'client_adjustment_id': str(uuid4()), 'product_token': old['product_token']}
        status, _ = self.call('DELETE', f"/api/products/{old['id']}")
        self.assertEqual(status, 200)
        replacement = self.product('NEW', 5, 100)
        self.assertEqual(replacement['id'], old['id'])
        self.assertNotEqual(replacement['product_token'], old['product_token'])
        status, _ = self.call('POST', f"/api/products/{old['id']}/adjust", queued, sync=True)
        # An old queued transaction must never be applied to a different product.
        self.assertEqual(status, 409)
        current = next(p for p in self.call('GET', '/api/products')[1] if p['id'] == replacement['id'])
        self.assertEqual((current['sku'], current['quantity'], current['stock_value_cents']), ('NEW', 5, 500))


if __name__ == '__main__':
    unittest.main()
