from datetime import datetime, timezone
from contextlib import closing
import json
import os
import sqlite3
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from unittest.mock import patch
from zoneinfo import ZoneInfo

import app
import reports
from tests.test_backend import Client

NOW = datetime(2025, 3, 10, 15, 15, 40, 500000, tzinfo=timezone.utc)


class ManualReportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.old_db = app.DB
        app.DB = os.path.join(self.temp.name, 'db.sqlite')
        self.addCleanup(setattr, app, 'DB', self.old_db)
        app.init_db()
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.clients = {}
        with closing(app.connect()) as db, db:
            db.executemany('INSERT INTO companies VALUES (?,?)', [(1,'Alpha'),(2,'Other')])
            for uid, role, company, disabled in [(1,'owner',1,0),(2,'manager',1,0),(3,'staff',1,0),(4,'viewer',1,0),(5,'owner',2,0),(6,'manager',1,1)]:
                db.execute('INSERT INTO users VALUES (?,?,?, ?,?,?,?,?)', (uid,company,role, f'{uid}@example.com','x','x',role,disabled))
                token = str(uid) * 43
                db.execute('INSERT INTO sessions VALUES (?,?,?,?)', (app.token_hash(token),uid,'csrf', 4102444800))
                client = Client(self.server.server_port)
                client.cookie = 'session=' + token
                self.clients[uid] = client
            db.executemany('INSERT INTO products (id,company_id,name,sku,category,price_cents,quantity,reorder_level) VALUES (?,?,?,?,?,?,?,?)', [
                (1,1,'Current Widget','A','',125,1,1), (2,2,'Secret','B','',600,20,1)])
            db.executemany('INSERT INTO sales VALUES (?,?,?,?,?,?)', [
                (1,1,'2025-03-09T23:00:00.000Z',100,'test',''), # local start
                (2,1,'2025-03-10T15:15:40.500Z',200,'test',''), # exact now
                (3,1,'2025-03-10T15:15:40.501Z',400,'test',''), # future in same second
                (4,1,'2025-03-09T22:59:59.999Z',800,'test',''),
                (5,2,'2025-03-10T10:00:00Z',3000,'test','')])
            db.executemany('INSERT INTO sale_items (company_id,sale_id,product_id,name,sku,quantity,unit_price_cents) VALUES (?,?,?,?,?,?,?)', [
                (1,1,1,'Old Widget','A',1,100),(1,2,1,'Sold Widget','A',2,100),
                (1,3,1,'Future Widget','A',4,100),(1,4,1,'Before Widget','A',8,100),
                (2,5,2,'Secret','B',5,600)])
        original = reports.manual_window
        patcher = patch.object(reports, 'manual_window', side_effect=lambda period, zone, now=NOW: original(period, zone, now))
        patcher.start(); self.addCleanup(patcher.stop)

    def test_auth_and_validation(self):
        self.assertEqual(Client(self.server.server_port).request('GET','/api/reports?period=day')[0], 401)
        for uid in (3,4):
            self.assertEqual(self.clients[uid].request('GET','/api/reports?period=day')[0],403)
        self.assertEqual(self.clients[6].request('GET','/api/reports?period=day')[0],401)
        for query in ('','?period=','?period=weekly','?period=day&period=month','?period=day&company_id=2'):
            self.assertEqual(self.clients[1].request('GET','/api/reports'+query)[0],400)
        self.assertEqual(self.clients[2].request('GET','/api/reports?period=week')[0],200)

    def test_contract_isolation_and_fractional_as_of(self):
        status, data, headers = self.clients[1].request('GET','/api/reports?period=day')
        self.assertEqual(status, 200)
        self.assertEqual(set(data), {'company_name','period','label','start','end','timezone','generated_at','sales_count','total_cents','units_sold','average_cents','top_units','top_revenue','inventory_units','inventory_cents','low_stock','product_summary','total_cost_cents','gross_profit_cents','unknown_cost_units','discount_cents','unknown_discount_units','sales_before_discount_cents'})
        self.assertEqual((data['company_name'],data['sales_count'],data['total_cents'],data['units_sold'],data['average_cents']), ('Alpha',2,300,3,150))
        self.assertEqual(data['top_units'], [{'name':'Sold Widget','sku':'A','units':3,'revenue_cents':300}])
        self.assertEqual(data['top_revenue'], data['top_units'])
        self.assertEqual((data['inventory_units'],data['inventory_cents']), (1,125))
        self.assertEqual(data['low_stock'],[{'name':'Current Widget','sku':'A','quantity':1,'reorder_level':1}])
        self.assertEqual(data['start'], '2025-03-10T00:00:00+01:00')
        self.assertEqual(data['end'], '2025-03-10T16:15:40.500000+01:00')
        self.assertEqual(data['end'],data['generated_at'])
        self.assertIn('as of', data['label'])
        self.assertNotIn('Secret',json.dumps(data)); self.assertNotIn('@example.com',json.dumps(data))
        self.assertEqual(headers['Cache-Control'],'no-store')
        other = self.clients[5].request('GET','/api/reports?period=day')[1]
        self.assertEqual((other['company_name'],other['total_cents'] ),('Other',3000))
        self.assertNotIn('Widget',json.dumps(other))

    def test_stock_only_excludes_archived_products_keeps_prior_sales(self):
        with closing(app.connect()) as db, db:
            db.execute('UPDATE products SET archived=1 WHERE id=1')
            db.execute('INSERT INTO products (id,company_id,name,sku,category,price_cents,price_known,quantity,reorder_level) '
                       "VALUES (3,1,'No price','C','',0,0,2,2)")
        code, stock, headers = self.clients[1].request('GET','/api/reports?period=stock')
        self.assertEqual(code, 200)
        self.assertEqual(headers['Cache-Control'], 'no-store')
        self.assertEqual(stock['period'], 'stock')
        self.assertEqual(stock['inventory_units'], 2)
        self.assertIsNone(stock['inventory_cents'])
        self.assertEqual(stock['low_stock'], [{'name':'No price','sku':'C','quantity':2,'reorder_level':2}])
        self.assertNotIn('product_summary', stock)
        self.assertEqual(self.clients[3].request('GET','/api/reports?period=stock')[0], 403)
        with closing(app.connect()) as db, db:
            calls = []
            db.set_trace_callback(calls.append)
            reports.inventory_snapshot(db, 1, ZoneInfo('Africa/Lagos'))
        self.assertNotIn(' FROM SALES ', ' '.join(calls).upper())
        self.assertNotIn('SALE_ITEMS', ' '.join(calls).upper())
        _, sales, _ = self.clients[1].request('GET','/api/reports?period=day')
        self.assertEqual(sales['units_sold'], 3)
        self.assertEqual(sales['product_summary'][0]['name'], 'Sold Widget')
        self.assertEqual(sales['inventory_units'], 2)
        self.assertIsNone(sales['gross_profit_cents'])
        self.assertIsNone(sales['discount_cents'])

    def test_periods_and_local_dst_boundaries(self):
        zone=ZoneInfo('America/New_York')
        now=datetime(2025,3,10,5,30,tzinfo=timezone.utc)
        starts = {'day':'2025-03-10T00:00:00-04:00','3days':'2025-03-08T00:00:00-05:00', 'week':'2025-03-10T00:00:00-04:00','month':'2025-03-01T00:00:00-05:00','year':'2025-01-01T00:00:00-05:00'}
        for period, start in starts.items():
            window=reports.manual_window(period,zone,now)
            self.assertEqual(window.start.isoformat(),start)
            self.assertTrue(window.end.isoformat().endswith('-04:00'))
            self.assertEqual(self.clients[1].request('GET','/api/reports?period='+period)[0],200)

    def test_scoped_read_does_not_read_recipients_or_other_company(self):
        calls=[]
        with closing(app.connect()) as db, db:
            db.set_trace_callback(calls.append)
            reports.read_reports(db,reports.manual_window('day',ZoneInfo('UTC'),NOW), company_id=1)
        sql='\n'.join(calls).lower()
        self.assertNotIn('from users',sql)
        self.assertIn('where id=1',sql)
        self.assertNotIn('company_id=2',sql)

    def test_all_metrics_use_one_snapshot(self):
        # WAL allows a separate writer to commit after our first snapshot read.
        with sqlite3.connect(app.DB) as setup:
            setup.execute('PRAGMA journal_mode=WAL')
        with closing(app.connect()) as reader, reader:
            changed = []
            def trace(sql):
                if not changed and 'SELECT s.total_cents' in sql:
                    changed.append(True)
                    with sqlite3.connect(app.DB) as writer:
                        writer.execute('UPDATE products SET quantity=99 WHERE id=1')
                        writer.execute("INSERT INTO sales VALUES (50,1,'2025-03-10T12:00:00Z',900,'x','')")
                        writer.commit()
            reader.set_trace_callback(trace)
            _, result = reports.read_reports(reader, reports.manual_window('day', ZoneInfo('Africa/Lagos'), NOW), company_id=1)
        self.assertTrue(changed)
        self.assertEqual((result[0].sale_count, result[0].inventory_units), (2,1))
        with closing(app.connect()) as reader, reader:
            _, fresh = reports.read_reports(reader, reports.manual_window('day', ZoneInfo('Africa/Lagos'), NOW), company_id=1)
        self.assertEqual((fresh[0].sale_count, fresh[0].inventory_units), (3,99))
