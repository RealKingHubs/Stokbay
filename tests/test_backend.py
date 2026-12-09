import http.client
import importlib.util
import json
import os
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('inventory_app', ROOT/'app.py')
app = importlib.util.module_from_spec(spec)
spec.loader.exec_module(app)

class Client:
    def __init__(self, port): self.port=port; self.cookie=''; self.csrf=''
    def request(self, method, path, data=None, csrf=True):
        headers={}
        if self.cookie: headers['Cookie']=self.cookie
        if self.csrf and csrf: headers['X-CSRF-Token']=self.csrf
        body=None
        if data is not None:
            body=json.dumps(data); headers['Content-Type']='application/json'
        conn=http.client.HTTPConnection('127.0.0.1',self.port)
        conn.request(method,path,body,headers); response=conn.getresponse(); raw=response.read(); h=dict(response.getheaders()); status=response.status
        conn.close()
        if 'Set-Cookie' in h: self.cookie=h['Set-Cookie'].split(';')[0]
        result=json.loads(raw) if 'application/json' in h.get('Content-Type','') else raw.decode('utf8')
        if isinstance(result,dict) and result.get('authenticated'): self.csrf=result['csrf_token']
        return status,result,h

class BackendTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp=tempfile.TemporaryDirectory(); app.DB=os.path.join(cls.temp.name,'test.db'); app.init_db()
        cls.server=ThreadingHTTPServer(('127.0.0.1',0),app.Handler)
        cls.thread=threading.Thread(target=cls.server.serve_forever,daemon=True); cls.thread.start()
    @classmethod
    def tearDownClass(cls): cls.server.shutdown(); cls.server.server_close(); cls.temp.cleanup()
    def setUp(self):
        # Use a fresh DB while preserving server.
        with app.connect() as db:
            db.executescript('DELETE FROM sale_items; DELETE FROM movements; DELETE FROM sales; DELETE FROM products; DELETE FROM sessions; DELETE FROM users; DELETE FROM companies; DELETE FROM login_attempts;')
        self.a=Client(self.server.server_port); self.b=Client(self.server.server_port)
    def register(self,c,email,company='Acme'):
        return c.request('POST','/api/register',{'company':company,'name':'Owner','email':email,'password':'password12345'})
    def product(self,c,name='Widget',qty=5):
        return c.request('POST','/api/products',{'name':name,'sku':name,'category':'Test','price_cents':125,'quantity':qty,'reorder_level':1})
    def test_auth_csrf_session_and_secure_hash(self):
        status,_,headers=self.register(self.a,'a@example.com'); self.assertEqual(status,201)
        self.assertIn('HttpOnly',headers['Set-Cookie']); self.assertIn('SameSite=Lax',headers['Set-Cookie'])
        with app.connect() as db:
            s=db.execute('SELECT token_hash FROM sessions').fetchone()[0]; u=db.execute('SELECT password_hash,salt FROM users').fetchone()
        self.assertNotIn(s,self.a.cookie); self.assertNotEqual(u['password_hash'],'password12345'); self.assertEqual(len(u['salt']),32)
        self.assertEqual(self.product(Client(self.server.server_port))[0],401)
        self.assertEqual(self.a.request('POST','/api/products',{},csrf=False)[0],403)
        self.assertEqual(self.a.request('GET','/api/session')[1]['authenticated'],True)
        self.assertEqual(self.a.request('POST','/api/logout',{})[0],200)
        self.assertFalse(self.a.request('GET','/api/session')[1]['authenticated'])
        self.assertEqual(self.a.request('POST','/api/login',{'email':'a@example.com','password':'bad'})[1],{'error':'Invalid email or password'})
        self.assertEqual(self.a.request('POST','/api/login',{'email':'missing@example.com','password':'bad'})[1],{'error':'Invalid email or password'})
    def test_tenant_isolation_every_resource(self):
        self.register(self.a,'a@example.com'); self.register(self.b,'b@example.com','Other')
        _,p,_=self.product(self.a); pid=p['id']
        self.assertEqual(self.b.request('GET','/api/products')[1],[])
        self.assertEqual(self.b.request('POST',f'/api/products/{pid}/adjust',{'delta':1,'reason':'x'})[0],404)
        self.assertEqual(self.b.request('DELETE',f'/api/products/{pid}')[0],404)
        self.assertEqual(self.b.request('POST','/api/sales',{'items':[{'product_id':pid,'quantity':1}]})[0],404)
        self.assertEqual(self.b.request('GET','/api/movements')[1],[])
        self.assertNotIn('Widget',self.b.request('GET','/api/export.csv')[1])
        _,u,_=self.a.request('POST','/api/users',{'name':'staff','email':'s@example.com','password':'password12345','role':'staff'})
        self.assertEqual(self.b.request('POST',f"/api/users/{u['id']}/disable",{})[0],404)
    def test_roles_disable_and_owner_protection(self):
        self.register(self.a,'a@example.com')
        _,u,_=self.a.request('POST','/api/users',{'name':'Staff','email':'s@example.com','password':'password12345','role':'staff'})
        self.assertEqual(self.a.request('POST','/api/users',{'name':'Other','email':'z@example.com','password':'password12345','role':'owner'})[0],400)
        owner=self.a.request('GET','/api/session')[1]['user']['id']
        self.assertEqual(self.a.request('POST',f'/api/users/{owner}/disable',{})[0],403)
        self.b.request('POST','/api/login',{'email':'s@example.com','password':'password12345'})
        self.assertEqual(self.b.request('GET','/api/users')[0],403)
        self.assertEqual(self.product(self.b)[0],403)
        self.assertEqual(self.b.request('POST','/api/sheets/export',{})[0],403)
        self.assertEqual(self.a.request('POST',f"/api/users/{u['id']}/disable",{})[0],200)
        self.assertFalse(self.b.request('GET','/api/session')[1]['authenticated'])
    def test_stock_atomic_sales_and_persistence(self):
        self.register(self.a,'a@example.com'); _,p,_=self.product(self.a,'One',5); _,q,_=self.product(self.a,'Two',1)
        pid=p['id']; qid=q['id']
        self.assertEqual(self.a.request('POST',f'/api/products/{pid}/adjust',{'delta':-6,'reason':'mistake'})[0],409)
        status,_,_=self.a.request('POST','/api/sales',{'items':[{'product_id':pid,'quantity':2},{'product_id':qid,'quantity':2}]})
        self.assertEqual(status,409)
        self.assertEqual({x['id']:x['quantity'] for x in self.a.request('GET','/api/products')[1]}[pid],5)
        status,sale,_=self.a.request('POST','/api/sales',{'items':[{'product_id':pid,'quantity':2,'price_cents':0}]})
        self.assertEqual(status,201); self.assertEqual(sale['total_cents'],250)
        self.assertEqual(self.a.request('DELETE',f'/api/products/{pid}')[0],409)
        with app.connect() as db: self.assertEqual(db.execute('SELECT quantity FROM products WHERE id=?',(pid,)).fetchone()[0],3)
        self.assertEqual(self.a.request('GET','/api/sales')[1][0]['items'][0]['unit_price_cents'],125)
        app.init_db()
        self.assertEqual(len(self.a.request('GET','/api/sales')[1]),1)
    def test_discounted_sale_records_net_revenue_reference_and_note(self):
        self.register(self.a,'discount@example.com'); _,product,_=self.product(self.a,'Discounted',4)
        pid=product['id']
        status,error,_=self.a.request('POST','/api/sales',{'items':[{'product_id':pid,'quantity':2,'unit_price_cents':100}]})
        self.assertEqual(status,400)
        status,sale,_=self.a.request('POST','/api/sales',{'items':[{'product_id':pid,'quantity':2,'price_type':'retail','unit_price_cents':100}],'note':'Approved customer discount'})
        self.assertEqual(status,201); self.assertEqual(sale['total_cents'],200)
        recorded=self.a.request('GET','/api/sales')[1][0]
        self.assertEqual(recorded['total_cents'],200)
        self.assertEqual(recorded['note'],'Approved customer discount')
        item=recorded['items'][0]
        self.assertEqual(item['unit_price_cents'],100)
        self.assertEqual(item['original_price_cents'],125)
        self.assertEqual(item['reference_price_cents'],125)
        self.assertEqual(item['discount_cents'],50)
    def test_concurrent_sales_cannot_oversell(self):
        self.register(self.a,'a@example.com'); _,product,_=self.product(self.a,'Race',5)
        self.b.request('POST','/api/login',{'email':'a@example.com','password':'password12345'})
        barrier=threading.Barrier(2); statuses=[]
        def sell(client):
            barrier.wait()
            statuses.append(client.request('POST','/api/sales',{'items':[{'product_id':product['id'],'quantity':4}]})[0])
        a=threading.Thread(target=sell,args=(self.a,)); b=threading.Thread(target=sell,args=(self.b,))
        a.start(); b.start(); a.join(); b.join()
        self.assertEqual(sorted(statuses),[201,409])
        self.assertEqual(self.a.request('GET','/api/products')[1][0]['quantity'],1)
        self.assertEqual(len(self.a.request('GET','/api/sales')[1]),1)

    def test_csv_formula_escape_and_login_throttle(self):
        self.register(self.a,'a@example.com'); self.product(self.a,'=CMD',1)
        self.assertIn("'=CMD",self.a.request('GET','/api/export.csv')[1])
        for _ in range(5): self.assertEqual(self.b.request('POST','/api/login',{'email':'wrong@example.com','password':'bad'})[0],401)
        self.assertEqual(self.b.request('POST','/api/login',{'email':'wrong@example.com','password':'bad'})[0],429)

if __name__=='__main__': unittest.main()
