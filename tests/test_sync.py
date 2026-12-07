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


class SyncTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.server = None
        self.addCleanup(self.stop_server)
        self.start_server()
        self.owner = self.register('owner@example.com')
        self.product = self.add_product(self.owner, 'Widget', 5)
        self.payload = {
            'client_sale_id': str(uuid4()),
            'items': [{'product_id': self.product['id'], 'quantity': 5, 'product_token': self.product['product_token']}],
            'note': 'From offline',
        }

    def start_server(self):
        # Load a fresh app instance so no module state is shared across restarts.
        spec = importlib.util.spec_from_file_location('sync_test_app', APP_PATH)
        self.app = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.app)
        self.app.DB = str(self.root / 'test.db')
        self.app.ROOT = self.root
        self.app.init_db()
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.app.Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': 0.01}, daemon=True)
        self.thread.start()

    def stop_server(self):
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
            self.thread.join()
            self.server = None

    def request(self, method, path, data=None, session=None, headers=None):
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
            raw = response.read()
            mime = response.getheader('Content-Type')
            return response.status, json.loads(raw) if mime.startswith('application/json') else raw, dict(response.getheaders())
        finally:
            conn.close()

    def register(self, email):
        status, session, headers = self.request('POST', '/api/register', {
            'email': email, 'name': 'Owner', 'company': email, 'password': PASSWORD,
        })
        self.assertEqual(status, 201)
        return dict(session, cookie=headers['Set-Cookie'].split(';')[0])

    def login(self, email):
        status, session, headers = self.request('POST', '/api/login', {'email': email, 'password': PASSWORD})
        self.assertEqual(status, 200)
        return dict(session, cookie=headers['Set-Cookie'].split(';')[0])

    def add_product(self, session, sku, quantity):
        status, product, _ = self.request('POST', '/api/products', {
            'name': sku, 'sku': sku, 'price_cents': 125, 'quantity': quantity, 'reorder_level': 1,
        }, session)
        self.assertEqual(status, 201)
        return product

    @staticmethod
    def sync_headers(session):
        user = session['user']
        return {'X-Sync-Company': str(user['company_id']), 'X-Sync-User': str(user['id'])}

    def submit(self, payload=None, session=None, headers=None):
        if payload is None:
            payload = self.payload
        if session is None:
            session = self.owner
        if headers is None:
            headers = self.sync_headers(session)
        return self.request('POST', '/api/sales', payload, session, headers)[:2]

    def test_concurrent_duplicate_submits_post_once(self):
        second_session = self.login('owner@example.com')
        barrier = threading.Barrier(2, timeout=5)

        def sell(session):
            barrier.wait()
            return self.submit(session=session)

        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(sell, session) for session in (self.owner, second_session)]
            (replay_status, replay), (first_status, first) = sorted(
                (f.result() for f in futures), key=lambda result: result[0])
        self.assertEqual((first_status, replay_status), (201, 200))
        self.assertEqual(first, {'id': first['id'], 'total_cents': 625, 'replayed': False})
        self.assertEqual(replay, dict(first, replayed=True))
        products = self.request('GET', '/api/products', session=self.owner)[1]
        self.assertEqual(products[0]['quantity'], 0)
        sales = self.request('GET', '/api/sales', session=self.owner)[1]
        self.assertEqual([sale['id'] for sale in sales], [first['id']])
        movements = self.request('GET', '/api/movements', session=self.owner)[1]
        self.assertEqual([m['delta'] for m in movements], [-5, 5])

    def test_missing_or_wrong_identity_is_forbidden_before_sale_or_replay(self):
        headers = self.sync_headers(self.owner)
        invalid_headers = [{}, {'X-Sync-Company': headers['X-Sync-Company']},
                           {'X-Sync-User': headers['X-Sync-User']},
                           dict(headers, **{'X-Sync-Company': '999'}),
                           dict(headers, **{'X-Sync-User': '999'})]
        for supplied in invalid_headers:
            with self.subTest(headers=supplied):
                self.assertEqual(self.submit(headers=supplied)[0], 403)
        self.assertEqual(self.request('GET', '/api/sales', session=self.owner)[1], [])
        self.assertEqual(self.submit()[0], 201)
        other = self.register('other@example.com')
        self.assertEqual(self.submit(session=other, headers=headers)[0], 403)
        other_product = self.add_product(other, 'Widget', 5)
        other_payload = dict(self.payload, items=[{'product_id': other_product['id'], 'quantity': 5, 'product_token': other_product['product_token']}])
        self.assertEqual(self.submit(other_payload, session=other)[0], 201)

    def test_same_company_user_scope_and_role_checks(self):
        for role in ('staff', 'viewer'):
            email = role + '@example.com'
            self.assertEqual(self.request('POST', '/api/users', {
                'email': email, 'name': role, 'password': PASSWORD, 'role': role,
            }, self.owner)[0], 201)
            if role == 'staff':
                staff = self.login(email)
            else:
                viewer = self.login(email)
        payload = dict(self.payload, items=[{'product_id': self.product['id'], 'quantity': 1, 'product_token': self.product['product_token']}])
        first_status, first = self.submit(payload)
        self.assertEqual(first_status, 201)
        self.assertEqual(self.submit(payload, session=staff, headers=self.sync_headers(self.owner))[0], 403)
        staff_status, staff_sale = self.submit(payload, session=staff)
        self.assertEqual(staff_status, 201)
        self.assertNotEqual(staff_sale['id'], first['id'])
        self.assertEqual(self.submit(payload, session=viewer)[0], 403)

    def test_normalized_hash_conflicts_and_original_price(self):
        other = self.add_product(self.owner, 'Another', 5)
        items = self.payload['items'] + [{'product_id': other['id'], 'quantity': 1, 'product_token': other['product_token']}]
        payload = dict(self.payload, items=items)
        status, first = self.submit(payload)
        self.assertEqual(status, 201)
        self.assertEqual(first['total_cents'], 750)
        status = self.request('PUT', f"/api/products/{other['id']}", {
            'name': other['name'], 'sku': other['sku'], 'price_cents': 900, 'reorder_level': 1,
        }, self.owner)[0]
        self.assertEqual(status, 200)
        reordered = dict(payload, client_sale_id=payload['client_sale_id'].upper(), note='  From offline  ',
                         items=[dict(items[1], price_cents=0), items[0]])
        self.assertEqual(self.submit(reordered), (200, dict(first, replayed=True)))
        self.assertEqual(self.submit(dict(payload, note='Changed'))[0], 409)
        self.assertEqual(self.submit(dict(payload, items=[items[0], dict(items[1], quantity=2)]))[0], 409)
        self.assertEqual(self.submit(payload), (200, dict(first, replayed=True)))

    def test_invalid_keys_and_failed_sale_do_not_claim_key(self):
        for invalid in (None, '', 'not-a-uuid', 1):
            with self.subTest(key=invalid):
                self.assertEqual(self.submit(dict(self.payload, client_sale_id=invalid))[0], 400)
        invalid_quantity = dict(self.payload, items=[{'product_id': self.product['id'], 'quantity': 6, 'product_token': self.product['product_token']}])
        self.assertEqual(self.submit(invalid_quantity)[0], 409)
        self.assertEqual(self.submit()[0], 201)

    def test_upgrade_existing_db_and_replay_after_restart(self):
        legacy = {'items': [{'product_id': self.product['id'], 'quantity': 1}]}
        status, legacy_sale = self.submit(legacy, headers={})
        self.assertEqual(status, 201)
        self.assertEqual(legacy_sale, {'id': legacy_sale['id'], 'total_cents': 125})
        self.stop_server()
        # Simulate the schema of a populated installation from before replay support.
        with self.app.connect() as db:
            db.execute('DROP TABLE sale_replays')
        self.start_server()
        keyed = dict(legacy, client_sale_id=self.payload['client_sale_id'], items=[dict(legacy['items'][0], product_token=self.product['product_token'])])
        status, first = self.submit(keyed)
        self.assertEqual(status, 201)
        sales_before = self.request('GET', '/api/sales', session=self.owner)[1]
        self.assertEqual(len(sales_before), 2)
        self.assertTrue(sales_before[0]['created_at'])
        self.stop_server()
        self.start_server()
        self.assertEqual(self.request('GET', '/api/products', session=self.owner)[1][0]['product_token'], self.product['product_token'])
        self.assertEqual(self.submit(keyed), (200, dict(first, replayed=True)))
        self.assertEqual(self.request('GET', '/api/sales', session=self.owner)[1], sales_before)
        self.assertEqual(self.request('GET', '/api/products', session=self.owner)[1][0]['quantity'], 3)

    def test_offline_assets_only_served_if_present_with_correct_mime(self):
        static = self.root / 'static'
        static.mkdir()
        for filename, expected_type in {'sw.js': 'text/javascript', 'offline.js': 'text/javascript',
                                        'manifest.webmanifest': 'application/manifest+json',
                                        'icon.svg': 'image/svg+xml'}.items():
            with self.subTest(asset=filename):
                self.assertEqual(self.request('GET', '/' + filename)[0], 404)
                content = filename.encode('ascii')
                (static / filename).write_bytes(content)
                status, raw, headers = self.request('GET', '/' + filename)
                self.assertEqual((status, raw), (200, content))
                self.assertEqual(headers['Content-Type'].split(';')[0], expected_type)


if __name__ == '__main__':
    unittest.main()
