import os
import tempfile
import threading
import unittest
from datetime import date
from http.server import ThreadingHTTPServer

from test_backend import Client, app


class ExpenseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(); app.DB = os.path.join(cls.temp.name, 'expenses.db'); app.init_db()
        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls): cls.server.shutdown(); cls.server.server_close(); cls.temp.cleanup()

    def owner(self, email):
        c = Client(self.server.server_port)
        status, body, _ = c.request('POST', '/api/register', {'company': 'Acme', 'name': 'Owner', 'email': email, 'password': 'password12345'})
        self.assertEqual(status, 201, body)
        return c

    def add(self, c, **extra):
        data = {'category': 'Transport', 'note': 'Fuel', 'amount_cents': 250000, **extra}
        return c.request('POST', '/api/expenses', data)

    def test_off_by_default_and_owner_can_enable(self):
        c = self.owner('off@example.com')
        _, session, _ = c.request('GET', '/api/session')
        self.assertFalse(session['user']['expenses_enabled'])
        self.assertEqual(c.request('GET', '/api/expenses?period=month')[0], 403)
        self.assertEqual(self.add(c)[0], 403)
        self.assertEqual(c.request('PUT', '/api/settings/expenses', {'enabled': 'yes'})[0], 400)
        self.assertEqual(c.request('PUT', '/api/settings/expenses', {'enabled': True})[0], 200)
        self.assertTrue(c.request('GET', '/api/session')[1]['user']['expenses_enabled'])

    def test_add_list_totals_and_delete(self):
        c = self.owner('add@example.com'); c.request('PUT', '/api/settings/expenses', {'enabled': True})
        for amount, cat in ((250000, 'Transport'), (100000, 'Transport'), (500000, 'Rent')):
            self.assertEqual(self.add(c, amount_cents=amount, category=cat)[0], 201)
        status, report, _ = c.request('GET', '/api/expenses?period=year')
        self.assertEqual(status, 200); self.assertEqual(report['kind'], 'expenses')
        self.assertEqual((report['total_cents'], report['count'], report['average_cents']), (850000, 3, 283333))
        self.assertEqual([r['category'] for r in report['by_category']], ['Rent', 'Transport'])
        self.assertEqual(report['by_category'][1]['total_cents'], 350000)
        self.assertEqual(len(report['items']), 3)
        self.assertEqual(c.request('GET', '/api/expenses?period=day')[1]['count'], 3)
        gone = report['items'][0]['id']
        self.assertEqual(c.request('DELETE', f'/api/expenses/{gone}')[0], 200)
        self.assertEqual(c.request('DELETE', f'/api/expenses/{gone}')[0], 404)
        self.assertEqual(c.request('GET', '/api/expenses?period=year')[1]['count'], 2)

    def test_validation(self):
        c = self.owner('bad@example.com'); c.request('PUT', '/api/settings/expenses', {'enabled': True})
        for bad in ({'amount_cents': 0}, {'amount_cents': -5}, {'amount_cents': 1.5}, {'category': '  '}, {'category': 'x' * 41},
                    {'note': 'n' * 201}, {'spent_on': '2999-01-01'}, {'spent_on': 'not a date'}, {'spent_on': '1999-12-31'}):
            self.assertEqual(self.add(c, **bad)[0], 400, bad)
        self.assertEqual(c.request('GET', '/api/expenses?period=forever')[0], 400)
        self.assertEqual(self.add(c, spent_on=date.today().isoformat())[0], 201)

    def test_workspaces_are_separate_and_csrf_is_required(self):
        a = self.owner('a@example.com'); b = self.owner('b@example.com')
        for c in (a, b): c.request('PUT', '/api/settings/expenses', {'enabled': True})
        eid = self.add(a)[1]['id']
        self.assertEqual(b.request('DELETE', f'/api/expenses/{eid}')[0], 404)
        self.assertEqual(b.request('GET', '/api/expenses?period=year')[1]['count'], 0)
        self.assertEqual(a.request('POST', '/api/expenses', {'category': 'Rent', 'amount_cents': 100}, csrf=False)[0], 403)
        self.assertEqual(a.request('PUT', '/api/settings/expenses', {'enabled': False}, csrf=False)[0], 403)
        self.assertEqual(Client(self.server.server_port).request('GET', '/api/expenses?period=year')[0], 401)

    def test_turning_off_keeps_saved_expenses(self):
        c = self.owner('keep@example.com'); c.request('PUT', '/api/settings/expenses', {'enabled': True}); self.add(c)
        c.request('PUT', '/api/settings/expenses', {'enabled': False})
        self.assertEqual(c.request('GET', '/api/expenses?period=year')[0], 403)
        c.request('PUT', '/api/settings/expenses', {'enabled': True})
        self.assertEqual(c.request('GET', '/api/expenses?period=year')[1]['count'], 1)


if __name__ == '__main__':
    unittest.main()
