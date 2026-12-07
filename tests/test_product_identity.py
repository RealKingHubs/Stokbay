"""Product-instance identity and upgrade safety for offline sync."""
import hashlib
import http.client
import json
import re
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer
from pathlib import Path
from uuid import uuid4

import app


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=True, separators=(',', ':')).encode('ascii')).hexdigest()


class ProductIdentityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        previous = app.DB
        app.DB = str(Path(tmp.name) / 'identity.sqlite')
        self.addCleanup(setattr, app, 'DB', previous)
        app.init_db()
        with app.connect() as db:
            for cid, letter in ((1, 'a'), (2, 'b')):
                db.execute('INSERT INTO companies VALUES (?,?)', (cid, letter))
                db.execute("INSERT INTO users VALUES (?,?,?,?,?,?,?,0)", (cid,cid,letter,letter+'@example.test','x','x','owner'))
                db.execute('INSERT INTO sessions VALUES (?,?,?,?)', (app.token_hash(letter*43), cid, 'csrf', 4102444800))
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': .01}, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def request(self, method, path, body=None, tenant=1, sync=False):
        letter = 'a' if tenant == 1 else 'b'
        headers = {'Cookie': 'session='+letter*43, 'X-CSRF-Token': 'csrf'}
        if sync:
            headers.update({'X-Sync-Company': str(tenant), 'X-Sync-User': str(tenant)})
        if body is not None:
            body = json.dumps(body)
            headers['Content-Type'] = 'application/json'
        conn = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=10)
        try:
            conn.request(method, path, body, headers)
            response = conn.getresponse()
            return response.status, json.loads(response.read())
        finally:
            conn.close()

    def create(self, name, tenant=1):
        status, result = self.request('POST', '/api/products', {'name':name, 'sku':name, 'quantity':5,
                'price_cents':100, 'purchase_cost_cents':20, 'reorder_level':0}, tenant)
        self.assertEqual(status, 201, result)
        return result

    def sale_payload(self, product, quantity=1):
        return {'client_sale_id':str(uuid4()), 'note':'offline', 'items':[
            {'product_id':product['id'], 'quantity':quantity, 'product_token':product['product_token']}]}

    def restock_payload(self, product):
        return {'client_adjustment_id':str(uuid4()), 'delta':2, 'reason':'delivery',
                'purchase_cost_cents':30, 'product_token':product['product_token']}

    def snapshot(self, tenant=1):
        return (self.request('GET','/api/products',tenant=tenant)[1],
                self.request('GET','/api/movements',tenant=tenant)[1],
                self.request('GET','/api/sales',tenant=tenant)[1])

    def test_reused_id_blocks_old_sale_and_restock_without_effects(self):
        old = self.create('OLD')
        sale = self.sale_payload(old)
        restock = self.restock_payload(old)
        self.assertEqual(self.request('DELETE', f"/api/products/{old['id']}")[0], 200)
        replacement = self.create('NEW')
        self.assertEqual(old['id'], replacement['id'])
        self.assertNotEqual(old['product_token'], replacement['product_token'])
        before = self.snapshot()
        for method, path, payload in [('POST','/api/sales',sale),
                                      ('POST',f"/api/products/{old['id']}/adjust",restock)]:
            status, result = self.request(method, path, payload, sync=True)
            self.assertEqual(status, 409, result)
            self.assertIn('reconcile', result['error'].lower())
            self.assertEqual(self.snapshot(), before)
        self.assertEqual(before[0][0]['stock_value_cents'], 100)

    def test_first_time_legacy_missing_invalid_and_mixed_tokens_rejected(self):
        p = self.create('One')
        q = self.create('Two')
        sale = self.sale_payload(p)
        restock = self.restock_payload(p)
        before = self.snapshot()
        for invalid in (None, '', 3, '0'*32):
            item = dict(sale['items'][0])
            adjustment = dict(restock)
            if invalid is None:
                item.pop('product_token')
                adjustment.pop('product_token')
            else:
                item['product_token'] = invalid
                adjustment['product_token'] = invalid
            status, result = self.request('POST','/api/sales',dict(sale, items=[item]),sync=True)
            self.assertEqual(status, 409, result)
            self.assertIn('reconcile', result['error'].lower())
            self.assertEqual(self.request('POST',f"/api/products/{p['id']}/adjust",adjustment,sync=True)[0], 409)
            self.assertEqual(self.snapshot(), before)
        mixed = dict(sale, items=[sale['items'][0], {'product_id':q['id'], 'quantity':1}])
        self.assertEqual(self.request('POST','/api/sales',mixed,sync=True)[0],409)
        self.assertEqual(self.snapshot(),before)
        # Failed requests did not reserve either key.
        self.assertEqual(self.request('POST','/api/sales',sale,sync=True)[0],201)
        self.assertEqual(self.request('POST',f"/api/products/{p['id']}/adjust",restock,sync=True)[0],200)

    def test_historical_hashes_replay_before_token_validation(self):
        p = self.create('Legacy')
        # Create genuine committed effects with the old unkeyed format and record
        # precisely the replay hashes produced by the previous implementation.
        status, result = self.request('POST','/api/sales',{'items':[{'product_id':p['id'], 'quantity':1}], 'note':'old'})
        self.assertEqual(status, 201)
        sale_id, adjustment_id = str(uuid4()), str(uuid4())
        self.assertEqual(self.request('POST',f"/api/products/{p['id']}/adjust", {'delta':2,'reason':'old','purchase_cost_cents':30})[0],200)
        with app.connect() as db:
            db.execute('INSERT INTO sale_replays VALUES (?,?,?,?,?)', (1,1,sale_id,digest([[[p['id'],1]],'old']),result['id']))
            db.execute('INSERT INTO adjustment_replays VALUES (?,?,?,?,?,?)', (1,1,adjustment_id,digest([p['id'],2,'old',30]),p['id'],6))
        before = self.snapshot()
        legacy_sale = {'client_sale_id':sale_id, 'items':[{'product_id':p['id'],'quantity':1}], 'note':'old'}
        legacy_adjust = {'client_adjustment_id':adjustment_id, 'delta':2,'reason':'old','purchase_cost_cents':30}
        status, replay = self.request('POST','/api/sales',legacy_sale,sync=True)
        self.assertEqual((status,replay['id'],replay['replayed']),(200,result['id'],True))
        status, replay = self.request('POST',f"/api/products/{p['id']}/adjust",legacy_adjust,sync=True)
        self.assertEqual((status,replay['quantity'],replay['replayed']),(200,6,True))
        self.assertEqual(self.request('POST','/api/sales',dict(legacy_sale,items=[dict(legacy_sale['items'][0],product_token=p['product_token'])]),sync=True)[0],409)
        self.assertEqual(self.request('POST',f"/api/products/{p['id']}/adjust",dict(legacy_adjust,product_token=p['product_token']),sync=True)[0],409)
        self.assertEqual(self.snapshot(),before)

    def test_token_tampering_conflicts_after_commit_and_tenant_isolation(self):
        p, other = self.create('Mine'), self.create('Other',tenant=2)
        sale, adjustment = self.sale_payload(p), self.restock_payload(p)
        self.assertEqual(self.request('POST','/api/sales',sale,sync=True)[0],201)
        path = f"/api/products/{p['id']}/adjust"
        self.assertEqual(self.request('POST',path,adjustment,sync=True)[0],200)
        before = self.snapshot()
        changed_sale = dict(sale,items=[dict(sale['items'][0], product_token=other['product_token'])])
        self.assertEqual(self.request('POST','/api/sales',changed_sale,sync=True)[0],409)
        self.assertEqual(self.request('POST',path,dict(adjustment,product_token=other['product_token']),sync=True)[0],409)
        self.assertEqual(self.snapshot(),before)
        cross = self.sale_payload(other)
        cross['items'][0]['product_id'] = p['id']
        self.assertEqual(self.request('POST','/api/sales',cross,tenant=2,sync=True)[0],409)
        self.assertEqual(self.request('POST',path,self.restock_payload(other),tenant=2,sync=True)[0],409)
        self.assertEqual(self.request('GET',f"/api/products/{p['id']}",tenant=2)[0],404)

    def test_migration_atomic_concurrent_restart_persistence_and_get(self):
        p, q = self.create('One'), self.create('Two',tenant=2)
        self.assertEqual(self.request('POST','/api/sales',{'items':[{'product_id':p['id'],'quantity':1}]})[0],201)
        historic_sales = self.request('GET','/api/sales')[1]
        with app.connect() as db:
            db.execute('DROP TRIGGER product_identity_create')
            db.execute('DROP TRIGGER product_identity_immutable')
            db.execute('DROP TABLE product_identities')
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda _: app.init_db(), range(4)))
        one = self.request('GET', f"/api/products/{p['id']}")[1]
        two = self.request('GET', f"/api/products/{q['id']}",tenant=2)[1]
        self.assertEqual((one['id'],two['id']),(p['id'],q['id']))
        self.assertRegex(one['product_token'], r'^[0-9a-f]{32}$')
        self.assertRegex(two['product_token'], r'^[0-9a-f]{32}$')
        self.assertNotEqual(one['product_token'],two['product_token'])
        app.init_db()
        self.assertEqual(self.request('GET', f"/api/products/{p['id']}")[1],one)
        self.assertEqual(self.request('GET','/api/sales')[1],historic_sales)
        with app.connect() as db:
            with self.assertRaises(Exception):
                db.execute('UPDATE product_identities SET product_token=? WHERE company_id=1 AND product_id=?',('f'*32,p['id']))
        manual = {'items':[{'product_id':p['id'],'quantity':1}]}
        self.assertEqual(self.request('POST','/api/sales',manual)[0],201)
        self.assertEqual(self.request('POST',f"/api/products/{p['id']}/adjust",{'delta':1,'reason':'manual'})[0],200)


if __name__ == '__main__':
    unittest.main()
