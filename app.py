"""Stocbay: standard-library HTTP/SQLite backend.

Run with python app.py. Configuration is read from HOST, PORT, INVENTORY_DB,
SECURE_COOKIE, REGISTRATION_ENABLED (default 1). All monetary values are cents.
"""
import csv
import calendar
from email.parser import BytesParser
from email.policy import default as email_policy
import hashlib
import hmac
import io
import json
import os
import re
import secrets
import time
from threading import Lock
from datetime import date, datetime, timedelta, timezone
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, parse_qs, quote
from uuid import UUID
from env_config import load_dotenv
from database import (INTEGRITY_ERRORS, apply_postgres_schema,
                      connect as connect_database, using_postgres)
from spreadsheet_import import SpreadsheetError, parse_expenses, parse_products, parse_sales, read_spreadsheet

ROOT = Path(__file__).resolve().parent
DB = os.environ.get('INVENTORY_DB', str(ROOT / 'inventory.db'))
MAX_BODY = 65536
MAX_IMPORT_BODY = 5 * 1024 * 1024 + 65536
SESSION_SECONDS = 12 * 3600
ITERATIONS = 260_000
MAX_SQLITE_INT = 9223372036854775807
ROLES = {'owner', 'manager', 'staff', 'viewer'}
EMAIL_RE = re.compile(r'^[^\s@]{1,128}@[^\s@]{1,128}\.[^\s@]{1,128}$')

SCHEMA = '''
CREATE TABLE IF NOT EXISTS companies(id INTEGER PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS import_batches(company_id INTEGER NOT NULL REFERENCES companies(id) ON DELETE CASCADE, kind TEXT NOT NULL CHECK(kind IN ('products','sales')), file_hash TEXT NOT NULL, item_count INTEGER NOT NULL, created_by TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')), PRIMARY KEY(company_id,kind,file_hash));
CREATE TABLE IF NOT EXISTS expense_import_batches(company_id INTEGER NOT NULL REFERENCES companies(id) ON DELETE CASCADE, file_hash TEXT NOT NULL, item_count INTEGER NOT NULL, created_by INTEGER REFERENCES users(id) ON DELETE SET NULL, created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')), PRIMARY KEY(company_id,file_hash));
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), name TEXT NOT NULL, email TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL, salt TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('owner','manager','staff','viewer')), disabled INTEGER NOT NULL DEFAULT 0, UNIQUE(id,company_id));
CREATE TABLE IF NOT EXISTS company_memberships(account_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, company_id INTEGER NOT NULL REFERENCES companies(id) ON DELETE CASCADE, role TEXT NOT NULL CHECK(role IN ('owner','manager','staff','viewer')), disabled INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(account_id,company_id));
CREATE INDEX IF NOT EXISTS memberships_company_idx ON company_memberships(company_id,account_id);
CREATE TABLE IF NOT EXISTS business_subscriptions(account_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE, plan TEXT NOT NULL DEFAULT 'standard' CHECK(plan IN ('basic','standard','premium')), billing_interval TEXT CHECK(billing_interval IS NULL OR billing_interval IN ('monthly','annually')), status TEXT NOT NULL DEFAULT 'active', paystack_customer_code TEXT, paystack_subscription_code TEXT, trial_started_at TEXT, trial_ends_at TEXT, updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')));
CREATE TABLE IF NOT EXISTS billing_transactions(reference TEXT PRIMARY KEY, account_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, plan TEXT NOT NULL CHECK(plan IN ('basic','standard','premium')), billing_interval TEXT NOT NULL CHECK(billing_interval IN ('monthly','annually')), status TEXT NOT NULL DEFAULT 'initialized', created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')));
CREATE TABLE IF NOT EXISTS sessions(token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, csrf_token TEXT NOT NULL, expires_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS session_workspaces(token_hash TEXT PRIMARY KEY REFERENCES sessions(token_hash) ON DELETE CASCADE, company_id INTEGER NOT NULL REFERENCES companies(id));
CREATE INDEX IF NOT EXISTS sessions_user_idx ON sessions(user_id);
CREATE TABLE IF NOT EXISTS login_attempts(key TEXT PRIMARY KEY, failures INTEGER NOT NULL, window_start INTEGER NOT NULL, blocked_until INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS products(id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), name TEXT NOT NULL, sku TEXT NOT NULL, category TEXT NOT NULL, price_cents INTEGER NOT NULL DEFAULT 0 CHECK(price_cents>=0), price_known INTEGER NOT NULL DEFAULT 1 CHECK(price_known IN (0,1)), cost_price_cents INTEGER CHECK(cost_price_cents IS NULL OR cost_price_cents>=0), wholesale_price_cents INTEGER CHECK(wholesale_price_cents IS NULL OR wholesale_price_cents>=0), archived INTEGER NOT NULL DEFAULT 0 CHECK(archived IN (0,1)), quantity INTEGER NOT NULL CHECK(quantity>=0), reorder_level INTEGER NOT NULL CHECK(reorder_level>=0), UNIQUE(company_id,sku), UNIQUE(id,company_id));
CREATE TABLE IF NOT EXISTS product_identities(
    company_id INTEGER NOT NULL, product_id INTEGER NOT NULL,
    product_token TEXT NOT NULL UNIQUE DEFAULT (lower(hex(randomblob(16)))),
    PRIMARY KEY(company_id,product_id),
    FOREIGN KEY(product_id,company_id) REFERENCES products(id,company_id) ON DELETE CASCADE
);
CREATE TRIGGER IF NOT EXISTS product_identity_create AFTER INSERT ON products BEGIN
    INSERT INTO product_identities(company_id,product_id) VALUES(NEW.company_id,NEW.id);
END;
CREATE TRIGGER IF NOT EXISTS product_identity_immutable BEFORE UPDATE ON product_identities BEGIN
    SELECT RAISE(ABORT, 'Product identity is immutable');
END;
CREATE TABLE IF NOT EXISTS company_settings(company_id INTEGER PRIMARY KEY REFERENCES companies(id) ON DELETE CASCADE, expenses_enabled INTEGER NOT NULL DEFAULT 0 CHECK(expenses_enabled IN (0,1)));
CREATE TABLE IF NOT EXISTS expenses(id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id) ON DELETE CASCADE, spent_on TEXT NOT NULL, category TEXT NOT NULL, note TEXT NOT NULL DEFAULT '', amount_cents INTEGER NOT NULL CHECK(amount_cents>0), created_by INTEGER REFERENCES users(id) ON DELETE SET NULL, created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')));
CREATE INDEX IF NOT EXISTS idx_expenses_company_date ON expenses(company_id,spent_on);
CREATE TABLE IF NOT EXISTS sales(id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')), total_cents INTEGER NOT NULL, created_by TEXT NOT NULL, note TEXT NOT NULL DEFAULT '', UNIQUE(id,company_id));
CREATE TABLE IF NOT EXISTS sale_items(id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL, sale_id INTEGER NOT NULL, product_id INTEGER NOT NULL, name TEXT NOT NULL, sku TEXT NOT NULL, quantity INTEGER NOT NULL CHECK(quantity>0), unit_price_cents INTEGER NOT NULL, original_price_cents INTEGER CHECK(original_price_cents IS NULL OR original_price_cents>=0), reference_price_cents INTEGER CHECK(reference_price_cents IS NULL OR reference_price_cents>=0), price_type TEXT CHECK(price_type IS NULL OR price_type IN ('retail','wholesale')), discount_cents INTEGER CHECK(discount_cents IS NULL OR discount_cents>=0), FOREIGN KEY(sale_id,company_id) REFERENCES sales(id,company_id), FOREIGN KEY(product_id,company_id) REFERENCES products(id,company_id));
CREATE UNIQUE INDEX IF NOT EXISTS sale_items_id_company_idx ON sale_items(id,company_id);
CREATE TABLE IF NOT EXISTS product_costs(
    company_id INTEGER NOT NULL, product_id INTEGER NOT NULL, stock_value_cents INTEGER CHECK(stock_value_cents IS NULL OR stock_value_cents>=0),
    PRIMARY KEY(company_id,product_id),
    FOREIGN KEY(product_id,company_id) REFERENCES products(id,company_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS sale_item_costs(
    company_id INTEGER NOT NULL, sale_item_id INTEGER NOT NULL, cost_total_cents INTEGER CHECK(cost_total_cents IS NULL OR cost_total_cents>=0),
    PRIMARY KEY(company_id,sale_item_id),
    FOREIGN KEY(sale_item_id,company_id) REFERENCES sale_items(id,company_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS cost_events(
    id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL, product_id INTEGER NOT NULL,
    prior_value_cents INTEGER, new_value_cents INTEGER NOT NULL, actor_id INTEGER NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    FOREIGN KEY(product_id,company_id) REFERENCES products(id,company_id) ON DELETE CASCADE,
    FOREIGN KEY(actor_id,company_id) REFERENCES users(id,company_id)
);
CREATE TABLE IF NOT EXISTS movements(id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL, product_id INTEGER NOT NULL, name TEXT NOT NULL, sku TEXT NOT NULL, delta INTEGER NOT NULL, quantity_after INTEGER NOT NULL CHECK(quantity_after>=0), reason TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')), FOREIGN KEY(product_id,company_id) REFERENCES products(id,company_id));
CREATE INDEX IF NOT EXISTS products_company_idx ON products(company_id,id);
CREATE INDEX IF NOT EXISTS sales_company_idx ON sales(company_id,id);
CREATE INDEX IF NOT EXISTS movements_company_idx ON movements(company_id,id);
CREATE TABLE IF NOT EXISTS sale_replays(
    company_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    client_sale_id TEXT NOT NULL,
    request_hash TEXT NOT NULL,
    sale_id INTEGER NOT NULL,
    PRIMARY KEY(company_id,user_id,client_sale_id),
    FOREIGN KEY(user_id,company_id) REFERENCES users(id,company_id) ON DELETE CASCADE,
    FOREIGN KEY(sale_id,company_id) REFERENCES sales(id,company_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS adjustment_replays(
    company_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    client_adjustment_id TEXT NOT NULL,
    request_hash TEXT NOT NULL,
    product_id INTEGER NOT NULL,
    quantity_after INTEGER NOT NULL,
    PRIMARY KEY(company_id,user_id,client_adjustment_id),
    FOREIGN KEY(user_id,company_id) REFERENCES users(id,company_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS sale_replays_v2(
    company_id INTEGER NOT NULL, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    client_sale_id TEXT NOT NULL, request_hash TEXT NOT NULL, sale_id INTEGER NOT NULL,
    PRIMARY KEY(company_id,user_id,client_sale_id),
    FOREIGN KEY(sale_id,company_id) REFERENCES sales(id,company_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS adjustment_replays_v2(
    company_id INTEGER NOT NULL, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    client_adjustment_id TEXT NOT NULL, request_hash TEXT NOT NULL, product_id INTEGER NOT NULL,
    quantity_after INTEGER NOT NULL, PRIMARY KEY(company_id,user_id,client_adjustment_id)
);
CREATE TABLE IF NOT EXISTS cost_events_v2(
    id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL, product_id INTEGER NOT NULL,
    prior_value_cents INTEGER, new_value_cents INTEGER NOT NULL, actor_id INTEGER NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    FOREIGN KEY(product_id,company_id) REFERENCES products(id,company_id) ON DELETE CASCADE
);
CREATE TRIGGER IF NOT EXISTS user_membership_create AFTER INSERT ON users BEGIN
    INSERT OR IGNORE INTO company_memberships(account_id,company_id,role,disabled) VALUES(NEW.id,NEW.company_id,NEW.role,NEW.disabled);
    INSERT OR IGNORE INTO business_subscriptions(account_id,plan,status) VALUES(NEW.id,'standard','active');
END;
CREATE TRIGGER IF NOT EXISTS replay_sale_v2_mirror AFTER INSERT ON sale_replays BEGIN
    INSERT OR IGNORE INTO sale_replays_v2(company_id,user_id,client_sale_id,request_hash,sale_id)
    VALUES(NEW.company_id,NEW.user_id,NEW.client_sale_id,NEW.request_hash,NEW.sale_id);
END;
CREATE TRIGGER IF NOT EXISTS replay_adjust_v2_mirror AFTER INSERT ON adjustment_replays BEGIN
    INSERT OR IGNORE INTO adjustment_replays_v2(company_id,user_id,client_adjustment_id,request_hash,product_id,quantity_after)
    VALUES(NEW.company_id,NEW.user_id,NEW.client_adjustment_id,NEW.request_hash,NEW.product_id,NEW.quantity_after);
END;
CREATE TRIGGER IF NOT EXISTS cost_event_legacy_mirror AFTER INSERT ON cost_events_v2 BEGIN
    INSERT OR IGNORE INTO cost_events(company_id,product_id,prior_value_cents,new_value_cents,actor_id)
    SELECT NEW.company_id,NEW.product_id,NEW.prior_value_cents,NEW.new_value_cents,NEW.actor_id
    WHERE EXISTS(SELECT 1 FROM users WHERE id=NEW.actor_id AND company_id=NEW.company_id);
END;
'''

def connect():
    return connect_database(DB)

def migrate_plan_table(db, table):
    ddl=db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone()
    if not ddl or all(f"'{plan}'" in (ddl['sql'] or '') for plan in ('basic','standard','premium')):
        return
    if table=='business_subscriptions':
        db.execute('''CREATE TABLE business_subscriptions_new(
            account_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            plan TEXT NOT NULL DEFAULT 'standard' CHECK(plan IN ('basic','standard','premium')),
            billing_interval TEXT CHECK(billing_interval IS NULL OR billing_interval IN ('monthly','annually')),
            status TEXT NOT NULL DEFAULT 'active', paystack_customer_code TEXT, paystack_subscription_code TEXT,
            trial_started_at TEXT, trial_ends_at TEXT,
            updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
        )''')
        db.execute('''INSERT INTO business_subscriptions_new(account_id,plan,billing_interval,status,paystack_customer_code,
            paystack_subscription_code,trial_started_at,trial_ends_at,updated_at)
            SELECT account_id,CASE plan WHEN 'single' THEN 'standard' WHEN 'multi' THEN 'premium'
                WHEN 'basic' THEN 'basic' WHEN 'standard' THEN 'standard' WHEN 'premium' THEN 'premium' ELSE 'standard' END,
                billing_interval,status,paystack_customer_code,paystack_subscription_code,trial_started_at,trial_ends_at,updated_at
            FROM business_subscriptions''')
        db.execute('DROP TABLE business_subscriptions')
        db.execute('ALTER TABLE business_subscriptions_new RENAME TO business_subscriptions')
    elif table=='billing_transactions':
        db.execute('''CREATE TABLE billing_transactions_new(
            reference TEXT PRIMARY KEY, account_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            plan TEXT NOT NULL CHECK(plan IN ('basic','standard','premium')),
            billing_interval TEXT NOT NULL CHECK(billing_interval IN ('monthly','annually')),
            status TEXT NOT NULL DEFAULT 'initialized',
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
        )''')
        db.execute('''INSERT INTO billing_transactions_new(reference,account_id,plan,billing_interval,status,created_at)
            SELECT reference,account_id,CASE plan WHEN 'single' THEN 'standard' WHEN 'multi' THEN 'premium'
                WHEN 'basic' THEN 'basic' WHEN 'standard' THEN 'standard' WHEN 'premium' THEN 'premium' ELSE 'standard' END,
                billing_interval,status,created_at FROM billing_transactions''')
        db.execute('DROP TABLE billing_transactions')
        db.execute('ALTER TABLE billing_transactions_new RENAME TO billing_transactions')

def init_db():
    if os.environ.get('RENDER') and not using_postgres():
        raise RuntimeError('Render deployment requires DATABASE_URL; refusing temporary local SQLite storage.')
    if using_postgres():
        with connect() as db:
            # Hosted instances use versioned PostgreSQL DDL. Never create an
            # SQLite file on Render's ephemeral filesystem as a fallback.
            apply_postgres_schema(db)
            db.execute('BEGIN IMMEDIATE')
            try:
                db.execute('''INSERT OR IGNORE INTO session_workspaces(token_hash,company_id)
                    SELECT s.token_hash,u.company_id FROM sessions s JOIN users u ON u.id=s.user_id''')
                trial_start=utc_timestamp()
                trial_end=add_calendar_months(datetime.now(timezone.utc),3)
                trial_end_text=utc_timestamp(trial_end)
                db.execute("""UPDATE business_subscriptions SET plan='standard',trial_started_at=?,trial_ends_at=?
                    WHERE billing_interval IS NULL AND trial_started_at IS NULL AND trial_ends_at IS NULL
                    AND status IN ('active','pending') AND account_id IN (SELECT id FROM users WHERE role='owner')""",
                    (trial_start,trial_end_text))
                db.execute('''INSERT OR IGNORE INTO company_memberships(account_id,company_id,role,disabled)
                    SELECT id,company_id,role,disabled FROM users''')
                db.execute("INSERT OR IGNORE INTO business_subscriptions(account_id,plan,status) SELECT id,'standard','active' FROM users")
                db.execute("""UPDATE business_subscriptions SET plan='standard',trial_started_at=?,trial_ends_at=?
                    WHERE billing_interval IS NULL AND trial_started_at IS NULL AND trial_ends_at IS NULL
                    AND status IN ('active','pending') AND account_id IN (SELECT id FROM users WHERE role='owner')""",
                    (trial_start,trial_end_text))
                db.execute('''INSERT OR IGNORE INTO sale_replays_v2(company_id,user_id,client_sale_id,request_hash,sale_id)
                    SELECT company_id,user_id,client_sale_id,request_hash,sale_id FROM sale_replays''')
                db.execute('''INSERT OR IGNORE INTO adjustment_replays_v2(company_id,user_id,client_adjustment_id,request_hash,product_id,quantity_after)
                    SELECT company_id,user_id,client_adjustment_id,request_hash,product_id,quantity_after FROM adjustment_replays''')
                db.execute('''INSERT INTO product_identities(company_id,product_id)
                    SELECT p.company_id,p.id FROM products p
                    WHERE NOT EXISTS (SELECT 1 FROM product_identities i
                        WHERE i.company_id=p.company_id AND i.product_id=p.id)''')
                db.commit()
            except Exception:
                db.rollback()
                raise
        return
    with connect() as db:
        db.executescript(SCHEMA)
        # Serialized, idempotent migration; identities already assigned by the
        # insert trigger or another process must never be replaced.
        db.execute('BEGIN IMMEDIATE')
        try:
            sale_item_columns = {row['name'] for row in db.execute('PRAGMA table_info(sale_items)')}
            if 'original_price_cents' not in sale_item_columns:
                db.execute('ALTER TABLE sale_items ADD COLUMN original_price_cents INTEGER CHECK(original_price_cents IS NULL OR original_price_cents>=0)')
            for column, ddl in (
                ('reference_price_cents','INTEGER CHECK(reference_price_cents IS NULL OR reference_price_cents>=0)'),
                ('price_type',"TEXT CHECK(price_type IS NULL OR price_type IN ('retail','wholesale'))"),
                ('discount_cents','INTEGER CHECK(discount_cents IS NULL OR discount_cents>=0)'),
            ):
                if column not in sale_item_columns:
                    db.execute(f'ALTER TABLE sale_items ADD COLUMN {column} {ddl}')
            db.execute('''INSERT OR IGNORE INTO session_workspaces(token_hash,company_id)
                SELECT s.token_hash,u.company_id FROM sessions s JOIN users u ON u.id=s.user_id''')
            product_columns = {row['name'] for row in db.execute('PRAGMA table_info(products)')}
            if 'price_known' not in product_columns:
                db.execute('ALTER TABLE products ADD COLUMN price_known INTEGER NOT NULL DEFAULT 1 CHECK(price_known IN (0,1))')
            if 'wholesale_price_cents' not in product_columns:
                db.execute('ALTER TABLE products ADD COLUMN wholesale_price_cents INTEGER CHECK(wholesale_price_cents IS NULL OR wholesale_price_cents>=0)')
            if 'archived' not in product_columns:
                db.execute('ALTER TABLE products ADD COLUMN archived INTEGER NOT NULL DEFAULT 0 CHECK(archived IN (0,1))')
            if 'cost_price_cents' not in product_columns:
                db.execute('ALTER TABLE products ADD COLUMN cost_price_cents INTEGER CHECK(cost_price_cents IS NULL OR cost_price_cents>=0)')
                known_stock = db.execute('''SELECT p.id,p.company_id,p.quantity,c.stock_value_cents FROM products p
                    LEFT JOIN product_costs c ON c.company_id=p.company_id AND c.product_id=p.id
                    WHERE p.cost_price_cents IS NULL AND p.quantity>0 AND c.stock_value_cents IS NOT NULL''').fetchall()
                for product in known_stock:
                    db.execute('UPDATE products SET cost_price_cents=? WHERE company_id=? AND id=?',
                               (round_ratio(product['stock_value_cents'],product['quantity']),product['company_id'],product['id']))
                empty_stock = db.execute('''SELECT p.id,p.company_id,si.quantity,c.cost_total_cents FROM products p
                    JOIN sale_items si ON si.product_id=p.id AND si.company_id=p.company_id
                    JOIN sale_item_costs c ON c.sale_item_id=si.id AND c.company_id=si.company_id
                    WHERE p.cost_price_cents IS NULL AND p.quantity=0 AND c.cost_total_cents IS NOT NULL
                    ORDER BY p.company_id,p.id,si.id DESC''').fetchall()
                for product in empty_stock:
                    db.execute('UPDATE products SET cost_price_cents=? WHERE company_id=? AND id=? AND cost_price_cents IS NULL',
                               (round_ratio(product['cost_total_cents'],product['quantity']),product['company_id'],product['id']))
            subscription_columns = {row['name'] for row in db.execute('PRAGMA table_info(business_subscriptions)')}
            if 'billing_interval' not in subscription_columns:
                db.execute('ALTER TABLE business_subscriptions ADD COLUMN billing_interval TEXT')
            if 'trial_started_at' not in subscription_columns:
                db.execute('ALTER TABLE business_subscriptions ADD COLUMN trial_started_at TEXT')
            if 'trial_ends_at' not in subscription_columns:
                db.execute('ALTER TABLE business_subscriptions ADD COLUMN trial_ends_at TEXT')
            db.execute('DROP TRIGGER IF EXISTS user_membership_create')
            migrate_plan_table(db,'business_subscriptions')
            migrate_plan_table(db,'billing_transactions')
            db.execute('''CREATE TRIGGER user_membership_create AFTER INSERT ON users BEGIN
                INSERT OR IGNORE INTO company_memberships(account_id,company_id,role,disabled) VALUES(NEW.id,NEW.company_id,NEW.role,NEW.disabled);
                INSERT OR IGNORE INTO business_subscriptions(account_id,plan,status) VALUES(NEW.id,'standard','active');
            END''')
            trial_start=utc_timestamp()
            trial_end=add_calendar_months(datetime.now(timezone.utc),3)
            trial_end_text=utc_timestamp(trial_end)
            db.execute("""UPDATE business_subscriptions SET plan='standard',trial_started_at=?,trial_ends_at=?
                WHERE billing_interval IS NULL AND trial_started_at IS NULL AND trial_ends_at IS NULL
                AND status IN ('active','pending') AND account_id IN (SELECT id FROM users WHERE role='owner')""",(trial_start,trial_end_text))
            db.execute('''INSERT OR IGNORE INTO company_memberships(account_id,company_id,role,disabled)
                SELECT id,company_id,role,disabled FROM users''')
            db.execute("INSERT OR IGNORE INTO business_subscriptions(account_id,plan,status) SELECT id,'standard','active' FROM users")
            db.execute("""UPDATE business_subscriptions SET plan='standard',trial_started_at=?,trial_ends_at=?
                WHERE billing_interval IS NULL AND trial_started_at IS NULL AND trial_ends_at IS NULL
                AND status IN ('active','pending') AND account_id IN (SELECT id FROM users WHERE role='owner')""",(trial_start,trial_end_text))
            db.execute('''INSERT OR IGNORE INTO sale_replays_v2(company_id,user_id,client_sale_id,request_hash,sale_id)
                SELECT company_id,user_id,client_sale_id,request_hash,sale_id FROM sale_replays''')
            db.execute('''INSERT OR IGNORE INTO adjustment_replays_v2(company_id,user_id,client_adjustment_id,request_hash,product_id,quantity_after)
                SELECT company_id,user_id,client_adjustment_id,request_hash,product_id,quantity_after FROM adjustment_replays''')
            db.execute('''INSERT INTO product_identities(company_id,product_id)
                SELECT p.company_id,p.id FROM products p
                WHERE NOT EXISTS (SELECT 1 FROM product_identities i
                    WHERE i.company_id=p.company_id AND i.product_id=p.id)''')
            db.commit()
        except Exception:
            db.rollback()
            raise

def pw_hash(password, salt):
    return hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'), bytes.fromhex(salt), ITERATIONS).hex()

def token_hash(token):
    return hashlib.sha256(token.encode('ascii')).hexdigest()

class APIError(Exception):
    def __init__(self, status, message):
        self.status, self.message = status, message

def utc_timestamp(value=None):
    moment=value or datetime.now(timezone.utc)
    if moment.tzinfo is None: moment=moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00','Z')

def add_calendar_months(moment,months):
    total=moment.year*12+(moment.month-1)+months
    year,month=divmod(total,12); month+=1
    return moment.replace(year=year,month=month,day=min(moment.day,calendar.monthrange(year,month)[1]))

def public_subscription(row, billing_exempt=False):
    current=dict(row) if row else {'plan':'standard','billing_interval':None,'status':'active','trial_started_at':None,'trial_ends_at':None}
    if billing_exempt:
        current.update(plan='premium', billing_interval=None, status='active', trial_started_at=None,
                       trial_ends_at=None, trial_active=False, trial_days_remaining=0, billing_exempt=True)
        return current
    now=utc_timestamp()
    trial_end=current.get('trial_ends_at')
    trial_active=bool(not current.get('billing_interval') and trial_end and trial_end>now)
    paid_active=bool(current.get('billing_interval') and current.get('status') in ('active','non_renewing'))
    current['plan']=displayed_plan(current.get('plan'))
    current['trial_active']=trial_active
    current['trial_days_remaining']=max(0,(datetime.fromisoformat(trial_end.replace('Z','+00:00')).date()-datetime.now(timezone.utc).date()).days) if trial_active else 0
    if paid_active or trial_active or not subscriptions_enforced(): current['status']='active'
    elif trial_end: current['status']='expired'
    else: current['status']='pending'
    current['billing_exempt']=False
    return current

def billing_exempt_email(email):
    """Exact, case-insensitive match against server-managed exempt owner emails."""
    normalized=str(email or '').strip().casefold()
    if not normalized: return False
    configured={item.strip().casefold() for item in os.environ.get('BILLING_EXEMPT_EMAILS','').split(',') if item.strip()}
    return normalized in configured

def subscriptions_enforced():
    # Development is always an open sandbox. Billing gates only activate when
    # the operator explicitly marks the deployment as production.
    environment=os.environ.get('APP_ENV','development').strip().lower()
    return environment == 'production' and os.environ.get('PAYSTACK_ENFORCE_SUBSCRIPTION','0').strip().lower() in ('1','true','yes','on')

def stored_plan(plan):
    return {'single':'standard','multi':'premium'}.get(plan,plan)

def displayed_plan(plan):
    return {'single':'standard','multi':'premium'}.get(plan,plan if plan in ('basic','standard','premium') else 'standard')

def paystack_plans():
    # Accept legacy SINGLE/MULTI names so existing private .env files continue to work.
    return {
        ('basic','monthly'): (os.environ.get('PAYSTACK_PLAN_BASIC_MONTHLY') or '').strip(),
        ('basic','annually'): (os.environ.get('PAYSTACK_PLAN_BASIC_ANNUALLY') or '').strip(),
        ('standard','monthly'): (os.environ.get('PAYSTACK_PLAN_STANDARD_MONTHLY') or os.environ.get('PAYSTACK_PLAN_SINGLE_MONTHLY','')).strip(),
        ('standard','annually'): (os.environ.get('PAYSTACK_PLAN_STANDARD_ANNUALLY') or os.environ.get('PAYSTACK_PLAN_SINGLE_ANNUALLY','')).strip(),
        ('premium','monthly'): (os.environ.get('PAYSTACK_PLAN_PREMIUM_MONTHLY') or os.environ.get('PAYSTACK_PLAN_MULTI_MONTHLY','')).strip(),
        ('premium','annually'): (os.environ.get('PAYSTACK_PLAN_PREMIUM_ANNUALLY') or os.environ.get('PAYSTACK_PLAN_MULTI_ANNUALLY','')).strip(),
    }

_public_plan_cache = {'expires':0.0,'options':None}
_public_plan_cache_lock = Lock()

def public_plan_options():
    """Return only public plan names and prices; never expose payment details."""
    now=time.monotonic()
    with _public_plan_cache_lock:
        if _public_plan_cache['expires']>now and _public_plan_cache['options'] is not None:
            return list(_public_plan_cache['options'])
        configured=paystack_plans()
        catalog={}
        cache_for=300
        if any(configured.values()) and os.environ.get('PAYSTACK_SECRET_KEY','').strip():
            try:
                found=paystack_request('plan?perPage=100')
                catalog={row.get('plan_code'):row for row in found if isinstance(row,dict)} if isinstance(found,list) else {}
                cache_for=900
            except APIError:
                cache_for=60
        options=[]
        for (tier,interval),code in configured.items():
            detail=catalog.get(code,{})
            options.append({'plan':tier,'interval':interval,'available':bool(code and detail),
                'amount':detail.get('amount'),'currency':detail.get('currency')})
        _public_plan_cache.update(expires=now+cache_for,options=options)
        return list(options)

def paystack_request(path, payload=None):
    secret = os.environ.get('PAYSTACK_SECRET_KEY','').strip()
    if not secret: raise APIError(503,'Paystack is not configured')
    data = json.dumps(payload).encode('utf-8') if payload is not None else None
    request = Request('https://api.paystack.co/' + path.lstrip('/'), data=data,
        headers={'Authorization':'Bearer ' + secret,'Content-Type':'application/json','Accept':'application/json'},
        method='POST' if payload is not None else 'GET')
    try:
        with urlopen(request,timeout=15) as response:
            result=json.loads(response.read().decode('utf-8'))
    except (HTTPError,URLError,TimeoutError,ValueError,UnicodeError):
        raise APIError(502,'Paystack could not complete the request') from None
    if not isinstance(result,dict) or result.get('status') is not True:
        raise APIError(502,'Paystack did not accept the request')
    return result.get('data') or {}

def verify_paystack_webhook(raw, headers):
    signing_secret=os.environ.get('PAYSTACK_WEBHOOK_SECRET','').strip()
    signature=headers.get('paystack-signature','')
    if signing_secret and signature:
        parts={}
        for part in signature.split(','):
            if '=' in part:
                key,value=part.split('=',1); parts.setdefault(key.strip(),[]).append(value.strip())
        times=parts.get('t',[]); now=int(time.time())
        if len(times)!=1 or not times[0].isdigit() or abs(now-int(times[0]))>300: return False
        message=times[0].encode('ascii')+b'.'+raw
        expected=hmac.new(signing_secret.encode('utf-8'),message,hashlib.sha512).hexdigest()
        for item in parts.get('v1',[]):
            _,sep,digest=item.partition(':')
            if sep and len(digest)==128 and hmac.compare_digest(expected,digest.lower()): return True
        return False
    secret=os.environ.get('PAYSTACK_SECRET_KEY','').strip()
    legacy=headers.get('x-paystack-signature','')
    return bool(secret and legacy and hmac.compare_digest(hmac.new(secret.encode('utf-8'),raw,hashlib.sha512).hexdigest(),legacy))

def field(data, name, limit=200, required=True):
    value = data.get(name)
    if value is None and not required:
        return ''
    if not isinstance(value, str) or len(value) > limit or (required and not value.strip()):
        raise APIError(400, 'Invalid ' + name)
    value = value.strip()
    if any(ord(c) < 32 for c in value):
        raise APIError(400, 'Invalid ' + name)
    return value

def email_field(data):
    email = field(data, 'email', 254).lower()
    if not EMAIL_RE.fullmatch(email):
        raise APIError(400, 'Invalid email')
    return email

def password_field(data):
    value = data.get('password')
    if not isinstance(value, str) or len(value) < 6 or len(value) > 256 or '\x00' in value:
        raise APIError(400, 'Password must be 6 to 256 characters')
    return value

def integer(data, key, min_value=0, max_value=1_000_000_000):
    value = data.get(key)
    if type(value) is not int or not min_value <= value <= max_value:
        raise APIError(400, 'Invalid ' + key)
    return value

def product_fields(data, create):
    raw_price = data.get('price_cents')
    price = integer(data,'price_cents') if type(raw_price) is int else None
    if create and price is None:
        raise APIError(400, 'Enter a selling price when adding a product manually')
    if raw_price is not None and price is None:
        raise APIError(400, 'Invalid price_cents')
    result = (field(data,'name'), field(data,'sku',100), field(data,'category',100,False), price, integer(data,'reorder_level'))
    if create:
        result += (integer(data,'quantity'),)
    elif 'quantity' in data:
        raise APIError(400, 'Quantity cannot be updated here')
    return result

def wholesale_price_field(data):
    if 'wholesale_price_cents' not in data or data['wholesale_price_cents'] is None:
        return None
    return integer(data, 'wholesale_price_cents', 0, 1_000_000_000)

def validate_wholesale_price(wholesale, selling):
    if wholesale is not None and (selling is None or wholesale >= selling):
        raise APIError(400, 'Wholesale price must be lower than the selling price. Check the cost price or enter a lower wholesale price.')

def checked_cost(value):
    # Python arithmetic does not overflow; reject before handing a value to SQLite.
    if value < 0 or value > MAX_SQLITE_INT:
        raise APIError(400, 'Stock cost too large')
    return value

def round_ratio(numerator, denominator):
    return (numerator * 2 + denominator) // (2 * denominator)

def stock_value(db, cid, pid, quantity):
    if quantity == 0:
        return 0
    row = db.execute('SELECT stock_value_cents FROM product_costs WHERE company_id=? AND product_id=?', (cid, pid)).fetchone()
    return row['stock_value_cents'] if row else None

def save_stock_value(db, cid, pid, value):
    db.execute('''INSERT INTO product_costs(company_id,product_id,stock_value_cents) VALUES(?,?,?)
                  ON CONFLICT(company_id,product_id) DO UPDATE SET stock_value_cents=excluded.stock_value_cents''', (cid, pid, value))

def product_record(row, include_cost=True):
    item = dict(row)
    qty = item['quantity']
    if qty == 0:
        item['stock_value_cents'] = 0
    value = item['stock_value_cents']
    item['average_cost_cents'] = round_ratio(value, qty) if qty and value is not None else None
    item['calculated_wholesale_price_cents'] = None
    if (item['price_cents'] is not None and item['cost_price_cents'] is not None
            and item['cost_price_cents'] < item['price_cents']):
        item['calculated_wholesale_price_cents'] = (item['cost_price_cents'] + item['price_cents']) // 2
    manual_wholesale = item['wholesale_price_cents']
    item['effective_wholesale_price_cents'] = (manual_wholesale
        if manual_wholesale is not None and item['price_cents'] is not None
        and manual_wholesale < item['price_cents']
        else item['calculated_wholesale_price_cents'])
    if not include_cost:
        item['cost_price_cents'] = None
        item['stock_value_cents'] = None
        item['average_cost_cents'] = None
    return item

def product_list(db, company_id, include_cost=True):
    return [product_record(x, include_cost) for x in db.execute('''SELECT p.id,p.name,p.sku,p.category,CASE WHEN p.price_known=1 THEN p.price_cents ELSE NULL END AS price_cents,p.cost_price_cents,p.wholesale_price_cents,p.quantity,p.reorder_level,c.stock_value_cents,i.product_token,(SELECT COUNT(*) FROM sale_items si WHERE si.company_id=p.company_id AND si.product_id=p.id) AS sale_count
        FROM products p LEFT JOIN product_costs c ON c.company_id=p.company_id AND c.product_id=p.id
        LEFT JOIN product_identities i ON i.company_id=p.company_id AND i.product_id=p.id
        WHERE p.company_id=? AND p.archived=0 ORDER BY p.name,p.id''', (company_id,))]

def product_one(db, company_id, product_id):
    row = db.execute('''SELECT p.id,p.name,p.sku,p.category,CASE WHEN p.price_known=1 THEN p.price_cents ELSE NULL END AS price_cents,p.cost_price_cents,p.wholesale_price_cents,p.quantity,p.reorder_level,c.stock_value_cents,i.product_token,(SELECT COUNT(*) FROM sale_items si WHERE si.company_id=p.company_id AND si.product_id=p.id) AS sale_count
        FROM products p LEFT JOIN product_costs c ON c.company_id=p.company_id AND c.product_id=p.id
        LEFT JOIN product_identities i ON i.company_id=p.company_id AND i.product_id=p.id
        WHERE p.company_id=? AND p.id=? AND p.archived=0''', (company_id, product_id)).fetchone()
    return product_record(row) if row else None

def verify_product_token(db, company_id, product_id, token):
    # No lookup or inference can recover the identity of a legacy queued item.
    if not isinstance(token, str) or not re.fullmatch(r'[0-9a-f]{32}', token):
        raise APIError(409, 'Missing or invalid product identity; reconcile this queued operation')
    row = db.execute('''SELECT i.product_token FROM product_identities i JOIN products p
        ON p.id=i.product_id AND p.company_id=i.company_id
        WHERE i.company_id=? AND i.product_id=? AND p.archived=0''', (company_id, product_id)).fetchone()
    if not row or not hmac.compare_digest(token, row['product_token']):
        raise APIError(409, 'Product identity changed or product unavailable; reconcile this queued operation')

def sales_list(db, company_id, include_cost=True):
    rows = db.execute('SELECT id,created_at,total_cents,created_by,note FROM sales WHERE company_id=? ORDER BY id DESC', (company_id,)).fetchall()
    result = []
    for row in rows:
        sale = dict(row)
        sale['items'] = []
        for item in db.execute('''SELECT i.name,i.sku,i.quantity,i.unit_price_cents,i.original_price_cents,
            i.reference_price_cents,i.price_type,i.discount_cents,c.cost_total_cents
            FROM sale_items i LEFT JOIN sale_item_costs c ON c.company_id=i.company_id AND c.sale_item_id=i.id
            WHERE i.company_id=? AND i.sale_id=? ORDER BY i.id''', (company_id, row['id'])):
            line = dict(item)
            cost = line['cost_total_cents']
            if include_cost:
                line['gross_profit_cents'] = line['quantity'] * line['unit_price_cents'] - cost if cost is not None else None
            else:
                line.pop('cost_total_cents', None)
            sale['items'].append(line)
        result.append(sale)
    return result


def group_import_sales(lines):
    groups, errors, seen = {}, [], set()
    for line in lines:
        key = line['sale_key']
        group = groups.get(key)
        if group is None:
            group = {'sale_key':key, 'created_at':line['created_at'], 'note':line['note'],
                     'created_by':line['created_by'], 'items':[]}
            groups[key] = group
        elif (group['created_at'] != line['created_at'] or group['note'] != line['note']
              or group['created_by'] != line['created_by']):
            errors.append(f"Row {line['row_number']}: rows in sale {key} must use the same date, note and seller.")
            continue
        group_sku = (key, line['sku'].casefold())
        if group_sku in seen:
            errors.append(f"Row {line['row_number']}: sale {key} has the same SKU more than once.")
            continue
        seen.add(group_sku)
        group['items'].append(line)
        if len(group['items']) > 100:
            errors.append(f"Sale {key} has more than 100 product rows.")
    return list(groups.values()), errors


def prepare_import(db, company_id, kind, filename, content, deduct_stock=False, column_map=None):
    try:
        headers, rows = read_spreadsheet(filename, content)
        if kind == 'products':
            parsed, errors = parse_products(headers, rows)
        elif kind == 'expenses':
            if column_map:
                required = ('date','category','amount')
                sources = [column_map.get(key) for key in required]
                if any(source not in headers for source in sources) or len(set(sources)) != len(sources):
                    raise APIError(400, 'Choose a different spreadsheet column for each required expense field.')
                amount_mode = column_map.get('amount_mode', 'currency')
                if amount_mode not in ('currency','cents'):
                    raise APIError(400, 'Choose whether the amount column uses currency or minor units.')
                amount_key = 'amount_cents' if amount_mode == 'cents' else 'amount'
                mapped_rows = []
                for row in rows:
                    mapped = {'row_number':row['row_number'], 'date':row[sources[0]],
                              'category':row[sources[1]], amount_key:row[sources[2]],
                              'note':row.get(column_map.get('note'), '') if column_map.get('note') in headers else ''}
                    mapped_rows.append(mapped)
                headers = ['date','category',amount_key,'note']
                rows = mapped_rows
            parsed, errors = parse_expenses(headers, rows, datetime.now(expense_zone()).date(), EXPENSE_MAX_CENTS)
        else:
            parsed, errors = parse_sales(headers, rows)
    except SpreadsheetError as exc:
        raise APIError(400, str(exc)) from None
    errors = list(errors)
    if kind == 'products':
        rows_to_import, skipped, cost_updates = [], [], []
        missing_price_count = 0
        for product in parsed:
            existing = db.execute('SELECT id,cost_price_cents,archived FROM products WHERE company_id=? AND lower(sku)=lower(?) LIMIT 1',
                                  (company_id, product['sku'])).fetchone()
            if not existing and product.get('sku_generated') and product.get('source_model'):
                model_rows = db.execute('SELECT id,name,cost_price_cents,archived FROM products WHERE company_id=? AND lower(sku)=lower(?)',
                                         (company_id,product['source_model'])).fetchall()
                normalized_name = ' '.join(product['name'].split()).casefold()
                existing = next((row for row in model_rows
                                 if ' '.join(row['name'].split()).casefold() == normalized_name),None)
            if existing:
                update_cost = not existing['archived'] and product['purchase_cost_cents'] is not None and product['purchase_cost_cents'] != existing['cost_price_cents']
                skipped.append({'row_number':product['row_number'], 'sku':product['sku'], 'cost_price_update':update_cost})
                if update_cost:
                    cost_updates.append({**product,'id':existing['id']})
            else:
                if product['price_cents'] is None:
                    missing_price_count += 1
                rows_to_import.append(product)
        row_count = sum(len(p.get('source_rows',[p['row_number']])) for p in parsed)
        consolidated_count = row_count - len(parsed)
        return {'rows':rows_to_import, 'errors':errors[:50], 'row_count':row_count,
                'import_count':len(rows_to_import), 'skipped':skipped,
                'skipped_count':len(skipped), 'cost_update_count':len(cost_updates),
                'cost_updates':cost_updates, 'sale_count':0,
                'consolidated_count':consolidated_count,
                'generated_rows':[{'row_number':p['row_number'],'sku':p['sku']}
                                  for p in rows_to_import if p['sku_generated']][:20],
                'generated_sku_count':sum(1 for p in rows_to_import if p['sku_generated']),
                'missing_price_count':missing_price_count}
    elif kind == 'expenses':
        return {'rows':parsed, 'errors':errors[:50], 'row_count':len(rows),
                'import_count':len(parsed), 'total_cents':sum(row['amount_cents'] for row in parsed)}
    else:
        groups, group_errors = group_import_sales(parsed)
        errors.extend(group_errors)
        products = {}
        for line in parsed:
            if line['sku'] not in products:
                products[line['sku']] = db.execute('''SELECT id,name,sku,quantity,
                    CASE WHEN price_known=1 THEN price_cents ELSE NULL END AS price_cents
                    FROM products WHERE company_id=? AND sku=?''', (company_id,line['sku'])).fetchone()
            if not products[line['sku']]:
                errors.append(f"Row {line['row_number']}: SKU {line['sku']} does not exist in this workspace.")
            elif line['unit_price_cents'] is None and products[line['sku']]['price_cents'] is None:
                errors.append(f"Row {line['row_number']}: SKU {line['sku']} has no selling price. Add one to the sheet or product before importing this sale.")
        if deduct_stock:
            requested = {}
            for line in parsed:
                requested[line['sku']] = requested.get(line['sku'], 0) + line['quantity']
            for sku, quantity in requested.items():
                product = products.get(sku)
                if product and product['quantity'] < quantity:
                    errors.append(f"SKU {sku} has {product['quantity']} in stock but the import needs {quantity}.")
        return {'rows':parsed, 'groups':groups, 'products':products,
                'errors':errors[:50], 'row_count':len(parsed), 'sale_count':len(groups)}
    return {'rows':parsed, 'errors':errors[:50], 'row_count':len(parsed), 'sale_count':0}


def save_import_batch(db, company_id, kind, file_hash, count, actor_name):
    db.execute('''INSERT INTO import_batches(company_id,kind,file_hash,item_count,created_by)
        VALUES(?,?,?,?,?)''', (company_id,kind,file_hash,count,actor_name))


def import_kind_from_path(path):
    """Recognize product, sales, and expense import endpoints."""
    parts = set(path.rstrip('/').lower().split('/'))
    if 'import' not in parts:
        return None
    if path.rstrip('/').lower() == '/api/import':
        return 'auto'
    if parts.intersection({'product','products'}):
        return 'products'
    if parts.intersection({'expense','expenses'}):
        return 'expenses'
    if parts.intersection({'sale','sales'}):
        return 'sales'
    return None


def commit_product_import(db, company_id, user, prepared, file_hash):
    if prepared['errors']:
        raise APIError(400, prepared['errors'][0])
    db.execute('BEGIN IMMEDIATE')
    existing = db.execute('SELECT item_count FROM import_batches WHERE company_id=? AND kind=? AND file_hash=?',
                          (company_id,'products',file_hash)).fetchone()
    if existing:
        db.commit()
        return {'imported':0, 'duplicate_file':True, 'count':existing['item_count']}
    try:
        imported_count = 0
        skipped_count = prepared['skipped_count']
        for product in prepared['rows']:
            name, sku = product['name'], product['sku']
            if db.execute('SELECT 1 FROM products WHERE company_id=? AND lower(sku)=lower(?) LIMIT 1',
                          (company_id,sku)).fetchone():
                skipped_count += 1
                continue
            pid = db.execute('''INSERT INTO products(company_id,name,sku,category,price_cents,price_known,cost_price_cents,quantity,reorder_level)
                VALUES(?,?,?,?,?,?,?,?,?)''', (company_id,name,sku,product['category'],
                product['price_cents'] if product['price_cents'] is not None else 0,
                int(product['price_cents'] is not None),product['purchase_cost_cents'],product['quantity'],product['reorder_level'])).lastrowid
            quantity, unit_cost = product['quantity'], product['purchase_cost_cents']
            stock_cost = (product['stock_value_cents'] if product['stock_value_cents'] is not None
                          else checked_cost(quantity * unit_cost) if quantity and unit_cost is not None
                          else (0 if quantity == 0 else None))
            save_stock_value(db,company_id,pid,stock_cost)
            if quantity:
                db.execute('''INSERT INTO movements(company_id,product_id,name,sku,delta,quantity_after,reason)
                    VALUES(?,?,?,?,?,?,?)''', (company_id,pid,name,sku,quantity,quantity,'Initial stock (spreadsheet import)'))
            imported_count += 1
        updated_cost_count=0
        for product in prepared.get('cost_updates',[]):
            current=db.execute('SELECT quantity,cost_price_cents FROM products WHERE company_id=? AND id=? AND archived=0',(company_id,product['id'])).fetchone()
            if not current or current['cost_price_cents']==product['purchase_cost_cents']:
                continue
            prior=stock_value(db,company_id,product['id'],current['quantity'])
            value=checked_cost(current['quantity']*product['purchase_cost_cents']) if current['quantity'] else 0
            save_stock_value(db,company_id,product['id'],value)
            db.execute('UPDATE products SET cost_price_cents=? WHERE company_id=? AND id=?',(product['purchase_cost_cents'],company_id,product['id']))
            db.execute('INSERT INTO cost_events_v2(company_id,product_id,prior_value_cents,new_value_cents,actor_id) VALUES(?,?,?,?,?)',(company_id,product['id'],prior,value,user['id']))
            updated_cost_count+=1
        save_import_batch(db,company_id,'products',file_hash,imported_count,user['name'])
        db.commit()
    except INTEGRITY_ERRORS:
        db.rollback()
        raise APIError(409,'An imported SKU already exists. Refresh the product list and remove duplicate rows.') from None
    except Exception:
        db.rollback()
        raise
    return {'imported':imported_count, 'skipped':skipped_count,'updated_costs':updated_cost_count,
            'generated_skus':prepared['generated_sku_count'],
            'consolidated_rows':prepared['consolidated_count'],
            'duplicate_file':False}


def commit_sales_import(db, company_id, user, prepared, file_hash, deduct_stock):
    if prepared['errors']:
        raise APIError(400, prepared['errors'][0])
    db.execute('BEGIN IMMEDIATE')
    existing = db.execute('SELECT item_count FROM import_batches WHERE company_id=? AND kind=? AND file_hash=?',
                          (company_id,'sales',file_hash)).fetchone()
    if existing:
        db.commit()
        return {'imported_sales':0, 'duplicate_file':True, 'count':existing['item_count']}
    try:
        current_products = {}
        for line in prepared['rows']:
            sku = line['sku']
            if sku not in current_products:
                row = db.execute('''SELECT id,name,sku,quantity,
                    CASE WHEN price_known=1 THEN price_cents ELSE NULL END AS price_cents FROM products
                    WHERE company_id=? AND sku=?''', (company_id,sku)).fetchone()
                if not row:
                    raise APIError(409,f"SKU {sku} changed while the spreadsheet was being imported.")
                if line['unit_price_cents'] is None and row['price_cents'] is None:
                    raise APIError(409,f"SKU {sku} has no selling price. Add one to the sale spreadsheet or product first.")
                current_products[sku] = {'row':row, 'quantity':row['quantity']}
        stock = current_products
        if deduct_stock:
            requested = {}
            for line in prepared['rows']:
                requested[line['sku']] = requested.get(line['sku'],0)+line['quantity']
            for sku,quantity in requested.items():
                if stock[sku]['quantity'] < quantity:
                    raise APIError(409,f"SKU {sku} no longer has enough stock for this import.")
        imported_sales = 0
        for sale in prepared['groups']:
            lines = []
            total = 0
            for line in sale['items']:
                product = stock.get(line['sku'])
                if not product:
                    raise APIError(400, f"SKU {line['sku']} is no longer available.")
                row = product['row']
                price = line['unit_price_cents'] if line['unit_price_cents'] is not None else row['price_cents']
                total += price * line['quantity']
                if total > MAX_SQLITE_INT:
                    raise APIError(400, f"Sale {sale['sale_key']} total is too large.")
                if deduct_stock and product['quantity'] < line['quantity']:
                    raise APIError(409, f"Not enough stock for SKU {line['sku']} during import.")
                lines.append((line,row,price,product))
            created_at = sale['created_at'] or utc_timestamp()
            sid = db.execute('''INSERT INTO sales(company_id,created_at,total_cents,created_by,note)
                VALUES(?,?,?,?,?)''', (company_id,created_at,total,sale['created_by'] or user['name'],sale['note'])).lastrowid
            for line,row,price,product in lines:
                quantity = line['quantity']
                cost = None
                if deduct_stock:
                    before = product['quantity']
                    after = before - quantity
                    value = stock_value(db,company_id,row['id'],before)
                    inventory_cost = round_ratio(value * quantity,before) if value is not None else None
                    save_stock_value(db,company_id,row['id'],0 if after == 0 else (value-inventory_cost if inventory_cost is not None else None))
                    db.execute('UPDATE products SET quantity=? WHERE id=? AND company_id=?',
                               (after,row['id'],company_id))
                    product['quantity'] = after
                # Sales spreadsheets provide the actual sold price but not a
                # historical price basis. Use the current retail price only
                # when it is at least the imported price; otherwise the old
                # reference cannot be inferred safely.
                reference_price = row['price_cents'] if row['price_cents'] is not None and price <= row['price_cents'] else None
                original_price = reference_price
                discount = (reference_price - price) * quantity if reference_price is not None else None
                item_id = db.execute('''INSERT INTO sale_items(company_id,sale_id,product_id,name,sku,quantity,unit_price_cents,original_price_cents,reference_price_cents,price_type,discount_cents)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?)''', (company_id,sid,row['id'],row['name'],row['sku'],quantity,price,original_price,reference_price,'retail' if reference_price is not None else None,discount)).lastrowid
                db.execute('INSERT INTO sale_item_costs(company_id,sale_item_id,cost_total_cents) VALUES(?,?,?)',
                           (company_id,item_id,line['cost_total_cents']))
                if deduct_stock:
                    db.execute('''INSERT INTO movements(company_id,product_id,name,sku,delta,quantity_after,reason)
                        VALUES(?,?,?,?,?,?,?)''', (company_id,row['id'],row['name'],row['sku'],
                        -quantity,product['quantity'],'Sale #'+str(sid)+' (spreadsheet import)'))
            imported_sales += 1
        save_import_batch(db,company_id,'sales',file_hash,imported_sales,user['name'])
        db.commit()
    except APIError:
        db.rollback()
        raise
    except INTEGRITY_ERRORS:
        db.rollback()
        raise APIError(409,'The spreadsheet import conflicted with a concurrent change. Refresh and try again.') from None
    except Exception:
        db.rollback()
        raise
    return {'imported_sales':imported_sales, 'duplicate_file':False,
            'stock_deducted':bool(deduct_stock)}


def commit_expense_import(db, company_id, user, prepared, file_hash):
    if prepared['errors']:
        raise APIError(400, prepared['errors'][0])
    db.execute('BEGIN IMMEDIATE')
    existing = db.execute('SELECT item_count FROM expense_import_batches WHERE company_id=? AND file_hash=?',
                          (company_id,file_hash)).fetchone()
    if existing:
        db.commit()
        return {'imported_expenses':0, 'duplicate_file':True, 'count':existing['item_count']}
    try:
        for row in prepared['rows']:
            db.execute('''INSERT INTO expenses(company_id,spent_on,category,note,amount_cents,created_by)
                VALUES(?,?,?,?,?,?)''', (company_id,row['spent_on'],row['category'],row['note'],row['amount_cents'],user['id']))
        db.execute('INSERT INTO expense_import_batches(company_id,file_hash,item_count,created_by) VALUES(?,?,?,?)',
                   (company_id,file_hash,len(prepared['rows']),user['id']))
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {'imported_expenses':len(prepared['rows']), 'duplicate_file':False}

EXPENSE_PERIODS = {'day','3days','week','month','year'}
EXPENSE_LIST_LIMIT = 500
EXPENSE_MAX_CENTS = 100_000_000_000
EXPENSE_DELETE_PERIODS = {'week','month','3months','6months','year'}

def expenses_enabled(db, company_id):
    row = db.execute('SELECT expenses_enabled FROM company_settings WHERE company_id=?', (company_id,)).fetchone()
    return bool(row and row[0])

def expense_text(data, key, label, limit, required):
    value = data.get(key, '')
    if not isinstance(value, str): raise APIError(400, f'{label} must be text.')
    value = ' '.join(value.split())
    if required and not value: raise APIError(400, f'Enter a {label.lower()}.')
    if len(value) > limit: raise APIError(400, f'Keep the {label.lower()} under {limit} characters.')
    return value

def expense_date(data, today):
    raw = data.get('spent_on') or today.isoformat()
    try: day = date.fromisoformat(raw) if isinstance(raw, str) and len(raw) == 10 else None
    except ValueError: day = None
    if day is None or day < date(2000, 1, 1) or day > today + timedelta(days=1):
        raise APIError(400, 'Enter a valid date that is not in the future.')
    return day.isoformat()

def expense_zone():
    import reports
    try: return reports.ZoneInfo(os.environ.get('REPORT_TIMEZONE', 'Africa/Lagos'))
    except (reports.ZoneInfoNotFoundError, ValueError):
        raise APIError(503, 'Reporting time zone is unavailable. Ask your administrator to check the time zone setup.')

def expense_report(db, cid, period):
    import reports
    if period not in EXPENSE_PERIODS: raise APIError(400, 'Invalid period')
    zone = expense_zone()
    window = reports.manual_window(period, zone)
    first, last = window.start.astimezone(zone).date().isoformat(), window.end.astimezone(zone).date().isoformat()
    where, args = 'company_id=? AND spent_on BETWEEN ? AND ?', (cid, first, last)
    total, count = db.execute(f'SELECT COALESCE(SUM(amount_cents),0),COUNT(*) FROM expenses WHERE {where}', args).fetchone()
    by_category = [dict(r) for r in db.execute(f'SELECT category,SUM(amount_cents) AS total_cents,COUNT(*) AS count FROM expenses WHERE {where} GROUP BY category ORDER BY SUM(amount_cents) DESC,category', args)]
    items = [dict(r) for r in db.execute(f"""SELECT e.id,e.spent_on,e.category,e.note,e.amount_cents,u.name AS added_by FROM expenses e
        LEFT JOIN users u ON u.id=e.created_by WHERE e.company_id=? AND e.spent_on BETWEEN ? AND ? ORDER BY e.spent_on DESC,e.id DESC LIMIT {EXPENSE_LIST_LIMIT}""", args)]
    return {'kind': 'expenses', 'company_name': db.execute('SELECT name FROM companies WHERE id=?', (cid,)).fetchone()[0],
            'period': period, 'label': window.label, 'start': window.start.isoformat(), 'end': window.end.isoformat(),
            'timezone': zone.key, 'generated_at': datetime.now(zone).isoformat(), 'total_cents': total, 'count': count,
            'average_cents': total // count if count else 0, 'by_category': by_category, 'items': items, 'truncated': count > EXPENSE_LIST_LIMIT}


def expense_csv(db, cid, period):
    import reports
    if period not in EXPENSE_PERIODS:
        raise APIError(400, 'Invalid period')
    zone = expense_zone()
    window = reports.manual_window(period, zone)
    first, last = window.start.astimezone(zone).date().isoformat(), window.end.astimezone(zone).date().isoformat()
    rows = db.execute('''SELECT e.spent_on,e.category,e.note,e.amount_cents,u.name AS added_by
        FROM expenses e LEFT JOIN users u ON u.id=e.created_by
        WHERE e.company_id=? AND e.spent_on BETWEEN ? AND ? ORDER BY e.spent_on DESC,e.id DESC''',
        (cid, first, last)).fetchall()
    output = io.StringIO(newline='')
    writer = csv.writer(output)
    writer.writerow(['date','category','note','amount_cents','added_by'])
    for row in rows:
        values = [row['spent_on'],row['category'],row['note'],row['amount_cents'],row['added_by'] or '']
        writer.writerow([("'" + value if isinstance(value, str) and value.lstrip().startswith(('=', '+', '-', '@')) else value)
                         for value in values])
    return output.getvalue().encode('utf-8-sig')


def expense_delete_window(period):
    if period not in EXPENSE_DELETE_PERIODS:
        raise APIError(400, 'Choose a valid expense deletion period.')
    zone = expense_zone()
    now = datetime.now(zone)
    if period == 'week':
        start = (now.date() - timedelta(days=6))
        label = 'the last 7 days'
    else:
        months = {'month':1,'3months':3,'6months':6,'year':12}[period]
        start = add_calendar_months(now, -months).date()
        label = {'month':'the last month','3months':'the last 3 months',
                 '6months':'the last 6 months','year':'the last 12 months'}[period]
    return start.isoformat(), now.date().isoformat(), label


def expense_delete_preview(db, cid, period):
    start, end, label = expense_delete_window(period)
    row = db.execute('''SELECT COUNT(*) AS count,COALESCE(SUM(amount_cents),0) AS total_cents
        FROM expenses WHERE company_id=? AND spent_on BETWEEN ? AND ?''', (cid,start,end)).fetchone()
    return {'period':period,'label':label,'start':start,'end':end,
            'count':row['count'],'total_cents':row['total_cents']}


class Handler(BaseHTTPRequestHandler):
    server_version = 'Stocbay'
    sys_version = ''
    def log_message(self, fmt, *args):
        # No request bodies, cookies, query strings, emails, or credentials in logs.
        pass

    def send_data(self, status, payload, content_type='application/json; charset=utf-8', extra=None):
        body = payload if isinstance(payload, bytes) else json.dumps(payload, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        if extra:
            for k,v in extra.items(): self.send_header(k,v)
        self.end_headers()
        self.wfile.write(body)

    def raw_body(self):
        if self.headers.get('Transfer-Encoding'):
            self.close_connection = True
            raise APIError(400, 'Invalid request body')
        rawlen = self.headers.get('Content-Length')
        if rawlen is None or not rawlen.isdigit():
            self.close_connection = True
            raise APIError(411, 'Content-Length required')
        length = int(rawlen)
        if length > MAX_BODY:
            self.close_connection = True
            raise APIError(413, 'Request too large')
        if self.headers.get_content_type() != 'application/json':
            self.close_connection = True
            raise APIError(415, 'JSON required')
        return self.rfile.read(length)

    def import_body(self):
        if self.headers.get('Transfer-Encoding'):
            self.close_connection = True
            raise APIError(400, 'Invalid request body')
        rawlen = self.headers.get('Content-Length')
        if rawlen is None or not rawlen.isdigit():
            self.close_connection = True
            raise APIError(411, 'Content-Length required')
        length = int(rawlen)
        if length > MAX_IMPORT_BODY:
            self.close_connection = True
            raise APIError(413, 'Spreadsheet is too large')
        if self.headers.get_content_type() != 'multipart/form-data' or not self.headers.get_boundary():
            self.close_connection = True
            raise APIError(415, 'Upload a CSV or Excel spreadsheet')
        raw = self.rfile.read(length)
        if len(raw) != length:
            raise APIError(400, 'Incomplete upload')
        envelope = (b'Content-Type: ' + self.headers.get('Content-Type').encode('ascii') +
                    b'\r\nMIME-Version: 1.0\r\n\r\n' + raw)
        try:
            message = BytesParser(policy=email_policy).parsebytes(envelope)
            fields, uploads = {}, []
            for part in message.iter_parts():
                if part.get_content_disposition() != 'form-data':
                    continue
                name = part.get_param('name', header='content-disposition')
                if not isinstance(name, str):
                    continue
                payload = part.get_payload(decode=True) or b''
                filename = part.get_filename()
                if filename is not None:
                    uploads.append((filename, payload))
                else:
                    if name in fields:
                        raise APIError(400, 'Duplicate upload field')
                    fields[name] = payload.decode(part.get_content_charset() or 'utf-8').strip()
        except APIError:
            raise
        except (UnicodeError, ValueError):
            raise APIError(400, 'Invalid spreadsheet upload') from None
        if len(uploads) != 1:
            raise APIError(400, 'Choose exactly one spreadsheet file')
        return fields, uploads[0][0], uploads[0][1]

    def json_body(self):
        try:
            obj = json.loads(self.raw_body().decode('utf-8'))
        except (UnicodeDecodeError, ValueError):
            raise APIError(400, 'Invalid JSON')
        if not isinstance(obj, dict): raise APIError(400,'JSON object required')
        return obj

    def session_cookie(self, token, delete=False):
        secure = '; Secure' if os.environ.get('SECURE_COOKIE') == '1' else ''
        return 'session=' + token + '; Path=/; HttpOnly; SameSite=Lax; Max-Age=' + ('0' if delete else str(SESSION_SECONDS)) + secure

    def auth(self, db):
        try:
            jar = cookies.SimpleCookie()
            jar.load(self.headers.get('Cookie',''))
            token = jar['session'].value
            if not re.fullmatch(r'[A-Za-z0-9_-]{43}', token): return None
            row = db.execute('''SELECT u.id,u.name,u.email,u.role AS account_role,m.role,COALESCE(sw.company_id,u.company_id) AS company_id,c.name AS company_name,s.csrf_token,s.token_hash,owner_u.email AS owner_email,CASE WHEN ?=0 THEN 'active' WHEN owner_sub.billing_interval IS NOT NULL THEN CASE WHEN owner_sub.status IN ('active','non_renewing') THEN 'active' ELSE COALESCE(owner_sub.status,'pending') END WHEN owner_sub.trial_ends_at>? AND owner_sub.billing_interval IS NULL THEN 'active' WHEN owner_sub.trial_ends_at IS NOT NULL THEN 'expired' ELSE 'pending' END AS subscription_status FROM sessions s JOIN users u ON u.id=s.user_id LEFT JOIN session_workspaces sw ON sw.token_hash=s.token_hash JOIN company_memberships m ON m.account_id=u.id AND m.company_id=COALESCE(sw.company_id,u.company_id) JOIN companies c ON c.id=m.company_id LEFT JOIN company_memberships owner_m ON owner_m.company_id=m.company_id AND owner_m.role='owner' AND owner_m.disabled=0 LEFT JOIN users owner_u ON owner_u.id=owner_m.account_id LEFT JOIN business_subscriptions owner_sub ON owner_sub.account_id=owner_m.account_id WHERE s.token_hash=? AND s.expires_at>? AND u.disabled=0 AND m.disabled=0''', (int(subscriptions_enforced()),utc_timestamp(),token_hash(token),int(time.time()))).fetchone()
            if not row: return None
            user=dict(row)
            user['billing_exempt']=billing_exempt_email(user.pop('owner_email',None))
            if user['billing_exempt']: user['subscription_status']='active'
            return user
        except (KeyError, cookies.CookieError, UnicodeError):
            return None

    def sign_in(self, db, user_id, company_id):
        token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        hashed=token_hash(token)
        db.execute('INSERT INTO sessions VALUES(?,?,?,?)', (hashed, user_id, csrf, int(time.time())+SESSION_SECONDS))
        db.execute('INSERT INTO session_workspaces(token_hash,company_id) VALUES(?,?)', (hashed,company_id))
        return token, csrf

    def public_session(self, db, token, csrf, company_id):
        u = db.execute('''SELECT u.id,u.name,u.email,u.role AS account_role,m.role,m.company_id,c.name AS company_name,owner_u.email AS owner_email,CASE WHEN ?=0 THEN 'active' WHEN owner_sub.billing_interval IS NOT NULL THEN CASE WHEN owner_sub.status IN ('active','non_renewing') THEN 'active' ELSE COALESCE(owner_sub.status,'pending') END WHEN owner_sub.trial_ends_at>? AND owner_sub.billing_interval IS NULL THEN 'active' WHEN owner_sub.trial_ends_at IS NOT NULL THEN 'expired' ELSE 'pending' END AS subscription_status FROM users u JOIN company_memberships m ON m.account_id=u.id JOIN companies c ON c.id=m.company_id LEFT JOIN company_memberships owner_m ON owner_m.company_id=m.company_id AND owner_m.role='owner' AND owner_m.disabled=0 LEFT JOIN users owner_u ON owner_u.id=owner_m.account_id LEFT JOIN business_subscriptions owner_sub ON owner_sub.account_id=owner_m.account_id WHERE u.id=? AND m.company_id=? AND u.disabled=0 AND m.disabled=0''', (int(subscriptions_enforced()),utc_timestamp(),token,company_id)).fetchone()
        user = dict(u)
        user['billing_exempt']=billing_exempt_email(user.pop('owner_email',None))
        if user['billing_exempt']: user['subscription_status']='active'
        user['expenses_enabled'] = expenses_enabled(db, user['company_id'])
        return {'authenticated':True,'user':user,'csrf_token':csrf}

    def require(self, user, allowed=None):
        if not user: raise APIError(401,'Authentication required')
        if allowed is not None and user['role'] not in allowed: raise APIError(403,'Forbidden')

    def csrf(self, user):
        supplied = self.headers.get('X-CSRF-Token','')
        if not supplied or not hmac.compare_digest(supplied.encode('utf-8'), user['csrf_token'].encode('ascii')):
            raise APIError(403,'Invalid CSRF token')

    def expenses_api(self, db, user, cid, path):
        """Expense tracking. Owners switch it on per business; owners and managers record and print expenses."""
        if self.command != 'GET': self.csrf(user)
        if path == '/api/settings/expenses':
            if self.command != 'PUT': raise APIError(404, 'Not found')
            self.require(user, {'owner'}); data = self.json_body()
            if not isinstance(data.get('enabled'), bool): raise APIError(400, 'Choose on or off.')
            db.execute('INSERT INTO company_settings(company_id,expenses_enabled) VALUES(?,?) ON CONFLICT(company_id) DO UPDATE SET expenses_enabled=excluded.expenses_enabled', (cid, int(data['enabled']))); db.commit()
            return self.send_data(200, {'ok': True, 'expenses_enabled': data['enabled']})
        self.require(user, {'owner', 'manager'})
        if not expenses_enabled(db, cid):
            raise APIError(403, 'Expense tracking is turned off for this business.')
        if self.command == 'GET' and path == '/api/expenses/export.csv':
            params = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
            period = params.get('period', ['month'])[0]
            content = expense_csv(db, cid, period)
            return self.send_data(200, content, 'text/csv; charset=utf-8',
                                  {'Content-Disposition': f'attachment; filename="stocbay-expenses-{period}.csv"'})
        if self.command == 'GET' and path == '/api/expenses/delete-preview':
            params = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
            period = params.get('period', [''])[0]
            return self.send_data(200, expense_delete_preview(db,cid,period))
        if self.command == 'DELETE' and path == '/api/expenses/bulk':
            params = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
            period = params.get('period', [''])[0]
            start, end, label = expense_delete_window(period)
            expected_count = integer(self.json_body(),'expected_count',0,1_000_000_000)
            db.execute('BEGIN IMMEDIATE')
            try:
                actual_count = db.execute('''SELECT COUNT(*) FROM expenses
                    WHERE company_id=? AND spent_on BETWEEN ? AND ?''', (cid,start,end)).fetchone()[0]
                if actual_count != expected_count:
                    db.rollback()
                    raise APIError(409,'The expenses changed after review. Check the range and confirm again.')
                deleted = db.execute('DELETE FROM expenses WHERE company_id=? AND spent_on BETWEEN ? AND ?',
                                     (cid,start,end)).rowcount
                db.commit()
            except Exception:
                if db.in_transaction: db.rollback()
                raise
            return self.send_data(200,{'deleted':deleted,'period':period,'label':label,'start':start,'end':end})
        if self.command == 'GET' and path == '/api/expenses':
            params = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
            return self.send_data(200, expense_report(db, cid, params.get('period', ['month'])[0]))
        if self.command == 'POST' and path == '/api/expenses':
            data = self.json_body()
            category = expense_text(data, 'category', 'Category', 40, True)
            note = expense_text(data, 'note', 'Note', 200, False)
            amount = integer(data, 'amount_cents', 1, EXPENSE_MAX_CENTS)
            spent_on = expense_date(data, datetime.now(expense_zone()).date())
            db.execute('BEGIN IMMEDIATE')
            try:
                eid = db.execute('INSERT INTO expenses(company_id,spent_on,category,note,amount_cents,created_by) VALUES(?,?,?,?,?,?)', (cid, spent_on, category, note, amount, user['id'])).lastrowid
                db.commit()
            except Exception:
                if db.in_transaction: db.rollback()
                raise
            return self.send_data(201, {'id': eid, 'spent_on': spent_on, 'category': category, 'note': note, 'amount_cents': amount})
        match = re.fullmatch(r'/api/expenses/([1-9][0-9]*)', path)
        if self.command == 'DELETE' and match:
            deleted = db.execute('DELETE FROM expenses WHERE id=? AND company_id=?', (int(match.group(1)), cid)).rowcount
            db.commit()
            if not deleted: raise APIError(404, 'Expense not found')
            return self.send_data(200, {'ok': True})
        raise APIError(404, 'Not found')

    def dispatch(self):
        path = urlsplit(self.path).path
        if self.command == 'POST' and path == '/api/paystack/webhook':
            raw=self.raw_body()
            if not verify_paystack_webhook(raw,self.headers): raise APIError(401,'Invalid webhook signature')
            try: event=json.loads(raw.decode('utf-8'))
            except (UnicodeDecodeError,ValueError): raise APIError(400,'Invalid webhook payload')
            if not isinstance(event,dict): raise APIError(400,'Invalid webhook payload')
            data=event.get('data') if isinstance(event.get('data'),dict) else {}
            plans=paystack_plans()
            with connect() as db:
                if event.get('event') == 'charge.success':
                    ref=data.get('reference')
                    pending=db.execute('SELECT account_id,plan,billing_interval FROM billing_transactions WHERE reference=?',(ref,)).fetchone() if isinstance(ref,str) else None
                    if pending:
                        customer=data.get('customer') if isinstance(data.get('customer'),dict) else {}
                        db.execute("UPDATE billing_transactions SET status='paid' WHERE reference=?",(ref,))
                        db.execute('''UPDATE business_subscriptions SET plan=?,billing_interval=?,status='active',paystack_customer_code=?,paystack_subscription_code=COALESCE(?,paystack_subscription_code),updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE account_id=?''',
                            (pending['plan'],pending['billing_interval'],customer.get('customer_code'),data.get('subscription_code'),pending['account_id']))
                    elif isinstance(data.get('subscription_code'),str):
                        db.execute("UPDATE business_subscriptions SET status='active',updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE paystack_subscription_code=?",(data['subscription_code'],))
                elif event.get('event') == 'subscription.create':
                    customer=data.get('customer') if isinstance(data.get('customer'),dict) else {}
                    plan=data.get('plan') if isinstance(data.get('plan'),dict) else {}
                    code=plan.get('plan_code')
                    selected=next(((tier,interval) for (tier,interval),plan_code in plans.items() if plan_code and code==plan_code),None)
                    email=customer.get('email')
                    account=db.execute('SELECT id FROM users WHERE email=?',(email,)).fetchone() if isinstance(email,str) else None
                    if account and selected:
                        db.execute('''UPDATE business_subscriptions SET plan=?,billing_interval=?,status='active',paystack_customer_code=?,paystack_subscription_code=?,updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE account_id=?''',
                            (stored_plan(selected[0]),selected[1],customer.get('customer_code'),data.get('subscription_code'),account['id']))
                elif event.get('event') in ('invoice.payment_failed','subscription.disable','subscription.not_renew','subscription.enable'):
                    sub=data.get('subscription') if isinstance(data.get('subscription'),dict) else {}
                    sub_code=data.get('subscription_code') or sub.get('subscription_code')
                    if isinstance(sub_code,str):
                        new_status={'invoice.payment_failed':'past_due','subscription.disable':'cancelled','subscription.not_renew':'non_renewing','subscription.enable':'active'}[event['event']]
                        db.execute("UPDATE business_subscriptions SET status=?,updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE paystack_subscription_code=?",(new_status,sub_code))
            return self.send_data(200,{'ok':True})
        if not path.startswith('/api/'):
            if self.command != 'GET':
                message = f'Route not found: {self.command} {path}' if 'import' in path.lower() else 'Not found'
                raise APIError(404,message)
            static = {
                '/': ('templates/index.html', 'text/html; charset=utf-8'),
                '/favicon.svg': ('static/favicon.svg', 'image/svg+xml'),
                '/apple-touch-icon.png': ('static/apple-touch-icon.png', 'image/png'),
                '/icon-192.png': ('static/icon-192.png', 'image/png'),
                '/icon-512.png': ('static/icon-512.png', 'image/png'),
                '/pwa.js': ('static/pwa.js', 'text/javascript; charset=utf-8'),
                '/app.js': ('static/app.js', 'text/javascript; charset=utf-8'),
                '/styles.css': ('static/styles.css', 'text/css; charset=utf-8'),
                '/sw.js': ('static/sw.js', 'text/javascript; charset=utf-8'),
                '/offline.js': ('static/offline.js', 'text/javascript; charset=utf-8'),
                '/borders.css': ('static/borders.css', 'text/css; charset=utf-8'),
                '/expenses.css': ('static/expenses.css', 'text/css; charset=utf-8'),
                '/expenses.js': ('static/expenses.js', 'text/javascript; charset=utf-8'),
                '/ui.css': ('static/ui.css', 'text/css; charset=utf-8'),
                '/ui.js': ('static/ui.js', 'text/javascript; charset=utf-8'),
                '/invoices.css': ('static/invoices.css', 'text/css; charset=utf-8'),
                '/nav.css': ('static/nav.css', 'text/css; charset=utf-8'),
                '/nav.js': ('static/nav.js', 'text/javascript; charset=utf-8'),
                '/app-theme.css': ('static/app-theme.css', 'text/css; charset=utf-8'),
                '/landing/landing.css': ('static/landing/landing.css', 'text/css; charset=utf-8'),
                '/landing/landing.js': ('static/landing/landing.js', 'text/javascript; charset=utf-8'),
                '/landing/landing-data.js': ('static/landing/landing-data.js', 'text/javascript; charset=utf-8'),
                '/manifest.webmanifest': ('static/manifest.webmanifest', 'application/manifest+json; charset=utf-8'),
                '/icon.svg': ('static/icon.svg', 'image/svg+xml'),
                '/import-templates/products-import.csv': ('static/import-templates/products-import.csv', 'text/csv; charset=utf-8'),
                '/import-templates/sales-import.csv': ('static/import-templates/sales-import.csv', 'text/csv; charset=utf-8'),
                '/import-templates/expenses-import.csv': ('static/import-templates/expenses-import.csv', 'text/csv; charset=utf-8'),
            }
            if path not in static: raise APIError(404,'Not found')
            file, mime = static[path]
            try: body = (ROOT / file).read_bytes()
            except OSError: raise APIError(404,'Not found')
            return self.send_data(200, body, mime)
        if self.command == 'GET' and path == '/api/pricing':
            options=public_plan_options()
            configured=bool(options and all(option['available'] for option in options))
            return self.send_data(200,{'options':options,'prices_configured':configured})
        with connect() as db:
            user = self.auth(db)
            if self.command == 'GET' and path == '/api/session':
                return self.send_data(200, self.public_session(db, user['id'], user['csrf_token'], user['company_id']) if user else {'authenticated':False})
            if self.command == 'POST' and path in ('/api/register','/api/login'):
                # Session-bearing requests still require CSRF, even for login/register.
                if user: self.csrf(user)
                data = self.json_body()
                if path == '/api/register':
                    if os.environ.get('REGISTRATION_ENABLED','1').lower() not in ('1','true','yes','on'): raise APIError(403,'Registration disabled')
                    company, name, email, password = field(data,'company'),field(data,'name'),email_field(data),password_field(data)
                    salt = secrets.token_hex(16); digest = pw_hash(password,salt)
                    db.execute('BEGIN IMMEDIATE')
                    try:
                        cid = db.execute('INSERT INTO companies(name) VALUES(?)',(company,)).lastrowid
                        uid = db.execute('INSERT INTO users(company_id,name,email,password_hash,salt,role) VALUES(?,?,?,?,?,?)',(cid,name,email,digest,salt,'owner')).lastrowid
                        db.execute('INSERT OR IGNORE INTO company_memberships(account_id,company_id,role) VALUES(?,?,?)',(uid,cid,'owner'))
                        trial_start=utc_timestamp(); trial_end=utc_timestamp(add_calendar_months(datetime.now(timezone.utc),3))
                        db.execute("UPDATE business_subscriptions SET plan='standard',billing_interval=NULL,status='active',trial_started_at=?,trial_ends_at=? WHERE account_id=?",(trial_start,trial_end,uid))
                        token, csrf = self.sign_in(db,uid,cid)
                        db.commit()
                    except INTEGRITY_ERRORS:
                        db.rollback(); raise APIError(409,'Account cannot be created')
                    return self.send_data(201,self.public_session(db,uid,csrf,cid),extra={'Set-Cookie':self.session_cookie(token)})
                # Throttle by both source address and email, persisted in SQLite.
                # Unknown emails and wrong passwords have identical outward behavior.
                rawemail = data.get('email'); password = data.get('password')
                email = rawemail.strip().lower() if isinstance(rawemail,str) and len(rawemail)<=254 else ''
                password = password if isinstance(password,str) and len(password)<=256 else ''
                ip = self.client_address[0]
                keys = ['ip:'+hashlib.sha256(ip.encode()).hexdigest(), 'email:'+hashlib.sha256(email.encode()).hexdigest()]
                now=int(time.time())
                db.execute('BEGIN IMMEDIATE')
                try:
                    blocked = any((r and r['blocked_until']>now) for r in (db.execute('SELECT blocked_until FROM login_attempts WHERE key=?',(k,)).fetchone() for k in keys))
                    if blocked:
                        db.rollback(); raise APIError(429,'Too many login attempts')
                    row = db.execute('SELECT id,password_hash,salt,disabled FROM users WHERE email=?',(email,)).fetchone()
                    # Constant PBKDF2 cost for unknown email.
                    actual = pw_hash(password, row['salt'] if row else '00'*16)
                    valid = bool(row and not row['disabled'] and hmac.compare_digest(actual,row['password_hash']))
                    if not valid:
                        for key in keys:
                            r=db.execute('SELECT failures,window_start FROM login_attempts WHERE key=?',(key,)).fetchone()
                            count = r['failures']+1 if r and r['window_start']>now-900 else 1
                            start = r['window_start'] if r and r['window_start']>now-900 else now
                            db.execute('INSERT OR REPLACE INTO login_attempts(key,failures,window_start,blocked_until) VALUES(?,?,?,?)',(key,count,start,now+900 if count>=5 else 0))
                        db.commit(); raise APIError(401,'Invalid email or password')
                    # Keep IP failures to avoid allowing an attacker to reset a shared throttle.
                    db.execute('DELETE FROM login_attempts WHERE key=?',(keys[1],))
                    membership=db.execute('SELECT company_id FROM company_memberships WHERE account_id=? AND disabled=0 ORDER BY CASE WHEN company_id=(SELECT company_id FROM users WHERE id=?) THEN 0 ELSE 1 END,company_id LIMIT 1',(row['id'],row['id'])).fetchone()
                    if not membership: db.rollback(); raise APIError(401,'Invalid email or password')
                    token,csrf=self.sign_in(db,row['id'],membership['company_id']); db.commit()
                except Exception:
                    if db.in_transaction: db.rollback()
                    raise
                return self.send_data(200,self.public_session(db,row['id'],csrf,membership['company_id']),extra={'Set-Cookie':self.session_cookie(token)})
            self.require(user)
            if subscriptions_enforced() and not user.get('billing_exempt') and user.get('subscription_status') != 'active' and path not in ('/api/logout','/api/account','/api/workspaces','/api/workspaces/switch','/api/billing/plans','/api/billing/checkout','/api/billing/verify','/api/billing/manage-link','/api/billing/payment-method/replace','/api/billing/payment-method/unlink'):
                raise APIError(402,'An active subscription is required to use this business')
            if user.get('billing_exempt') and path.startswith('/api/billing/'):
                raise APIError(403,'Billing is not required for this account')
            cid=user['company_id']
            if self.command in ('POST','PUT','DELETE'):
                self.csrf(user)
            # Handle spreadsheet uploads before the rest of the API routing so
            # they cannot fall through an unrelated route and return a vague 404.
            import_kind = import_kind_from_path(path)
            if self.command == 'POST' and import_kind:
                self.require(user, {'owner','manager'})
                fields, filename, content = self.import_body()
                kind = fields.get('kind','').strip().lower() if import_kind == 'auto' else import_kind
                if kind not in ('products','sales','expenses'):
                    raise APIError(400,'Choose whether to import products, sales, or expenses')
                if kind == 'expenses' and not expenses_enabled(db,cid):
                    raise APIError(403,'Expense tracking is turned off for this business.')
                action = fields.get('action')
                if action not in ('preview','commit'):
                    raise APIError(400,'Choose preview or commit for the spreadsheet import')
                deduct_stock = fields.get('deduct_stock','').lower() in ('1','true','yes','on')
                column_map = None
                if kind == 'expenses':
                    supplied_map = {key:fields.get('map_'+key,'').strip() for key in ('date','category','amount','note')}
                    if any(supplied_map.values()):
                        column_map = {**supplied_map, 'amount_mode':fields.get('map_amount_mode','currency').strip()}
                    if action == 'preview' and not column_map:
                        try:
                            headings, _ = read_spreadsheet(filename,content)
                        except SpreadsheetError as exc:
                            raise APIError(400,str(exc)) from None
                        if not {'date','category'} <= set(headings) or not ({'amount','amount_cents'} & set(headings)):
                            return self.send_data(200, {'needs_mapping':True,'columns':headings})
                prepared = prepare_import(db,cid,kind,filename,content,deduct_stock,column_map)
                digest = hashlib.sha256(content).hexdigest()
                if action == 'preview':
                    prior = (db.execute('SELECT item_count FROM expense_import_batches WHERE company_id=? AND file_hash=?',
                                        (cid,digest)).fetchone() if kind == 'expenses' else
                             db.execute('SELECT item_count FROM import_batches WHERE company_id=? AND kind=? AND file_hash=?',
                                        (cid,kind,digest)).fetchone())
                    result = {key:value for key,value in prepared.items()
                              if key not in ('rows','groups','products','skipped','cost_updates')}
                    if kind == 'products':
                        result['skipped_rows'] = prepared['skipped'][:20]
                    result.update({'duplicate_file':bool(prior),
                                   'can_import':not prepared['errors'] and not prior})
                    return self.send_data(200,result)
                if kind == 'products':
                    return self.send_data(200,commit_product_import(db,cid,user,prepared,digest))
                if kind == 'expenses':
                    return self.send_data(200,commit_expense_import(db,cid,user,prepared,digest))
                return self.send_data(200,commit_sales_import(db,cid,user,prepared,digest,deduct_stock))
            if self.command == 'POST' and path == '/api/logout':
                db.execute('DELETE FROM sessions WHERE token_hash=? AND user_id=?',(user['token_hash'],user['id']))
                return self.send_data(200,{'ok':True},extra={'Set-Cookie':self.session_cookie('',True)})
            if self.command == 'PUT' and path == '/api/account':
                data=self.json_body(); name=field(data,'name'); email=email_field(data)
                current_password=data.get('current_password')
                if not isinstance(current_password,str) or len(current_password)<6 or len(current_password)>256:
                    raise APIError(400,'Enter your current password to confirm account changes')
                account=db.execute('SELECT password_hash,salt FROM users WHERE id=?',(user['id'],)).fetchone()
                if not account or not hmac.compare_digest(pw_hash(current_password,account['salt']),account['password_hash']):
                    raise APIError(403,'Current password is incorrect')
                new_password=data.get('new_password','')
                if new_password:
                    new_password=password_field({'password':new_password})
                    new_salt=secrets.token_hex(16); new_hash=pw_hash(new_password,new_salt)
                try:
                    db.execute('UPDATE users SET name=?,email=? WHERE id=?',(name,email,user['id']))
                    if new_password:
                        db.execute('UPDATE users SET password_hash=?,salt=? WHERE id=?',(new_hash,new_salt,user['id']))
                        db.execute('DELETE FROM sessions WHERE user_id=? AND token_hash<>?',(user['id'],user['token_hash']))
                except INTEGRITY_ERRORS:
                    raise APIError(409,'That email address is already in use') from None
                return self.send_data(200,self.public_session(db,user['id'],user['csrf_token'],cid))
            if self.command == 'GET' and path == '/api/workspaces':
                rows = db.execute('''SELECT c.id,c.name,m.role FROM company_memberships m
                    JOIN companies c ON c.id=m.company_id WHERE m.account_id=? AND m.disabled=0
                    ORDER BY CASE WHEN c.id=? THEN 0 ELSE 1 END,c.name,c.id''',(user['id'],cid)).fetchall()
                sub = db.execute('SELECT plan,billing_interval,status,trial_started_at,trial_ends_at FROM business_subscriptions WHERE account_id=?',(user['id'],)).fetchone()
                public_sub=public_subscription(sub,user.get('billing_exempt',False))
                return self.send_data(200,{'workspaces':[dict(r) for r in rows], 'plan':public_sub, 'subscription_required':subscriptions_enforced() and not user.get('billing_exempt',False)})
            if self.command == 'GET' and path == '/api/billing/plans':
                if user.get('account_role')!='owner': raise APIError(403,'Only the account owner can view billing details')
                sub=db.execute('SELECT plan,billing_interval,status,trial_started_at,trial_ends_at,paystack_customer_code,paystack_subscription_code FROM business_subscriptions WHERE account_id=?',(user['id'],)).fetchone()
                configured=paystack_plans()
                catalog={}
                if any(configured.values()) and os.environ.get('PAYSTACK_SECRET_KEY','').strip():
                    try:
                        found=paystack_request('plan?perPage=100')
                        catalog={row.get('plan_code'):row for row in found if isinstance(row,dict)} if isinstance(found,list) else {}
                    except APIError:
                        catalog={}
                options=[]
                for (tier,interval),code in configured.items():
                    detail=catalog.get(code,{})
                    options.append({'plan':tier,'interval':interval,'available':bool(code and detail),
                        'amount':detail.get('amount'),'currency':detail.get('currency'),'name':detail.get('name')})
                current=public_subscription(sub,user.get('billing_exempt',False))
                current['billing_status']=sub['status'] if sub else None
                current['has_subscription']=bool(sub and sub['paystack_subscription_code'])
                current.pop('paystack_customer_code',None)
                current.pop('paystack_subscription_code',None)
                current['auto_renew']=bool(sub and sub['billing_interval'] and sub['status']=='active')
                payment_method=None
                if sub and sub['paystack_customer_code'] and not os.environ.get('PAYSTACK_SECRET_KEY','').strip():
                    payment_method={'unavailable':True}
                if sub and sub['paystack_customer_code'] and os.environ.get('PAYSTACK_SECRET_KEY','').strip():
                    try:
                        customer=paystack_request('customer/'+quote(sub['paystack_customer_code'],safe=''))
                        authorizations=customer.get('authorizations') if isinstance(customer.get('authorizations'),list) else []
                        card=next((item for item in authorizations if isinstance(item,dict) and item.get('reusable') is True and item.get('channel')=='card'),None)
                        if card:
                            payment_method={'type':'card','brand':card.get('brand') or card.get('card_type') or 'Card','last4':str(card.get('last4') or '')[-4:],
                                'exp_month':card.get('exp_month'),'exp_year':card.get('exp_year')}
                    except APIError:
                        payment_method={'unavailable':True}
                if sub and sub['paystack_subscription_code'] and os.environ.get('PAYSTACK_SECRET_KEY','').strip():
                    try:
                        remote=paystack_request('subscription/'+quote(sub['paystack_subscription_code'],safe=''))
                        if sub['status'] not in ('non_renewing','cancelled','past_due'):
                            current['auto_renew']=remote.get('status')=='active'
                        current['billing_status']=sub['status']
                        current['next_payment_date']=remote.get('next_payment_date')
                    except APIError:
                        current['auto_renew']=None
                else:
                    current['auto_renew']=False if not sub or not sub['paystack_subscription_code'] else None
                return self.send_data(200,{'current':current,'options':options,'payment_method':payment_method})
            if self.command == 'POST' and path in ('/api/billing/manage-link','/api/billing/payment-method/replace','/api/billing/payment-method/unlink'):
                if user.get('account_role')!='owner': raise APIError(403,'Only the account owner can manage billing')
                sub=db.execute('SELECT status,billing_interval,paystack_customer_code,paystack_subscription_code FROM business_subscriptions WHERE account_id=?',(user['id'],)).fetchone()
                if not sub: raise APIError(404,'Subscription not found')
                if path == '/api/billing/manage-link':
                    if not sub['paystack_subscription_code']: raise APIError(409,'There is no Paystack subscription to manage yet')
                    result=paystack_request('subscription/'+quote(sub['paystack_subscription_code'],safe='')+'/manage/link/')
                    link=result.get('link')
                    parts=urlsplit(link) if isinstance(link,str) else None
                    if not parts or parts.scheme!='https' or parts.hostname not in ('paystack.com','www.paystack.com'):
                        raise APIError(502,'Paystack did not return a valid management link')
                    return self.send_data(200,{'url':link})
                if path == '/api/billing/payment-method/replace':
                    if not sub['paystack_subscription_code']: raise APIError(409,'A Paystack subscription is required to update its payment method')
                    paystack_request('subscription/'+quote(sub['paystack_subscription_code'],safe='')+'/manage/email/',{})
                    return self.send_data(200,{'ok':True})
                data=self.json_body()
                if data.get('confirm_unlink') is not True: raise APIError(400,'Confirm that you want to unlink the saved card')
                if sub['status'] in ('active','non_renewing') and sub['billing_interval']:
                    raise APIError(409,'This card is needed by your active subscription. Turn off renewal in Paystack and wait until the paid period ends before unlinking it.')
                if not sub['paystack_customer_code']: raise APIError(404,'No saved payment method was found')
                customer=paystack_request('customer/'+quote(sub['paystack_customer_code'],safe=''))
                authorizations=customer.get('authorizations') if isinstance(customer.get('authorizations'),list) else []
                card=next((item for item in authorizations if isinstance(item,dict) and item.get('reusable') is True and item.get('channel')=='card' and isinstance(item.get('authorization_code'),str)),None)
                if not card: raise APIError(404,'No reusable card was found')
                paystack_request('customer/authorization/deactivate',{'authorization_code':card['authorization_code']})
                return self.send_data(200,{'ok':True})
            if self.command == 'POST' and path == '/api/billing/checkout':
                if user.get('account_role')!='owner': raise APIError(403,'Only the account owner can change billing')
                if not db.execute("SELECT 1 FROM company_memberships WHERE account_id=? AND role='owner' AND disabled=0 LIMIT 1",(user['id'],)).fetchone(): raise APIError(403,'Only an account that owns a business can change its subscription')
                data=self.json_body(); tier=field(data,'plan',20); interval=field(data,'interval',20)
                if tier not in ('basic','standard','premium') or interval not in ('monthly','annually'): raise APIError(400,'Invalid subscription plan')
                plan_code=paystack_plans().get((tier,interval))
                if not plan_code: raise APIError(503,'This Paystack plan is not configured')
                owned_count=db.execute("SELECT count(*) FROM company_memberships WHERE account_id=? AND role='owner' AND disabled=0",(user['id'],)).fetchone()[0]
                if tier=='basic' and owned_count!=1:
                    raise APIError(409,'Basic is for one owned business. Delete extra businesses before choosing Basic.')
                if tier=='standard' and not 2<=owned_count<=5:
                    raise APIError(409,'Standard is for two to five owned businesses. Choose Basic for one or Premium for more than five.')
                current=db.execute('SELECT plan,billing_interval,status FROM business_subscriptions WHERE account_id=?',(user['id'],)).fetchone()
                if current and current['plan']==stored_plan(tier) and current['billing_interval']==interval and current['status'] in ('active','non_renewing'): raise APIError(409,'This subscription is already active')
                if current and current['status'] in ('active','non_renewing') and current['billing_interval'] and (current['plan']!=stored_plan(tier) or current['billing_interval']!=interval):
                    raise APIError(409,'Cancel the current Paystack subscription before choosing a different plan or billing period')
                db.execute("UPDATE billing_transactions SET status='expired' WHERE account_id=? AND status='initialized' AND created_at<strftime('%Y-%m-%dT%H:%M:%fZ','now','-30 minutes')",(user['id'],))
                if db.execute("SELECT 1 FROM billing_transactions WHERE account_id=? AND status='initialized' LIMIT 1",(user['id'],)).fetchone(): raise APIError(409,'A Paystack checkout is already open. Complete it or wait 30 minutes before trying again.')
                reference=secrets.token_urlsafe(24)
                db.execute('''INSERT INTO billing_transactions(reference,account_id,plan,billing_interval,status)
                    VALUES(?,?,?,?,'initialized')''',(reference,user['id'],stored_plan(tier),interval))
                payload={'email':user['email'],'plan':plan_code,'reference':reference,
                    'metadata':{'account_id':user['id'],'plan':tier,'interval':interval}}
                base=os.environ.get('SITE_BASE_URL','').strip().rstrip('/')
                if base: payload['callback_url']=base+'/?billing=verify'
                try: result=paystack_request('transaction/initialize',payload)
                except APIError:
                    db.execute("UPDATE billing_transactions SET status='failed' WHERE reference=?",(reference,)); raise
                url=result.get('authorization_url')
                if not isinstance(url,str) or not url.startswith('https://checkout.paystack.com/'):
                    db.execute("UPDATE billing_transactions SET status='failed' WHERE reference=?",(reference,))
                    raise APIError(502,'Paystack did not return a checkout link')
                return self.send_data(200,{'authorization_url':url,'reference':reference})
            if self.command == 'POST' and path == '/api/billing/verify':
                if user.get('account_role')!='owner': raise APIError(403,'Only the account owner can verify billing')
                reference=field(self.json_body(),'reference',100)
                if not reference or len(reference)>100: raise APIError(400,'Invalid payment reference')
                pending=db.execute('SELECT plan,billing_interval,status FROM billing_transactions WHERE reference=? AND account_id=?',(reference,user['id'])).fetchone()
                if not pending: raise APIError(404,'Payment reference not found')
                payment=paystack_request('transaction/verify/'+quote(reference,safe=''))
                if payment.get('reference')!=reference or payment.get('status')!='success': raise APIError(402,'Payment is not confirmed')
                metadata=payment.get('metadata') if isinstance(payment.get('metadata'),dict) else {}
                if str(metadata.get('account_id'))!=str(user['id']) or metadata.get('plan') not in (displayed_plan(pending['plan']),pending['plan']) or metadata.get('interval')!=pending['billing_interval']:
                    raise APIError(403,'Payment details do not match this account')
                customer=payment.get('customer') if isinstance(payment.get('customer'),dict) else {}
                db.execute("UPDATE billing_transactions SET status='paid' WHERE reference=?",(reference,))
                db.execute('''UPDATE business_subscriptions SET plan=?,billing_interval=?,status='active',paystack_customer_code=?,
                    paystack_subscription_code=COALESCE(?,paystack_subscription_code),updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE account_id=?''',
                    (pending['plan'],pending['billing_interval'],customer.get('customer_code'),payment.get('subscription_code'),user['id']))
                return self.send_data(200,{'ok':True,'plan':displayed_plan(pending['plan']),'interval':pending['billing_interval']})
            if self.command == 'POST' and path == '/api/workspaces/switch':
                data=self.json_body(); target=integer(data,'company_id',1,9223372036854775807)
                member=db.execute('SELECT 1 FROM company_memberships WHERE account_id=? AND company_id=? AND disabled=0',(user['id'],target)).fetchone()
                if not member: raise APIError(404,'Workspace not found')
                csrf=secrets.token_urlsafe(32)
                db.execute('UPDATE session_workspaces SET company_id=? WHERE token_hash=?',(target,user['token_hash']))
                db.execute('UPDATE sessions SET csrf_token=? WHERE token_hash=? AND user_id=?',(csrf,user['token_hash'],user['id']))
                return self.send_data(200,self.public_session(db,user['id'],csrf,target))
            delete_match = re.fullmatch(r'/api/workspaces/([1-9][0-9]*)', path) if self.command == 'DELETE' else None
            if delete_match:
                if len(delete_match.group(1)) > 19: raise APIError(404,'Business not found')
                target=int(delete_match.group(1))
                if target > 9223372036854775807: raise APIError(404,'Business not found')
                data=self.json_body()
                if data.get('confirm_delete') is not True: raise APIError(400,'Explicit deletion confirmation is required')
                confirmation=field(data,'confirmation',200)
                db.execute('BEGIN IMMEDIATE')
                try:
                    business=db.execute('SELECT id,name FROM companies WHERE id=?',(target,)).fetchone()
                    owner=db.execute("SELECT 1 FROM company_memberships WHERE account_id=? AND company_id=? AND role='owner' AND disabled=0",(user['id'],target)).fetchone()
                    if not business or not owner: raise APIError(404,'Business not found')
                    if confirmation != business['name']: raise APIError(400,'Type the exact business name to confirm deletion')
                    owned=db.execute("SELECT count(*) FROM company_memberships WHERE account_id=? AND role='owner' AND disabled=0",(user['id'],)).fetchone()[0]
                    if owned <= 1: raise APIError(409,'Keep at least one business on this account. Add another business before deleting this one.')
                    next_workspace=db.execute('''SELECT company_id FROM company_memberships WHERE account_id=? AND company_id<>? AND disabled=0
                        ORDER BY CASE WHEN role='owner' THEN 0 ELSE 1 END,company_id LIMIT 1''',(user['id'],target)).fetchone()
                    if not next_workspace: raise APIError(409,'No remaining business is available for this account')

                    # Move or revoke every session currently scoped to the business being removed.
                    scoped=db.execute('''SELECT s.token_hash,s.user_id FROM sessions s JOIN users u ON u.id=s.user_id
                        LEFT JOIN session_workspaces sw ON sw.token_hash=s.token_hash
                        WHERE COALESCE(sw.company_id,u.company_id)=?''',(target,)).fetchall()
                    for session in scoped:
                        replacement=db.execute('''SELECT company_id FROM company_memberships WHERE account_id=? AND company_id<>? AND disabled=0
                            ORDER BY CASE WHEN role='owner' THEN 0 ELSE 1 END,company_id LIMIT 1''',(session['user_id'],target)).fetchone()
                        if replacement:
                            db.execute('''INSERT INTO session_workspaces(token_hash,company_id) VALUES(?,?)
                                ON CONFLICT(token_hash) DO UPDATE SET company_id=excluded.company_id''',(session['token_hash'],replacement['company_id']))
                            db.execute('UPDATE sessions SET csrf_token=? WHERE token_hash=?',(secrets.token_urlsafe(32),session['token_hash']))
                        else:
                            db.execute('DELETE FROM sessions WHERE token_hash=?',(session['token_hash'],))

                    # Remove legacy company-bound rows before changing account anchor companies.
                    for table in ('sale_replays','adjustment_replays','cost_events'):
                        db.execute(f'DELETE FROM {table} WHERE company_id=?',(target,))
                    for table in ('sale_replays_v2','adjustment_replays_v2','cost_events_v2'):
                        db.execute(f'DELETE FROM {table} WHERE company_id=?',(target,))
                    for table in ('weekly_report_deliveries','monthly_report_deliveries'):
                        exists=db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone()
                        if exists: db.execute(f'DELETE FROM {table} WHERE company_id=?',(target,))
                    db.execute('DELETE FROM sale_item_costs WHERE company_id=?',(target,))
                    db.execute('DELETE FROM sale_items WHERE company_id=?',(target,))
                    db.execute('DELETE FROM sales WHERE company_id=?',(target,))
                    db.execute('DELETE FROM movements WHERE company_id=?',(target,))
                    db.execute('DELETE FROM product_costs WHERE company_id=?',(target,))

                    anchored=db.execute('SELECT id FROM users WHERE company_id=?',(target,)).fetchall()
                    for account in anchored:
                        replacement=db.execute('''SELECT company_id FROM company_memberships WHERE account_id=? AND company_id<>?
                            ORDER BY disabled,CASE WHEN role='owner' THEN 0 ELSE 1 END,company_id LIMIT 1''',(account['id'],target)).fetchone()
                        if replacement:
                            db.execute('UPDATE users SET company_id=? WHERE id=?',(replacement['company_id'],account['id']))
                        else:
                            db.execute('DELETE FROM users WHERE id=?',(account['id'],))
                    db.execute('DELETE FROM products WHERE company_id=?',(target,))
                    db.execute('DELETE FROM company_memberships WHERE company_id=?',(target,))
                    db.execute('DELETE FROM session_workspaces WHERE company_id=?',(target,))
                    db.execute('DELETE FROM expenses WHERE company_id=?',(target,))
                    db.execute('DELETE FROM company_settings WHERE company_id=?',(target,))
                    db.execute('DELETE FROM companies WHERE id=?',(target,))
                    db.commit()
                except APIError:
                    db.rollback(); raise
                except INTEGRITY_ERRORS:
                    db.rollback(); raise APIError(409,'Business data could not be safely removed') from None
                except Exception:
                    db.rollback(); raise
                active_company=cid if cid != target else next_workspace['company_id']
                current_session=db.execute('SELECT csrf_token FROM sessions WHERE token_hash=? AND user_id=?',(user['token_hash'],user['id'])).fetchone()
                if not current_session: raise APIError(401,'Sign in again to continue')
                return self.send_data(200,self.public_session(db,user['id'],current_session['csrf_token'],active_company))
            if self.command == 'POST' and path == '/api/workspaces':
                if user['role'] != 'owner': raise APIError(403,'Only this business owner can add a business')
                data=self.json_body(); name=field(data,'name')
                sub=db.execute('SELECT plan,billing_interval,status,trial_started_at,trial_ends_at FROM business_subscriptions WHERE account_id=?',(user['id'],)).fetchone()
                count=db.execute("SELECT count(*) FROM company_memberships WHERE account_id=? AND role='owner' AND disabled=0",(user['id'],)).fetchone()[0]
                paid_active=bool(sub and sub['status'] in ('active','non_renewing') and sub['billing_interval'])
                trial_active=bool(sub and not sub['billing_interval'] and sub['trial_ends_at'] and sub['trial_ends_at']>utc_timestamp())
                plan_access=paid_active or trial_active or user.get('billing_exempt',False)
                if subscriptions_enforced() and not plan_access:
                    raise APIError(402,'Choose a Basic, Standard or Premium plan to add a business')
                if subscriptions_enforced() and not user.get('billing_exempt') and plan_access and sub['plan']=='basic' and count>=1:
                    raise APIError(402,'Basic includes one business. Choose Standard to add more.')
                if subscriptions_enforced() and not user.get('billing_exempt') and plan_access and sub['plan']=='standard' and count>=5:
                    raise APIError(402,'Standard includes two to five businesses. Upgrade to Premium for unlimited businesses.')
                db.execute('BEGIN IMMEDIATE')
                try:
                    target=db.execute('INSERT INTO companies(name) VALUES(?)',(name,)).lastrowid
                    db.execute('INSERT INTO company_memberships(account_id,company_id,role) VALUES(?,?,\'owner\')',(user['id'],target))
                    csrf=secrets.token_urlsafe(32)
                    db.execute('UPDATE session_workspaces SET company_id=? WHERE token_hash=?',(target,user['token_hash']))
                    db.execute('UPDATE sessions SET csrf_token=? WHERE token_hash=? AND user_id=?',(csrf,user['token_hash'],user['id']))
                    db.commit()
                except Exception:
                    db.rollback(); raise
                return self.send_data(201,self.public_session(db,user['id'],csrf,target))
            if self.command == 'POST' and path == '/api/products/delete-all':
                self.require(user,{'owner'})
                data=self.json_body()
                if data.get('confirm_delete') is not True or data.get('acknowledge') is not True:
                    raise APIError(400,'Type the business name and check the permanent-deletion acknowledgement')
                confirmation=field(data,'confirmation',200)
                expected_count=integer(data,'expected_count',0,MAX_SQLITE_INT)
                db.execute('BEGIN IMMEDIATE')
                try:
                    company=db.execute('SELECT name FROM companies WHERE id=?',(cid,)).fetchone()
                    if not company or confirmation != company['name']:
                        db.rollback()
                        raise APIError(400,'The typed business name does not match')
                    totals=db.execute('''SELECT COUNT(*) AS total,
                        SUM(CASE WHEN EXISTS(SELECT 1 FROM sale_items si
                            WHERE si.product_id=p.id AND si.company_id=p.company_id) THEN 1 ELSE 0 END) AS protected
                        FROM products p WHERE p.company_id=? AND p.archived=0''',(cid,)).fetchone()
                    total=totals['total']; protected=totals['protected'] or 0
                    if total != expected_count:
                        db.rollback()
                        raise APIError(409,'The product list changed while you were confirming. Refresh the page and try again.')
                    if protected:
                        db.rollback()
                        raise APIError(409,f'{protected} product(s) have confirmed sales and cannot be deleted. Sales history was preserved; no products were deleted.')
                    db.execute('DELETE FROM movements WHERE company_id=? AND product_id IN (SELECT id FROM products WHERE company_id=? AND archived=0)',(cid,cid))
                    db.execute('DELETE FROM products WHERE company_id=? AND archived=0',(cid,))
                    db.commit()
                except APIError:
                    if db.in_transaction: db.rollback()
                    raise
                except Exception:
                    if db.in_transaction: db.rollback()
                    raise
                return self.send_data(200,{'ok':True,'deleted':total})
            financial_access = user['role'] in {'owner', 'manager'}
            if self.command == 'GET' and path == '/api/products': return self.send_data(200,product_list(db,cid,financial_access))
            if self.command == 'GET' and path == '/api/movements':
                return self.send_data(200,[dict(r) for r in db.execute('SELECT id,name,sku,delta,quantity_after,reason,created_at FROM movements WHERE company_id=? ORDER BY id DESC LIMIT 100',(cid,))])
            if self.command == 'GET' and path == '/api/sales': return self.send_data(200,sales_list(db,cid,financial_access))
            if self.command == 'GET' and path == '/api/reports':
                self.require(user, {'owner', 'manager'})
                params = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
                if set(params) != {'period'} or len(params['period']) != 1 or params['period'][0] not in {'day','3days','week','month','year','stock'}:
                    raise APIError(400, 'Invalid period')
                import reports
                try:
                    zone = reports.ZoneInfo(os.environ.get('REPORT_TIMEZONE', 'Africa/Lagos'))
                except (reports.ZoneInfoNotFoundError, ValueError):
                    raise APIError(503, 'Reporting time zone is unavailable. Ask your administrator to check the time zone setup.')
                period = params['period'][0]
                def stock_fields(report):
                    return {
                        'inventory_units': report.inventory_units,
                        'inventory_cents': None if report.inventory_value_unknown else report.inventory_cents,
                        'low_stock': [{'name': name, 'sku': sku, 'quantity': qty, 'reorder_level': level}
                                      for name, sku, qty, level in report.low_stock],
                    }
                if period == 'stock':
                    generated_at, report = reports.inventory_snapshot(db, cid, zone)
                    if report is None:
                        raise APIError(401, 'Authentication required')
                    return self.send_data(200, {
                        'company_name': report.name, 'period': period,
                        'timezone': zone.key, 'generated_at': generated_at.isoformat(),
                        **stock_fields(report),
                    })
                window = reports.manual_window(period, zone)
                generated_at, result = reports.read_reports(db, window, company_id=cid, generated_at=window.end)
                if not result:
                    raise APIError(401, 'Authentication required')
                report = result[0]
                def ranked(items):
                    return [{'name': p.name, 'sku': p.sku, 'units': p.units, 'revenue_cents': p.revenue_cents} for p in items]
                return self.send_data(200, {
                    'company_name': report.name, 'period': period, 'label': window.label,
                    'start': window.start.isoformat(), 'end': window.end.isoformat(),
                    'timezone': zone.key, 'generated_at': generated_at.isoformat(),
                    'sales_count': report.sale_count, 'total_cents': report.sales_cents,
                    'sales_before_discount_cents': (None if report.discount_cents is None else report.sales_cents + report.discount_cents),
                    'units_sold': report.units_sold, 'average_cents': report.average_sale_cents,
                    'top_units': ranked(report.top_units), 'top_revenue': ranked(report.top_revenue),
                    **stock_fields(report),
                    **reports.report_detail(report),
                })
            if path in ('/api/settings/expenses','/api/expenses') or path.startswith('/api/expenses/'):
                return self.expenses_api(db, user, cid, path)
            if self.command == 'GET' and path == '/api/export.csv':
                output=io.StringIO(newline=''); writer=csv.writer(output)
                fields=['id','name','sku','category','price_cents','wholesale_price_cents','calculated_wholesale_price_cents','effective_wholesale_price_cents','quantity','reorder_level']
                if financial_access: fields += ['cost_price_cents','stock_value_cents']
                writer.writerow(['stock_value_at_cost_cents' if field == 'stock_value_cents' else field for field in fields])
                for p in product_list(db,cid,financial_access):
                    vals=[]
                    for v in (p[k] for k in fields):
                        if isinstance(v,str) and v.lstrip(' \t\r\n').startswith(('=','+','-','@')): v="'"+v
                        vals.append(v)
                    writer.writerow(vals)
                return self.send_data(200,output.getvalue().encode('utf-8'), 'text/csv; charset=utf-8', {'Content-Disposition':'attachment; filename="inventory.csv"'})
            if self.command == 'GET' and path == '/api/sales/export.csv':
                output=io.StringIO(newline=''); writer=csv.writer(output)
                fields=['sale_id','created_at','sale_total_cents','created_by','sale_note','item_name','item_sku','quantity','price_type','unit_price_cents','original_price_cents','reference_price_cents','discount_cents']
                if financial_access: fields += ['item_cost_cents','item_gross_profit_cents']
                writer.writerow(fields)
                for sale in sales_list(db,cid,financial_access):
                    for item in sale['items'] or [None]:
                        values=[sale['id'],sale['created_at'],sale['total_cents'],sale['created_by'],sale.get('note',''),
                                item.get('name','') if item else '',item.get('sku','') if item else '',
                                item.get('quantity','') if item else '',item.get('price_type') or '' if item else '',
                                item.get('unit_price_cents','') if item else '',item.get('original_price_cents') if item and item.get('original_price_cents') is not None else '',
                                item.get('reference_price_cents') if item and item.get('reference_price_cents') is not None else '',
                                item.get('discount_cents') if item and item.get('discount_cents') is not None else '']
                        if financial_access:
                            values += [item.get('cost_total_cents') if item and item.get('cost_total_cents') is not None else '',
                                       item.get('gross_profit_cents') if item and item.get('gross_profit_cents') is not None else '']
                        writer.writerow(["'"+v if isinstance(v,str) and v.lstrip(' \t\r\n').startswith(('=','+','-','@')) else v for v in values])
                return self.send_data(200,output.getvalue().encode('utf-8'), 'text/csv; charset=utf-8', {'Content-Disposition':'attachment; filename="sales.csv"'})
            if self.command == 'GET' and path == '/api/users':
                self.require(user,{'owner'})
                return self.send_data(200,[dict(r) for r in db.execute('''SELECT u.id,u.name,u.email,m.role FROM company_memberships m
                    JOIN users u ON u.id=m.account_id WHERE m.company_id=? AND m.disabled=0 ORDER BY u.id''',(cid,))])
            if self.command == 'POST' and path == '/api/users':
                self.require(user,{'owner'}); data=self.json_body()
                name,email=field(data,'name'),email_field(data)
                role=field(data,'role',20)
                if role not in ROLES-{'owner'}: raise APIError(400,'Invalid role')
                account=db.execute('SELECT id FROM users WHERE email=?',(email,)).fetchone()
                if account:
                    uid=account['id']
                    if db.execute('SELECT 1 FROM company_memberships WHERE account_id=? AND company_id=?',(uid,cid)).fetchone(): raise APIError(409,'Account already belongs to this workspace')
                else:
                    password=password_field(data); salt=secrets.token_hex(16); digest=pw_hash(password,salt)
                    try: uid=db.execute('INSERT INTO users(company_id,name,email,password_hash,salt,role) VALUES(?,?,?,?,?,?)',(cid,name,email,digest,salt,role)).lastrowid
                    except INTEGRITY_ERRORS: raise APIError(409,'Account cannot be created')
                db.execute('INSERT OR IGNORE INTO company_memberships(account_id,company_id,role) VALUES(?,?,?)',(uid,cid,role))
                return self.send_data(201,{'id':uid,'name':name,'email':email,'role':role,'existing_account':bool(account)})
            match=re.fullmatch(r'/api/users/([1-9][0-9]*)/(role|disable)',path)
            if self.command == 'POST' and match:
                self.require(user,{'owner'}); action=match.group(2)
                if len(match.group(1)) > 19: raise APIError(404,'Not found')
                uid=int(match.group(1))
                if uid > 9223372036854775807: raise APIError(404,'Not found')
                data=self.json_body() if action=='role' else {}; role=field(data,'role',20) if action=='role' else None
                if role is not None and role not in ROLES-{'owner'}: raise APIError(400,'Invalid role')
                db.execute('BEGIN IMMEDIATE')
                target=db.execute('SELECT role FROM company_memberships WHERE account_id=? AND company_id=? AND disabled=0',(uid,cid)).fetchone()
                if not target: db.rollback(); raise APIError(404,'Not found')
                if target['role']=='owner': db.rollback(); raise APIError(403,'Cannot modify owner')
                if action=='role': db.execute('UPDATE company_memberships SET role=? WHERE account_id=? AND company_id=?',(role,uid,cid))
                else:
                    db.execute('UPDATE company_memberships SET disabled=1 WHERE account_id=? AND company_id=?',(uid,cid))
                    db.execute('''DELETE FROM sessions WHERE user_id=? AND token_hash IN
                        (SELECT token_hash FROM session_workspaces WHERE company_id=?)''',(uid,cid))
                db.commit(); return self.send_data(200,{'ok':True})
            if self.command == 'POST' and path == '/api/products':
                self.require(user,{'owner','manager'}); data=self.json_body(); name,sku,category,price,reorder,qty=product_fields(data,True)
                wholesale = wholesale_price_field(data)
                validate_wholesale_price(wholesale,price)
                purchase_cost = integer(data,'purchase_cost_cents',0,MAX_SQLITE_INT) if 'purchase_cost_cents' in data else None
                initial_value = checked_cost(qty * purchase_cost) if purchase_cost is not None else (0 if qty == 0 else None)
                db.execute('BEGIN IMMEDIATE')
                try:
                    pid=db.execute('INSERT INTO products(company_id,name,sku,category,price_cents,cost_price_cents,wholesale_price_cents,quantity,reorder_level) VALUES(?,?,?,?,?,?,?,?,?)',(cid,name,sku,category,price,purchase_cost,wholesale,qty,reorder)).lastrowid
                    save_stock_value(db,cid,pid,initial_value)
                    if qty: db.execute('INSERT INTO movements(company_id,product_id,name,sku,delta,quantity_after,reason) VALUES(?,?,?,?,?,?,?)',(cid,pid,name,sku,qty,qty,'Initial stock'))
                    db.commit()
                except INTEGRITY_ERRORS:
                    db.rollback(); raise APIError(409,'SKU already exists')
                return self.send_data(201,product_one(db,cid,pid))
            match=re.fullmatch(r'/api/products/([1-9][0-9]*)(/adjust|/set-cost)?',path)
            if match:
                action=match.group(2); adjust=action == '/adjust'
                if len(match.group(1)) > 19: raise APIError(404,'Not found')
                pid=int(match.group(1))
                if pid > 9223372036854775807: raise APIError(404,'Not found')
                if self.command == 'GET' and action is None:
                    product = product_one(db,cid,pid)
                    if not product: raise APIError(404,'Not found')
                    return self.send_data(200, product)
                self.require(user,{'owner','manager'})
                if self.command=='PUT' and action is None:
                    data=self.json_body(); name,sku,category,price,reorder=product_fields(data,False)
                    wholesale = wholesale_price_field(data) if 'wholesale_price_cents' in data else None
                    if 'wholesale_price_cents' in data:
                        validate_wholesale_price(wholesale,price)
                    else:
                        existing=db.execute('SELECT wholesale_price_cents FROM products WHERE id=? AND company_id=? AND archived=0',(pid,cid)).fetchone()
                        if existing: validate_wholesale_price(existing['wholesale_price_cents'],price)
                    try: cur=db.execute('UPDATE products SET name=?,sku=?,category=?,price_cents=COALESCE(?,price_cents),price_known=?,wholesale_price_cents=CASE WHEN ? THEN ? ELSE wholesale_price_cents END,reorder_level=? WHERE id=? AND company_id=? AND archived=0',(name,sku,category,price,int(price is not None),'wholesale_price_cents' in data,wholesale,reorder,pid,cid))
                    except INTEGRITY_ERRORS: raise APIError(409,'SKU already exists')
                    if not cur.rowcount: raise APIError(404,'Not found')
                    return self.send_data(200,product_one(db,cid,pid))
                if self.command=='POST' and action == '/set-cost':
                    data=self.json_body()
                    unit_cost=integer(data,'purchase_cost_cents',0,MAX_SQLITE_INT)
                    db.execute('BEGIN IMMEDIATE')
                    p=db.execute('SELECT quantity FROM products WHERE id=? AND company_id=? AND archived=0',(pid,cid)).fetchone()
                    if not p: raise APIError(404,'Not found')
                    prior=stock_value(db,cid,pid,p['quantity'])
                    value=checked_cost(p['quantity']*unit_cost)
                    save_stock_value(db,cid,pid,value)
                    db.execute('UPDATE products SET cost_price_cents=? WHERE id=? AND company_id=?',(unit_cost,pid,cid))
                    db.execute('INSERT INTO cost_events_v2(company_id,product_id,prior_value_cents,new_value_cents,actor_id) VALUES(?,?,?,?,?)',(cid,pid,prior,value,user['id']))
                    product=product_one(db,cid,pid)
                    db.commit()
                    return self.send_data(200,product)
                if self.command=='POST' and adjust:
                    data=self.json_body()
                    adjustment_id = None
                    if 'client_adjustment_id' in data:
                        if (self.headers.get_all('X-Sync-Company') != [str(cid)] or
                                self.headers.get_all('X-Sync-User') != [str(user['id'])]):
                            raise APIError(403, 'Sync identity does not match session')
                        raw_id = data['client_adjustment_id']
                        try:
                            adjustment_id = str(UUID(raw_id)) if isinstance(raw_id, str) and len(raw_id) == 36 else None
                        except ValueError:
                            raise APIError(400, 'Invalid client_adjustment_id')
                        if adjustment_id is None or adjustment_id != raw_id.lower():
                            raise APIError(400, 'Invalid client_adjustment_id')
                    delta=integer(data,'delta',1 if adjustment_id is not None else -1_000_000_000,1_000_000_000)
                    reason=field(data,'reason',500)
                    has_purchase_cost='purchase_cost_cents' in data and data['purchase_cost_cents'] is not None
                    purchase_cost=integer(data,'purchase_cost_cents',0,MAX_SQLITE_INT) if has_purchase_cost else None
                    if has_purchase_cost and delta <= 0: raise APIError(400,'Purchase cost requires positive restock')
                    if not delta: raise APIError(400,'Delta must not be zero')
                    if adjustment_id is not None:
                        canonical=json.dumps([pid,delta,reason] + ([purchase_cost] if has_purchase_cost else []) + ([{'product_token': data['product_token']}] if 'product_token' in data else []),ensure_ascii=True,separators=(',',':'))
                        request_hash=hashlib.sha256(canonical.encode('ascii')).hexdigest()
                        replay_key=(cid,user['id'],adjustment_id)
                    # Serialize replay lookup, stock movement and replay record across processes.
                    db.execute('BEGIN IMMEDIATE')
                    if adjustment_id is not None:
                        prior=db.execute('''SELECT request_hash,product_id,quantity_after FROM adjustment_replays_v2
                            WHERE company_id=? AND user_id=? AND client_adjustment_id=?''',replay_key).fetchone()
                        if prior is not None:
                            if prior['request_hash'] != request_hash:
                                raise APIError(409,'client_adjustment_id already used for a different adjustment')
                            db.commit()
                            return self.send_data(200,{'id':prior['product_id'],'quantity':prior['quantity_after'],'replayed':True})
                    if adjustment_id is not None:
                        verify_product_token(db,cid,pid,data.get('product_token'))
                    p=db.execute('SELECT name,sku,quantity,cost_price_cents FROM products WHERE id=? AND company_id=? AND archived=0',(pid,cid)).fetchone()
                    if not p: db.rollback(); raise APIError(404,'Not found')
                    qty=p['quantity']+delta
                    if qty<0 or qty>1_000_000_000: db.rollback(); raise APIError(409,'Invalid stock quantity')
                    old_value=stock_value(db,cid,pid,p['quantity'])
                    if qty == 0:
                        new_value=0
                    elif delta > 0:
                        effective_cost=purchase_cost if has_purchase_cost else p['cost_price_cents']
                        new_value=checked_cost(old_value + delta*effective_cost) if old_value is not None and effective_cost is not None else None
                    else:
                        new_value=old_value - round_ratio(old_value * (-delta),p['quantity']) if old_value is not None else None
                    save_stock_value(db,cid,pid,new_value)
                    if has_purchase_cost:
                        db.execute('UPDATE products SET cost_price_cents=? WHERE id=? AND company_id=?',(purchase_cost,pid,cid))
                    db.execute('UPDATE products SET quantity=? WHERE id=? AND company_id=?',(qty,pid,cid))
                    db.execute('INSERT INTO movements(company_id,product_id,name,sku,delta,quantity_after,reason) VALUES(?,?,?,?,?,?,?)',(cid,pid,p['name'],p['sku'],delta,qty,reason))
                    response={'id':pid,'quantity':qty}
                    if adjustment_id is not None:
                        db.execute('''INSERT INTO adjustment_replays_v2
                            (company_id,user_id,client_adjustment_id,request_hash,product_id,quantity_after)
                            VALUES(?,?,?,?,?,?)''',(*replay_key,request_hash,pid,qty))
                        response['replayed']=False
                    db.commit(); return self.send_data(200,response)
                if self.command=='DELETE' and action is None:
                    db.execute('BEGIN IMMEDIATE')
                    p=db.execute('SELECT id FROM products WHERE id=? AND company_id=? AND archived=0',(pid,cid)).fetchone()
                    if not p: db.rollback(); raise APIError(404,'Not found')
                    has_sales=bool(db.execute('SELECT 1 FROM sale_items WHERE product_id=? AND company_id=? LIMIT 1',(pid,cid)).fetchone())
                    data=self.json_body()
                    if has_sales and data.get('confirm_sales') is not True:
                        db.rollback(); raise APIError(409,'This product has confirmed sales. Confirm deletion from the catalog to retain its sales history.')
                    if has_sales:
                        db.execute('UPDATE products SET archived=1 WHERE id=? AND company_id=?',(pid,cid)); db.commit()
                        return self.send_data(200,{'ok':True,'archived':True,'sales_preserved':True})
                    db.execute('DELETE FROM movements WHERE product_id=? AND company_id=?',(pid,cid))
                    db.execute('DELETE FROM products WHERE id=? AND company_id=?',(pid,cid)); db.commit()
                    return self.send_data(200,{'ok':True})
            if self.command=='POST' and path=='/api/sales':
                self.require(user,{'owner','manager','staff'}); data=self.json_body()
                client_sale_id = None
                if 'client_sale_id' in data:
                    if (self.headers.get_all('X-Sync-Company') != [str(cid)] or
                            self.headers.get_all('X-Sync-User') != [str(user['id'])]):
                        raise APIError(403, 'Sync identity does not match session')
                    raw_id = data['client_sale_id']
                    try:
                        client_sale_id = str(UUID(raw_id)) if isinstance(raw_id, str) and len(raw_id) == 36 else None
                    except ValueError:
                        raise APIError(400, 'Invalid client_sale_id')
                    if client_sale_id is None or client_sale_id != raw_id.lower():
                        raise APIError(400, 'Invalid client_sale_id')
                items=data.get('items'); note=field(data,'note',500,False)
                if not isinstance(items,list) or not 1<=len(items)<=100: raise APIError(400,'Invalid items')
                requested=[]; tokens={}; seen=set()
                for item in items:
                    if not isinstance(item,dict): raise APIError(400,'Invalid item')
                    pid=integer(item,'product_id',1,9223372036854775807); qty=integer(item,'quantity',1,1_000_000_000)
                    if pid in seen: raise APIError(400,'Duplicate product')
                    price_type=item.get('price_type','retail')
                    if price_type not in ('retail','wholesale'): raise APIError(400,'Invalid price_type')
                    sold_price = integer(item,'unit_price_cents',0,1_000_000_000) if 'unit_price_cents' in item else None
                    seen.add(pid); requested.append((pid,qty,price_type,sold_price))
                    if 'product_token' in item: tokens[pid] = item['product_token']
                if client_sale_id is not None:
                    # Keep old queued sales replay-compatible; new custom prices
                    # are included so a reused client ID cannot change its sale.
                    legacy_requested=[(pid,qty,price_type) for pid,qty,price_type,_sold_price in requested]
                    if all(sold_price is None for _pid,_qty,_price_type,sold_price in requested):
                        canonical_items = ([(pid,qty, {'product_token': tokens[pid]} if pid in tokens else {'missing_product_token': True}) if price_type=='retail' else (pid,qty,price_type, {'product_token': tokens[pid]} if pid in tokens else {'missing_product_token': True}) for pid,qty,price_type in sorted(legacy_requested)] if tokens else [(pid,qty) if price_type=='retail' else (pid,qty,price_type) for pid,qty,price_type in sorted(legacy_requested)])
                    else:
                        canonical_items=[(pid,qty,price_type,sold_price,{'product_token':tokens[pid]} if pid in tokens else {'missing_product_token':True}) for pid,qty,price_type,sold_price in sorted(requested)]
                    canonical = json.dumps([canonical_items, note], ensure_ascii=True, separators=(',', ':'))
                    request_hash = hashlib.sha256(canonical.encode('ascii')).hexdigest()
                    replay_key = (cid, user['id'], client_sale_id)
                # Serialize the replay lookup with the sale and stock writes, including across processes.
                db.execute('BEGIN IMMEDIATE')
                if client_sale_id is not None:
                    prior = db.execute('''SELECT s.id, s.total_cents, r.request_hash
                        FROM sale_replays_v2 r JOIN sales s ON s.id=r.sale_id AND s.company_id=r.company_id
                        WHERE r.company_id=? AND r.user_id=? AND r.client_sale_id=?''', replay_key).fetchone()
                    if prior is not None:
                        if prior['request_hash'] != request_hash:
                            raise APIError(409, 'client_sale_id already used for a different sale')
                        db.commit()
                        return self.send_data(200, {'id': prior['id'], 'total_cents': prior['total_cents'], 'replayed': True})
                if client_sale_id is not None:
                    for pid,qty,_price_type,_sold_price in requested:
                        verify_product_token(db,cid,pid,tokens.get(pid))
                stock=[]; total=0
                for pid,qty,price_type,sold_price in requested:
                    p=db.execute('''SELECT p.id,p.name,p.sku,p.quantity,CASE WHEN p.price_known=1 THEN p.price_cents ELSE NULL END AS price_cents,p.cost_price_cents,p.wholesale_price_cents,c.stock_value_cents
                        FROM products p LEFT JOIN product_costs c ON c.company_id=p.company_id AND c.product_id=p.id
                        WHERE p.id=? AND p.company_id=? AND p.archived=0''',(pid,cid)).fetchone()
                    if not p: db.rollback(); raise APIError(404,'Product not found')
                    if p['price_cents'] is None: db.rollback(); raise APIError(409,'This product has no selling price yet. Edit the product before recording a sale.')
                    if p['quantity']<qty: db.rollback(); raise APIError(409,f"Only {p['quantity']} in stock. Restock before selling more.")
                    unit_price=p['price_cents']
                    if price_type=='wholesale':
                        unit_price=p['wholesale_price_cents'] if p['wholesale_price_cents'] is not None and p['wholesale_price_cents'] < p['price_cents'] else None
                        if unit_price is None and p['price_cents'] is not None and p['cost_price_cents'] is not None:
                            if p['cost_price_cents'] < p['price_cents']:
                                unit_price=(p['cost_price_cents']+p['price_cents'])//2
                        if unit_price is None or unit_price >= p['price_cents']: db.rollback(); raise APIError(409,'Wholesale price must be lower than the selling price. Check the cost price or enter a lower wholesale price.')
                    reference_price=unit_price
                    if sold_price is not None:
                        if sold_price > unit_price:
                            db.rollback(); raise APIError(400,'Sold price cannot be higher than the selected retail or wholesale price.')
                        if sold_price < unit_price and not note:
                            db.rollback(); raise APIError(400,'Add a note explaining the discount before saving this sale.')
                        unit_price=sold_price
                    total+=unit_price*qty
                    if total>9223372036854775807: db.rollback(); raise APIError(400,'Sale total too large')
                    discount=(reference_price-unit_price)*qty
                    stock.append((p,qty,unit_price,p['price_cents'],reference_price,price_type,discount))
                sid=db.execute('INSERT INTO sales(company_id,total_cents,created_by,note) VALUES(?,?,?,?)',(cid,total,user['name'],note)).lastrowid
                for p,qty,unit_price,original_price,reference_price,price_type,discount in stock:
                    after=p['quantity']-qty
                    value=stock_value(db,cid,p['id'],p['quantity'])
                    cost=round_ratio(value*qty,p['quantity']) if value is not None else None
                    save_stock_value(db,cid,p['id'], 0 if after == 0 else (value-cost if cost is not None else None))
                    db.execute('UPDATE products SET quantity=? WHERE id=? AND company_id=?',(after,p['id'],cid))
                    item_id=db.execute('INSERT INTO sale_items(company_id,sale_id,product_id,name,sku,quantity,unit_price_cents,original_price_cents,reference_price_cents,price_type,discount_cents) VALUES(?,?,?,?,?,?,?,?,?,?,?)',(cid,sid,p['id'],p['name'],p['sku'],qty,unit_price,original_price,reference_price,price_type,discount)).lastrowid
                    db.execute('INSERT INTO sale_item_costs(company_id,sale_item_id,cost_total_cents) VALUES(?,?,?)',(cid,item_id,cost))
                    db.execute('INSERT INTO movements(company_id,product_id,name,sku,delta,quantity_after,reason) VALUES(?,?,?,?,?,?,?)',(cid,p['id'],p['name'],p['sku'],-qty,after,'Sale #'+str(sid)))
                response = {'id': sid, 'total_cents': total}
                if client_sale_id is not None:
                    db.execute('INSERT INTO sale_replays_v2(company_id,user_id,client_sale_id,request_hash,sale_id) VALUES(?,?,?,?,?)',
                               (*replay_key, request_hash, sid))
                    response['replayed'] = False
                db.commit()
                return self.send_data(201, response)
            if self.command == 'POST' and path.startswith('/api/') and 'import' in path.lower():
                raise APIError(404,f'Spreadsheet import endpoint not found: {path}')
            raise APIError(404,'Not found')

    def send_error(self, code, message=None, explain=None):
        self.send_data(code, {'error': 'Request error'})

    def handle_request(self):
        try: self.dispatch()
        except APIError as exc: self.send_data(exc.status,{'error':exc.message})
        except (BrokenPipeError, ConnectionResetError): pass
        except Exception:
            self.send_data(500,{'error':'Internal server error'})
    do_GET=handle_request
    do_POST=handle_request
    do_PUT=handle_request
    do_DELETE=handle_request
    do_PATCH=handle_request
    do_OPTIONS=handle_request

def main():
    init_db()
    server=ThreadingHTTPServer((os.environ.get('HOST','127.0.0.1'),int(os.environ.get('PORT','8000'))),Handler)
    try: server.serve_forever()
    except KeyboardInterrupt: pass
    finally: server.server_close()

if __name__ == '__main__': main()
