import http.client
import importlib.util
import json
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer
from pathlib import Path
from uuid import uuid4

APP_PATH = Path(__file__).resolve().parents[1] / 'app.py'
PASSWORD = 'password12345'


class OfflineRestockTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.server = None
        self.addCleanup(self.stop_server)
        self.start_server()
        self.owner = self.register('owner@example.com')
        self.product = self.add_product(self.owner, 'Widget', 5)
        self.payload = {'client_adjustment_id': str(uuid4()), 'delta': 3, 'reason': 'Delivery', 'product_token': self.product['product_token']}

    def start_server(self):
        spec = importlib.util.spec_from_file_location('restock_test_app', APP_PATH)
        self.app = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.app)
        self.app.DB = str(Path(self.temp.name) / 'test.db')
        self.app.init_db()
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.app.Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': .01}, daemon=True)
        self.thread.start()

    def stop_server(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.thread.join()
            self.server = None

    def request(self, method, path, data=None, session=None, headers=None, discard=False):
        request_headers = dict(headers or {})
        if session:
            request_headers.update({'Cookie': session['cookie'], 'X-CSRF-Token': session['csrf_token']})
        body = None
        if data is not None:
            request_headers['Content-Type'] = 'application/json'
            body = json.dumps(data)
        conn = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=10)
        try:
            conn.request(method, path, body, request_headers)
            response = conn.getresponse()
            if discard:
                return None  # Simulate a committed response lost before the caller reads it.
            raw = response.read()
            return response.status, json.loads(raw), dict(response.getheaders())
        finally:
            conn.close()

    def register(self, email):
        status, session, headers = self.request('POST', '/api/register', {
            'email': email, 'name': 'Owner', 'company': email, 'password': PASSWORD})
        self.assertEqual(status, 201)
        return dict(session, cookie=headers['Set-Cookie'].split(';')[0])

    def login(self, email):
        status, session, headers = self.request('POST', '/api/login', {'email': email, 'password': PASSWORD})
        self.assertEqual(status, 200)
        return dict(session, cookie=headers['Set-Cookie'].split(';')[0])

    def add_user(self, role):
        email = role + '@example.com'
        status, _, _ = self.request('POST', '/api/users', {
            'email': email, 'name': role, 'password': PASSWORD, 'role': role}, self.owner)
        self.assertEqual(status, 201)
        return self.login(email)

    def add_product(self, session, sku, quantity):
        status, product, _ = self.request('POST', '/api/products', {
            'name': sku, 'sku': sku, 'price_cents': 125, 'quantity': quantity, 'reorder_level': 1}, session)
        self.assertEqual(status, 201)
        return product

    @staticmethod
    def sync_headers(session):
        user = session['user']
        return {'X-Sync-Company': str(user['company_id']), 'X-Sync-User': str(user['id'])}

    def submit(self, payload=None, session=None, pid=None, headers=None, discard=False):
        session = session or self.owner
        if payload is None: payload = self.payload
        if pid is None: pid = self.product['id']
        if headers is None: headers = self.sync_headers(session)
        result = self.request('POST', f'/api/products/{pid}/adjust', payload, session, headers, discard)
        return result[:2] if result else None

    def quantities(self, session=None):
        return {p['id']: p['quantity'] for p in self.request('GET', '/api/products', session=session or self.owner)[1]}

    def movements(self, session=None):
        return self.request('GET', '/api/movements', session=session or self.owner)[1]

    def test_duplicate_normalized_replay_and_edit(self):
        first = {'id': self.product['id'], 'quantity': 8, 'replayed': False}
        self.assertEqual(self.submit(), (200, first))
        update = {'name': 'Renamed', 'sku': 'NewSku', 'price_cents': 500, 'reorder_level': 4}
        self.assertEqual(self.request('PUT', f"/api/products/{self.product['id']}", update, self.owner)[0], 200)
        self.assertEqual(self.submit({'delta': -2, 'reason': 'online'}, headers={}), (200, {'id': self.product['id'], 'quantity': 6}))
        changed_format = dict(self.payload, client_adjustment_id=self.payload['client_adjustment_id'].upper(), reason='  Delivery  ')
        self.assertEqual(self.submit(changed_format), (200, dict(first, replayed=True)))
        self.assertEqual(self.quantities()[self.product['id']], 6)
        self.assertEqual([m['delta'] for m in self.movements()], [-2, 3, 5])

    def test_conflicts_and_failed_requests_do_not_claim_key(self):
        other = self.add_product(self.owner, 'Other', 0)
        self.assertEqual(self.submit(pid=999999)[0], 409)
        self.assertEqual(self.submit()[0], 200)
        for payload, pid in [(dict(self.payload, delta=4), self.product['id']),
                             (dict(self.payload, reason='Other'), self.product['id']),
                             (self.payload, other['id']), (self.payload, 999999)]:
            self.assertEqual(self.submit(payload, pid=pid)[0], 409)
        self.assertEqual(self.quantities(), {self.product['id']: 8, other['id']: 0})
        self.assertEqual(self.submit()[1]['replayed'], True)

    def test_lost_response_upgrade_restart_persistence(self):
        self.stop_server()
        with self.app.connect() as db:
            db.execute('DROP TABLE adjustment_replays')
        self.start_server()
        self.submit(discard=True)
        before = self.movements()
        self.stop_server()
        self.start_server()
        self.assertEqual(self.submit(), (200, {'id': self.product['id'], 'quantity': 8, 'replayed': True}))
        self.assertEqual(self.quantities()[self.product['id']], 8)
        self.assertEqual(self.movements(), before)

    def test_deleted_product_does_not_destroy_replay(self):
        self.assertEqual(self.submit()[0], 200)
        self.assertEqual(self.request('DELETE', f"/api/products/{self.product['id']}", session=self.owner)[0], 200)
        self.assertEqual(self.submit(), (200, {'id': self.product['id'], 'quantity': 8, 'replayed': True}))
        self.assertEqual(self.submit(dict(self.payload, delta=4))[0], 409)

    def test_tenant_user_scope_and_roles(self):
        manager = self.add_user('manager')
        staff = self.add_user('staff')
        viewer = self.add_user('viewer')
        other = self.register('other@example.com')
        other_product = self.add_product(other, 'Other', 10)
        self.assertEqual(self.submit()[0], 200)
        self.assertEqual(self.submit(session=manager, headers=self.sync_headers(self.owner))[0], 403)
        self.assertEqual(self.submit(session=manager), (200, {'id': self.product['id'], 'quantity': 11, 'replayed': False}))
        for session in (staff, viewer):
            self.assertEqual(self.submit(session=session)[0], 403)
        self.assertEqual(self.submit(session=other, headers=self.sync_headers(self.owner), pid=other_product['id'])[0], 403)
        self.assertEqual(self.submit(session=other, pid=self.product['id'])[0], 409)
        self.assertEqual(self.submit(dict(self.payload, product_token=other_product['product_token']), session=other, pid=other_product['id']),
                         (200, {'id': other_product['id'], 'quantity': 13, 'replayed': False}))
        self.assertEqual(self.submit(session=manager)[1]['quantity'], 11)
        self.assertEqual(self.quantities()[self.product['id']], 11)

    def test_validation_identity_and_online_compatibility(self):
        headers = self.sync_headers(self.owner)
        for invalid in ({}, {'X-Sync-User': headers['X-Sync-User']},
                        {'X-Sync-Company': headers['X-Sync-Company']},
                        dict(headers, **{'X-Sync-Company': '999'}), dict(headers, **{'X-Sync-User': '999'})):
            self.assertEqual(self.submit(headers=invalid)[0], 403)
        for key in (None, '', 'not-a-uuid', 1, str(uuid4()).replace('-', '')):
            self.assertEqual(self.submit(dict(self.payload, client_adjustment_id=key))[0], 400)
        for delta in (0, -1, True, 1.0, '1', 1_000_000_001):
            self.assertEqual(self.submit(dict(self.payload, delta=delta))[0], 400)
        for reason in ('', '  ', None, 'x\nz', 'a' * 501):
            self.assertEqual(self.submit(dict(self.payload, reason=reason))[0], 400)
        self.assertEqual(self.submit({'delta': -6, 'reason': 'online'}, headers={})[0], 409)
        self.assertEqual(self.submit({'delta': -5, 'reason': 'online'}, headers={}),
                         (200, {'id': self.product['id'], 'quantity': 0}))
        self.assertEqual(self.submit({'delta': 2, 'reason': 'online'}, headers={}),
                         (200, {'id': self.product['id'], 'quantity': 2}))
        self.assertEqual(self.submit(), (200, {'id': self.product['id'], 'quantity': 5, 'replayed': False}))
        self.assertEqual(self.submit(headers={})[0], 403)

    def test_overflow_does_not_claim_key(self):
        large = self.add_product(self.owner, 'Large', 1_000_000_000)
        self.assertEqual(self.submit(dict(self.payload, product_token=large['product_token']), pid=large['id'])[0], 409)
        self.assertEqual(self.submit()[0], 200)

    def test_concurrent_different_payloads_conflict(self):
        barrier = threading.Barrier(2, timeout=10)
        def send(delta):
            barrier.wait()
            return self.submit(dict(self.payload, delta=delta))
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(send, (3, 4)))
        self.assertEqual(sorted(status for status, _ in results), [200, 409])
        winner = next(body for status, body in results if status == 200)
        self.assertIn(winner['quantity'], (8, 9))
        self.assertFalse(winner['replayed'])
        self.assertEqual(self.quantities()[self.product['id']], winner['quantity'])
        self.assertEqual(len(self.movements()), 2)

    def test_concurrent_identical_requests_commit_once(self):
        barrier = threading.Barrier(8, timeout=10)
        def send():
            barrier.wait()
            return self.submit()
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda _: send(), range(8)))
        self.assertTrue(all(status == 200 for status, _ in results))
        self.assertEqual(sum(not body['replayed'] for _, body in results), 1)
        self.assertTrue(all(body['quantity'] == 8 and body['id'] == self.product['id'] for _, body in results))
        self.assertEqual(self.quantities()[self.product['id']], 8)
        self.assertEqual([m['delta'] for m in self.movements()], [3, 5])


if __name__ == '__main__':
    unittest.main()
