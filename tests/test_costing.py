import hashlib
import csv
import io
import http.client
import json
import os
import sqlite3
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer
from uuid import uuid4

import app

MAX = 9223372036854775807


class CostingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.old_db = app.DB
        app.DB = os.path.join(self.temp.name, 'test.db')
        self.addCleanup(setattr, app, 'DB', self.old_db)
        app.init_db()
        with app.connect() as db:
            db.executemany('INSERT INTO companies VALUES (?,?)', [(1, 'A'), (2, 'B')])
            for uid, company, role in [(1,1,'owner'),(2,2,'owner'),(3,1,'staff'),(4,1,'manager')]:
                db.execute('INSERT INTO users VALUES (?,?,?,?,?,?,?,?)', (uid,company,role,f'{uid}@example.com','x','x',role,0))
                db.execute('INSERT INTO sessions VALUES (?,?,?,?)', (app.token_hash(str(uid)*43),uid,'csrf',4102444800))
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': .01}, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def req(self, method, path, body=None, uid=1, headers=None):
        h = {'Cookie':'session='+str(uid)*43, 'X-CSRF-Token':'csrf', **(headers or {})}
        if body is not None:
            h['Content-Type'] = 'application/json'
            body = json.dumps(body)
        c = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=10)
        try:
            c.request(method,path,body,h)
            r=c.getresponse(); data=json.loads(r.read())
            return r.status,data
        finally:
            c.close()

    def product(self, qty=0, cost=None, sku='A', price=100):
        data={'name':sku,'sku':sku,'price_cents':price,'quantity':qty,'reorder_level':0}
        if cost is not None: data['purchase_cost_cents']=cost
        status, p = self.req('POST','/api/products',data)
        self.assertEqual(status,201,p)
        return p

    def get(self, pid):
        return next(p for p in self.req('GET','/api/products')[1] if p['id']==pid)

    def sale(self, pid, qty):
        return self.req('POST','/api/sales',{'items':[{'product_id':pid,'quantity':qty}]})

    def adjust(self, pid, delta, **kw):
        return self.req('POST',f'/api/products/{pid}/adjust',{'delta':delta,'reason':'test',**kw})

    def test_csv_cost_columns_preserve_unknown_and_known_zero(self):
        self.product(3, 125, sku='Known')
        self.product(1, None, sku='Unknown')
        self.product(1, 0, sku='Free')
        c = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=10)
        c.request('GET', '/api/export.csv', headers={'Cookie':'session='+ '1'*43})
        response = c.getresponse()
        self.assertEqual(response.status, 200)
        rows = list(csv.DictReader(io.StringIO(response.read().decode('utf-8'))))
        c.close()
        by_sku = {row['sku']:row for row in rows}
        self.assertEqual(by_sku['Known']['average_purchase_cost_cents'], '125')
        self.assertEqual(by_sku['Known']['stock_value_at_cost_cents'], '375')
        self.assertEqual(by_sku['Unknown']['average_purchase_cost_cents'], '')
        self.assertEqual(by_sku['Free']['stock_value_at_cost_cents'], '0')

    def test_weighted_cost_and_depletion_with_negative_gross(self):
        p=self.product(2,1,price=0); pid=p['id']
        self.assertEqual((p['stock_value_cents'],p['average_cost_cents']),(2,1))
        self.assertEqual(self.adjust(pid,1,purchase_cost_cents=2)[0],200)
        self.assertEqual((self.get(pid)['stock_value_cents'],self.get(pid)['average_cost_cents']),(4,1))
        self.assertEqual(self.sale(pid,1)[0],201)
        self.assertEqual(self.get(pid)['stock_value_cents'],3)
        self.assertEqual(self.sale(pid,1)[0],201) # 3/2 rounds half-up to 2
        self.assertEqual(self.get(pid)['stock_value_cents'],1)
        self.assertEqual(self.sale(pid,1)[0],201)
        self.assertEqual((self.get(pid)['quantity'],self.get(pid)['stock_value_cents'],self.get(pid)['average_cost_cents']),(0,0,None))
        lines=[s['items'][0] for s in self.req('GET','/api/sales')[1]]
        self.assertEqual([x['cost_total_cents'] for x in lines],[1,2,1])
        self.assertEqual([x['gross_profit_cents'] for x in lines],[-1,-2,-1])

    def test_adjustments_and_unknown_stock(self):
        p=self.product(3,2); pid=p['id']
        self.adjust(pid,1,purchase_cost_cents=1) # value 7 / 4
        self.assertEqual(self.adjust(pid,-2)[0],200) # round 3.5 to 4
        self.assertEqual(self.get(pid)['stock_value_cents'],3)
        self.assertEqual(self.adjust(pid,-3)[0],409)
        self.assertEqual(self.get(pid)['stock_value_cents'],3)
        self.adjust(pid,1) # unknown cost arrival contaminates entire balance
        self.assertIsNone(self.get(pid)['stock_value_cents'])
        self.assertEqual(self.sale(pid,1)[0],201)
        self.assertIsNone(self.req('GET','/api/sales')[1][0]['items'][0]['cost_total_cents'])
        self.adjust(pid,-2)
        self.assertEqual(self.get(pid)['stock_value_cents'],0)
        self.adjust(pid,2,purchase_cost_cents=3)
        self.assertEqual(self.get(pid)['stock_value_cents'],6)
        self.assertEqual(self.adjust(pid,-1,purchase_cost_cents=1)[0],400)

    def test_legacy_unknown_and_set_cost_audit_snapshot(self):
        p=self.product(4); pid=p['id']
        self.assertIsNone(p['stock_value_cents'])
        self.sale(pid,1)
        status, updated=self.req('POST',f'/api/products/{pid}/set-cost',{'purchase_cost_cents':75},uid=4)
        self.assertEqual(status,200)
        self.assertEqual((updated['quantity'],updated['stock_value_cents'],updated['average_cost_cents']),(3,225,75))
        self.sale(pid,1)
        sales=self.req('GET','/api/sales')[1]
        self.assertEqual((sales[0]['items'][0]['cost_total_cents'],sales[0]['items'][0]['gross_profit_cents']),(75,25))
        self.assertIsNone(sales[1]['items'][0]['cost_total_cents'])
        self.assertIsNone(sales[1]['items'][0]['gross_profit_cents'])
        with app.connect() as db:
            e=db.execute('SELECT * FROM cost_events').fetchone()
            self.assertEqual((e['company_id'],e['product_id'],e['prior_value_cents'],e['new_value_cents'],e['actor_id']),(1,pid,None,225,4))
            self.assertTrue(e['created_at'])
        self.assertEqual(self.req('POST',f'/api/products/{pid}/set-cost',{'purchase_cost_cents':1},uid=2)[0],404)
        self.assertEqual(self.req('POST',f'/api/products/{pid}/set-cost',{'purchase_cost_cents':1},uid=3)[0],403)
        self.assertEqual(self.req('POST',f'/api/products/{pid}/set-cost',{'purchase_cost_cents':1},headers={'X-CSRF-Token':'bad'})[0],403)

    def test_restock_idempotency_and_old_hash(self):
        product=self.product(); pid=product['id']; key=str(uuid4()); headers={'X-Sync-Company':'1','X-Sync-User':'1'}
        body={'delta':2,'reason':'test','client_adjustment_id':key,'purchase_cost_cents':30,'product_token':product['product_token']}
        path=f'/api/products/{pid}/adjust'
        self.assertEqual(self.req('POST',path,body,headers=headers)[1]['replayed'],False)
        self.assertEqual(self.req('POST',path,body,headers=headers)[1]['replayed'],True)
        self.assertEqual(self.req('POST',path,{**body,'purchase_cost_cents':31},headers=headers)[0],409)
        self.assertEqual(self.req('POST',path,{k:v for k,v in body.items() if k!='purchase_cost_cents'},headers=headers)[0],409)
        self.assertEqual((self.get(pid)['quantity'],self.get(pid)['stock_value_cents']),(2,60))
        old_id=str(uuid4())
        oldhash=hashlib.sha256(json.dumps([pid,1,'legacy'],ensure_ascii=True,separators=(',',':')).encode('ascii')).hexdigest()
        with app.connect() as db:
            db.execute('INSERT INTO adjustment_replays VALUES (?,?,?,?,?,?)',(1,1,old_id,oldhash,pid,3))
        status,replay=self.req('POST',path,{'delta':1,'reason':'legacy','client_adjustment_id':old_id},headers=headers)
        self.assertEqual((status,replay['replayed'],replay['quantity']),(200,True,3))
        self.assertEqual(self.get(pid)['quantity'],2)

    def test_overflow_rolls_back_and_type_checks(self):
        p=self.product(1,MAX); pid=p['id']
        self.assertEqual(self.adjust(pid,1,purchase_cost_cents=1)[0],400)
        self.assertEqual((self.get(pid)['quantity'],self.get(pid)['stock_value_cents']),(1,MAX))
        self.assertEqual(self.req('POST',f'/api/products/{pid}/set-cost',{'purchase_cost_cents':MAX+1})[0],400)
        self.assertEqual(self.req('POST',f'/api/products/{pid}/set-cost',{'purchase_cost_cents':True})[0],400)
        self.assertEqual(self.req('POST','/api/products',{'name':'X','sku':'X','price_cents':1,'quantity':2,'reorder_level':0,'purchase_cost_cents':MAX})[0],400)
        self.assertEqual(self.sale(pid,1)[0],201)
        self.assertEqual(self.req('GET','/api/sales')[1][0]['items'][0]['gross_profit_cents'],100-MAX)

    def test_concurrent_sales_serialize_cost_and_stock(self):
        pid=self.product(5,7)['id']; barrier=threading.Barrier(2)
        def run():
            barrier.wait(); return self.sale(pid,4)[0]
        with ThreadPoolExecutor(max_workers=2) as ex:
            statuses=list(ex.map(lambda _: run(),range(2)))
        self.assertEqual(sorted(statuses),[201,409])
        self.assertEqual((self.get(pid)['quantity'],self.get(pid)['stock_value_cents']),(1,7))
        self.assertEqual(self.req('GET','/api/sales')[1][0]['items'][0]['cost_total_cents'],28)

    def test_upgrade_and_composite_foreign_keys(self):
        # Start with the pre-costing schema, not merely rows without costs.
        with app.connect() as db:
            db.executescript('DROP TABLE cost_events; DROP TABLE sale_item_costs; DROP TABLE product_costs; DROP INDEX sale_items_id_company_idx;')
            db.execute('INSERT INTO products VALUES (100,1,\'Legacy\',\'L\',\'\',100,4,0)')
            db.execute('INSERT INTO products VALUES (101,1,\'Empty\',\'E\',\'\',100,0,0)')
            db.execute('INSERT INTO sales VALUES (100,1,\'2020-01-01T00:00:00Z\',100,\'Old\',\'\')')
            db.execute('INSERT INTO sale_items VALUES (100,1,100,100,\'Legacy\',\'L\',1,100)')
        app.init_db(); app.init_db()
        self.assertIsNone(self.get(100)['stock_value_cents'])
        self.assertEqual(self.get(101)['stock_value_cents'],0)
        self.assertIsNone(self.req('GET','/api/sales')[1][0]['items'][0]['cost_total_cents'])
        with app.connect() as db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute('INSERT INTO product_costs VALUES (2,100,0)')
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute('INSERT INTO sale_item_costs VALUES (2,100,0)')


if __name__ == '__main__':
    unittest.main()
