"""Generate and deliver Stocbay weekly and monthly reports (Python 3.9+, stdlib).

Run `python3 reports.py`, or add `--week-start YYYY-MM-DD` to recover a
completed week starting on a Monday. `--period monthly` reports the last completed
local month; `--month-start YYYY-MM-01` selects an earlier completed month.
`--dry-run` renders each eligible
company's report once to stdout without SMTP, recipient addresses, or delivery
state changes. Preview output is confidential; do not redirect it to job logs.

INVENTORY_DB: same path as the app (default: inventory.db beside this file).
REPORT_TIMEZONE: IANA name (default: Africa/Lagos). Install system zoneinfo
  data (or the optional tzdata package where the OS lacks it, e.g. Windows).
REPORT_CURRENCY: optional uppercase three-letter currency code, display only.
  Set only if all companies use that currency; the job never converts amounts.
REPORT_SMTP_HOST, REPORT_SMTP_PORT, REPORT_SMTP_USERNAME, REPORT_SMTP_PASSWORD,
REPORT_FROM_EMAIL: all required for a live run. Use a verified sender address.
REPORT_SMTP_TLS: `starttls` (default; e.g. port 587) or `ssl` (e.g. port 465).
  With Postmark, use the SMTP credentials for a transactional message stream.

Cron example (UTC scheduler; 07:00 Monday in Lagos):
    0 6 * * 1 /srv/stocbay/weekly-report.sh
The wrapper should load/export the configuration from a protected file and
exec `/usr/bin/python3 /srv/stocbay/reports.py`. For other time zones,
schedule the job after local Monday midnight. Retry nonzero exits; use the
same `--week-start` explicitly if retrying after another week has elapsed.

Delivery is at-least-once on retry, not exactly-once: if SMTP accepted a message
but the job lost the acknowledgement or died before recording it, replay can
send a duplicate. An acknowledged, recorded delivery is skipped, keyed by
company, reporting period, local period start, and user ID. Weekly delivery
state remains in the original table. Keep the reporting timezone stable
across retries. Run on the SQLite host against the same canonical DB path on
local storage. A sibling `.weekly-report.lock` file is OS-locked for the job;
do not delete/replace it while a job may be running. Process exit releases the
lock, so unfinished claims are safe to retry without a lease expiring mid-send.
"""

import argparse
from contextlib import closing, contextmanager, suppress
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from email.errors import MessageError
from email.headerregistry import Address
from email.message import EmailMessage
import errno
import os
from pathlib import Path
import re
import smtplib
import sqlite3
import ssl
import sys
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import env_config  # Load the shared .env before reading report or database settings.
from database import PostgresConnection


DEFAULT_DB = Path(__file__).resolve().with_name('inventory.db')
TOP_LIMIT = 5
DELIVERY_SCHEMA = '''
CREATE TABLE IF NOT EXISTS weekly_report_deliveries (
    company_id INTEGER NOT NULL,
    week_start TEXT NOT NULL,
    user_id INTEGER NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('sending', 'failed', 'sent')),
    attempts INTEGER NOT NULL,
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    PRIMARY KEY (company_id, week_start, user_id)
)
'''


MONTHLY_DELIVERY_SCHEMA = '''
CREATE TABLE IF NOT EXISTS monthly_report_deliveries (
    company_id INTEGER NOT NULL,
    month_start TEXT NOT NULL,
    user_id INTEGER NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('sending', 'failed', 'sent')),
    attempts INTEGER NOT NULL,
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    PRIMARY KEY (company_id, month_start, user_id)
)
'''


class ConfigurationError(ValueError):
    """An error safe to show without printing the setting's value."""


class JobLocked(Exception):
    """Another report process holds the lock."""


@dataclass(frozen=True)
class Week:
    start: date
    end: date
    zone: ZoneInfo

    def utc_bounds(self):
        # The app stores UTC ISO timestamps ending in Z, with optional fractions.
        # Both boundaries fall on exact seconds; compare just the UTC second.
        def second(day):
            return datetime.combine(day, time.min, self.zone).astimezone(
                timezone.utc).replace(tzinfo=None).isoformat(timespec='seconds')
        return second(self.start), second(self.end)


def report_week(zone, requested=None, now=None):
    today = (datetime.now(timezone.utc) if now is None else now).astimezone(zone).date()
    monday = today - timedelta(days=today.weekday())
    if requested is None:
        start = monday - timedelta(days=7)
    else:
        try:
            if not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', requested):
                raise ValueError
            start = date.fromisoformat(requested)
        except ValueError:
            raise ConfigurationError('--week-start must be YYYY-MM-DD.') from None
        if start.weekday() != 0 or start >= monday:
            raise ConfigurationError('--week-start must be the Monday of a completed week.')
    return Week(start, start + timedelta(days=7), zone)


@dataclass(frozen=True)
class Month(Week):
    pass


def report_month(zone, requested=None, now=None):
    today = (datetime.now(timezone.utc) if now is None else now).astimezone(zone).date()
    this_month = today.replace(day=1)
    if requested is None:
        start = (this_month - timedelta(days=1)).replace(day=1)
    else:
        try:
            if not re.fullmatch(r'[0-9]{4}-[0-9]{2}-01', requested):
                raise ValueError
            start = date.fromisoformat(requested)
        except (TypeError, ValueError):
            raise ConfigurationError('--month-start must be YYYY-MM-01.') from None
        if start >= this_month:
            raise ConfigurationError('--month-start must be the first day of a completed month.')
    end = date(start.year + (start.month == 12), 1 if start.month == 12 else start.month + 1, 1)
    return Month(start, end, zone)


@dataclass(frozen=True)
class ManualWindow:
    start: datetime
    end: datetime
    zone: ZoneInfo
    label: str

    def utc_bounds(self):
        # End is inclusive to the microsecond shown in the API.
        return (self.start.astimezone(timezone.utc).replace(tzinfo=None).isoformat(timespec='microseconds'),
                (self.end.astimezone(timezone.utc) + timedelta(microseconds=1)).replace(tzinfo=None).isoformat(timespec='microseconds'))


def manual_window(period, zone, now=None):
    now = (datetime.now(timezone.utc) if now is None else now).astimezone(zone)
    today = now.date()
    if period == 'day':
        start, label = today, 'Today as of now'
    elif period == '3days':
        start, label = today - timedelta(days=2), 'Last 3 calendar days as of now'
    elif period == 'week':
        start, label = today - timedelta(days=today.weekday()), 'This week as of now'
    elif period == 'month':
        start, label = today.replace(day=1), 'This month as of now'
    elif period == 'year':
        start, label = today.replace(month=1, day=1), 'This year as of now'
    else:
        raise ValueError('Invalid period')
    return ManualWindow(datetime.combine(start, time.min, zone), now, zone, label)


@contextmanager
def report_lock(db_path):
    lock_path = db_path.with_name(db_path.name + '.weekly-report.lock')
    # Keep the same inode for every invocation; closing releases the OS lock.
    with lock_path.open('ab') as lock:
        try:
            if os.name == 'nt':
                import msvcrt
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            if exc.errno in (errno.EACCES, errno.EAGAIN):
                raise JobLocked from None
            raise
        yield


@dataclass
class RankedProduct:
    name: str
    sku: str
    units: int = 0
    revenue_cents: int = 0
    known_cost_cents: int = 0
    unknown_cost_units: int = 0
    discount_cents: int = 0
    unknown_discount_units: int = 0

    @property
    def cost_total_cents(self):
        return None if self.unknown_cost_units else self.known_cost_cents

    @property
    def gross_profit_cents(self):
        return None if self.unknown_cost_units else self.revenue_cents - self.known_cost_cents


@dataclass
class CompanyReport:
    company_id: int
    name: str
    recipients: list = field(default_factory=list, repr=False)
    sales_cents: int = 0
    sale_count: int = 0
    units_sold: int = 0
    top_units: list = field(default_factory=list)
    top_revenue: list = field(default_factory=list)
    product_summary: list = field(default_factory=list)
    known_cost_cents: int = 0
    unknown_cost_units: int = 0
    cost_records_available: bool = True
    inventory_units: int = 0
    inventory_cents: int = 0
    inventory_value_unknown: bool = False
    low_stock: list = field(default_factory=list)
    known_discount_cents: int = 0
    unknown_discount_units: int = 0

    @property
    def discount_cents(self):
        return None if self.unknown_discount_units else self.known_discount_cents

    @property
    def total_cost_cents(self):
        return None if self.unknown_cost_units else self.known_cost_cents

    @property
    def gross_profit_cents(self):
        if self.unknown_cost_units:
            return None
        return sum(p.revenue_cents for p in self.product_summary) - self.known_cost_cents

    @property
    def average_sale_cents(self):
        if not self.sale_count:
            return 0
        whole, remainder = divmod(abs(self.sales_cents), self.sale_count)
        rounded = whole + (2 * remainder >= self.sale_count)
        return -rounded if self.sales_cents < 0 else rounded


def report_detail(report):
    """Return the additive grouped-cost API fields, preserving unknown values."""
    return {
        'product_summary': [
            {'name': p.name, 'sku': p.sku, 'units': p.units,
             'revenue_cents': p.revenue_cents, 'cost_total_cents': p.cost_total_cents,
             'gross_profit_cents': p.gross_profit_cents,
             'unknown_cost_units': p.unknown_cost_units,
             'discount_cents': None if p.unknown_discount_units else p.discount_cents,
             'unknown_discount_units': p.unknown_discount_units}
            for p in report.product_summary
        ],
        'total_cost_cents': report.total_cost_cents,
        'gross_profit_cents': report.gross_profit_cents,
        'unknown_cost_units': report.unknown_cost_units,
        'discount_cents': report.discount_cents,
        'unknown_discount_units': report.unknown_discount_units,
    }


def report_columns(db, table):
    # Only fixed, internal table names are passed by callers.
    if isinstance(db, PostgresConnection):
        return {row[0] for row in db.execute(
            'SELECT column_name FROM information_schema.columns '
            'WHERE table_schema=current_schema() AND table_name=?', (table,))}
    return {row[1] for row in db.execute(f'PRAGMA table_info({table})')}


def begin_report(db):
    db.execute('BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY'
               if isinstance(db, PostgresConnection) else 'BEGIN')


def read_stock(db, report, columns):
    archive_filter = 'AND archived=0' if 'archived' in columns else ''
    price = 'CASE WHEN price_known=1 THEN price_cents ELSE NULL END' if 'price_known' in columns else 'price_cents'
    for prod, sku, units, unit_price, level in db.execute(f"""
        SELECT name, sku, quantity, {price}, reorder_level
        FROM products WHERE company_id=? {archive_filter} ORDER BY quantity, sku, id
    """, (report.company_id,)):
        report.inventory_units += units
        if units and unit_price is None:
            report.inventory_value_unknown = True
        elif unit_price is not None:
            report.inventory_cents += unit_price * units
        if units <= level:
            report.low_stock.append((prod, sku, units, level))


def inventory_snapshot(db, company_id, zone):
    """Current active inventory, without querying sales history."""
    begin_report(db)
    with db:
        company = db.execute('SELECT id, name FROM companies WHERE id=?', (company_id,)).fetchone()
        if company is None:
            return None, None
        generated_at = datetime.now(zone)
        report = CompanyReport(*company)
        read_stock(db, report, report_columns(db, 'products'))
        return generated_at, report


def read_reports(db, week, company_id=None, generated_at=None):
    start, end = week.utc_bounds()
    # Normalize the UTC timestamps to six fractional digits for precise lexical
    # comparisons. Stored sales timestamps are UTC ISO strings ending in Z.
    if len(start) == 19:
        start += '.000000'
        end += '.000000'
    stamp = "substr(s.created_at,1,19) || '.' || substr(CASE WHEN substr(s.created_at,20,1)='.' THEN rtrim(substr(s.created_at,21),'Z') ELSE '' END || '000000',1,6)"
    reports = []
    company_id_filter = company_id is not None
    begin_report(db)
    with db:
        # Read all report figures from one database snapshot.
        companies = db.execute('SELECT id, name FROM companies WHERE id=? ORDER BY id', (company_id,)).fetchall() if company_id is not None else db.execute('SELECT id, name FROM companies ORDER BY id').fetchall()
        generated_at = generated_at if generated_at is not None else datetime.now(week.zone)
        # Old read-only databases may not yet have the cost migration. Do not
        # modify them, and never treat absent cost records as zero.
        costs_available = bool(db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", ('sale_item_costs',)
        ).fetchone())
        cost_join = ("LEFT JOIN sale_item_costs AS c ON c.sale_item_id=i.id AND c.company_id=i.company_id"
                     if costs_available else "")
        cost_column = 'c.cost_total_cents' if costs_available else 'NULL'
        item_columns = report_columns(db, 'sale_items')
        stock_columns = report_columns(db, 'products')
        discount_column = 'i.discount_cents' if 'discount_cents' in item_columns else 'NULL'
        for company_id, name in companies:
            recipients = [] if company_id_filter else db.execute('''
                SELECT u.id, u.email FROM company_memberships AS m
                JOIN users AS u ON u.id=m.account_id
                WHERE m.company_id=? AND m.disabled=0 AND m.role IN ('owner', 'manager') AND u.disabled=0
                ORDER BY u.id
            ''', (company_id,)).fetchall()
            if not recipients and not company_id_filter:
                continue
            report = CompanyReport(company_id, name, recipients)
            report.cost_records_available = costs_available
            sales_range = (company_id, start, end)
            # Python integer sums avoid overflowing SQLite's 64-bit SUM or
            # accidentally changing money calculations to floating point.
            for (total_cents,) in db.execute(f'''
                SELECT s.total_cents FROM sales AS s WHERE s.company_id=?
                AND ({stamp})>=? AND ({stamp})<?
            ''', sales_range):
                report.sale_count += 1
                report.sales_cents += total_cents
            ranks = {}
            for product_id, prod, sku, units, price, cost, discount in db.execute(f'''
                SELECT i.product_id, i.name, i.sku, i.quantity, i.unit_price_cents, {cost_column}, {discount_column}
                FROM sales AS s JOIN sale_items AS i
                    ON i.sale_id=s.id AND i.company_id=s.company_id
                {cost_join}
                WHERE s.company_id=?
                    AND ({stamp})>=? AND ({stamp})<?
                ORDER BY s.id, i.id
            ''', sales_range):
                if product_id not in ranks:
                    ranks[product_id] = RankedProduct(prod, sku)
                rank = ranks[product_id]
                # Group by stable product ID, display the last recorded sale label.
                rank.name, rank.sku = prod, sku
                rank.units += units
                rank.revenue_cents += units * price
                report.units_sold += units
                if cost is None:
                    rank.unknown_cost_units += units
                    report.unknown_cost_units += units
                else:
                    rank.known_cost_cents += cost
                    report.known_cost_cents += cost
                if discount is None:
                    rank.unknown_discount_units += units
                    report.unknown_discount_units += units
                else:
                    rank.discount_cents += discount
                    report.known_discount_cents += discount
            report.product_summary = sorted(ranks.values(), key=lambda p: (p.sku, p.name))
            report.top_units = sorted(ranks.values(), key=lambda p: (-p.units, p.sku, p.name))[:TOP_LIMIT]
            report.top_revenue = sorted(ranks.values(), key=lambda p: (-p.revenue_cents, p.sku, p.name))[:TOP_LIMIT]
            read_stock(db, report, stock_columns)
            reports.append(report)
    return generated_at, reports


def render_report(report, week, generated_at, currency=None):
    def money(cents):
        whole, fraction = divmod(abs(cents), 100)
        amount = f'{"-" if cents < 0 else ""}{whole:,}.{fraction:02d}'
        return f'{currency} {amount}' if currency else amount

    monthly = isinstance(week, Month)
    subject = (f'{report.name} | Monthly stock report | Month of {week.start:%Y-%m}' if monthly
               else f'{report.name} | Weekly stock report | Week of {week.start}')
    lines = [
        f'{"Monthly" if monthly else "Weekly"} stock report: {report.name}',
        f'Sales period: from {week.start} 00:00 up to, but not including, {week.end} 00:00 [{week.zone.key}]',
        '',
        f'Sales total: {money(report.sales_cents)}',
        f'Discounts given: {"Unknown" if report.discount_cents is None else money(report.discount_cents)}',
        f'Sales before discounts: {"Unknown" if report.discount_cents is None else money(report.sales_cents + report.discount_cents)}',
        f'Sale count: {report.sale_count:,}',
        f'Items sold: {report.units_sold:,}',
        f'Average sale value: {money(report.average_sale_cents) if report.sale_count else "N/A (no sales)"}',
    ]
    if not currency:
        lines.append('Amounts are shown without a currency code.')
    for label, ranked in (('items sold', report.top_units), ('sales', report.top_revenue)):
        lines.extend(['', f'Top {TOP_LIMIT} products by {label}:'])
        lines.extend(f'- {p.name} ({p.sku}): {p.units:,} items; {money(p.revenue_cents)} sales' for p in ranked)
        if not ranked:
            lines.append('- No products sold.')
    def cost_money(cents):
        return 'Unknown' if cents is None else money(cents)

    lines.extend(['', 'All products sold — purchase cost and gross profit/loss:',
                  'Gross profit or loss is money from sales minus the cost of items sold. It excludes other expenses.'])
    for p in report.product_summary:
        lines.append(f'- {p.name} ({p.sku}): {p.units:,} items; {money(p.revenue_cents)} sales; '
                     f'{cost_money(p.cost_total_cents)} cost of items sold; '
                     f'{cost_money(p.gross_profit_cents)} gross profit/loss; '
                     f'{p.unknown_cost_units:,} items with unknown cost; '
                     f'{cost_money(None if p.unknown_discount_units else p.discount_cents)} discounts given')
    if not report.product_summary:
        lines.append('- No products sold.')
    product_revenue = sum(p.revenue_cents for p in report.product_summary)
    lines.append(f'Totals: {report.units_sold:,} items; {money(product_revenue)} sales; '
                 f'{cost_money(report.total_cost_cents)} cost of items sold; '
                 f'{cost_money(report.gross_profit_cents)} gross profit/loss; '
                 f'{report.unknown_cost_units:,} items with unknown cost; '
                 f'{"Unknown" if report.discount_cents is None else money(report.discount_cents)} discounts given')
    if report.unknown_cost_units:
        lines.append(f'Known cost of items sold only: {money(report.known_cost_cents)}; '
                     'total cost of items sold and gross profit/loss remain unknown.')
    if not report.cost_records_available:
        lines.append('Cost records are unavailable: the database needs a cost update; '
                     'all sold item costs are unknown.')
    lines.extend([
        '',
        f'Stock when this report was created: {generated_at.isoformat(timespec="seconds")} [{week.zone.key}]',
        f'This is not the stock count at the end of the sales {"month" if monthly else "week"}.',
        f'Current number of items: {report.inventory_units:,}',
        f'Value of current stock at current selling prices: {"Unknown" if report.inventory_value_unknown else money(report.inventory_cents)}',
        'Low stock (at or below the number you set):',
    ])
    lines.extend(f'- {prod} ({sku}): {qty:,} items left; low-stock number {level:,}' for prod, sku, qty, level in report.low_stock)
    if not report.low_stock:
        lines.append('- None.')
    return subject, '\n'.join(lines) + '\n'


@dataclass(frozen=True)
class SMTPConfig:
    host: str
    port: int
    username: str = field(repr=False)
    password: str = field(repr=False)
    from_email: str = field(repr=False)
    tls: str


def mailbox(value):
    try:
        address = Address(addr_spec=value)
    except (IndexError, ValueError, MessageError):
        raise ValueError('A full mailbox is required.') from None
    if not address.username or not address.domain:
        raise ValueError('A full mailbox is required.')
    return address


def smtp_config(env):
    def required(name):
        value = env.get(name)
        if not value or not value.strip():
            raise ConfigurationError(f'{name} is required for live delivery.')
        return value

    host = required('REPORT_SMTP_HOST').strip()
    if any(c.isspace() or ord(c) < 32 for c in host) or '://' in host:
        raise ConfigurationError('REPORT_SMTP_HOST must be a hostname or IP address.')
    try:
        port = int(required('REPORT_SMTP_PORT'))
        if not 1 <= port <= 65535:
            raise ValueError
    except ConfigurationError:
        raise
    except ValueError:
        raise ConfigurationError('REPORT_SMTP_PORT must be an integer from 1 to 65535.') from None
    username = required('REPORT_SMTP_USERNAME')
    password = required('REPORT_SMTP_PASSWORD')
    from_email = required('REPORT_FROM_EMAIL').strip()
    try:
        mailbox(from_email)
    except ValueError:
        raise ConfigurationError('REPORT_FROM_EMAIL must be one mailbox address.') from None
    tls = env.get('REPORT_SMTP_TLS', 'starttls')
    if tls not in ('starttls', 'ssl'):
        raise ConfigurationError('REPORT_SMTP_TLS must be starttls or ssl.')
    return SMTPConfig(host, port, username, password, from_email, tls)


def send_email(config, recipient_email, subject, body):
    message = EmailMessage()
    sender, recipient = mailbox(config.from_email), mailbox(recipient_email)
    message['From'], message['To'] = sender, recipient
    message['Subject'] = subject
    message.set_content(body, cte='quoted-printable')
    tls = ssl.create_default_context()
    if config.tls == 'ssl':
        client = smtplib.SMTP_SSL(config.host, config.port, timeout=30, context=tls)
    elif config.tls == 'starttls':
        client = smtplib.SMTP(config.host, config.port, timeout=30)
    else:
        raise ConfigurationError('REPORT_SMTP_TLS must be starttls or ssl.')
    try:
        if config.tls == 'starttls':
            client.starttls(context=tls)  # Refusal/absence aborts; no plaintext fallback.
        client.login(config.username, config.password)
        if client.send_message(message, from_addr=sender.addr_spec, to_addrs=[recipient.addr_spec]):
            raise smtplib.SMTPException('SMTP refused delivery.')
    finally:
        # A teardown failure after the final SMTP acceptance must not cause a retry.
        with suppress(OSError):
            client.close()


def claim_delivery(db, report, week_start, user_id, email, period="weekly"):
    # Re-check membership, email and role immediately before handoff. The app
    # can still change eligibility after this check while SMTP is in progress.
    db.execute('BEGIN IMMEDIATE')
    with db:
        active = db.execute('''
            SELECT 1 FROM company_memberships AS m JOIN users AS u ON u.id=m.account_id
            WHERE m.account_id=? AND m.company_id=? AND u.email=?
            AND m.disabled=0 AND m.role IN ('owner', 'manager') AND u.disabled=0
        ''', (user_id, report.company_id, email)).fetchone()
        if not active:
            return False
        table, column = ('monthly_report_deliveries', 'month_start') if period == 'monthly' else ('weekly_report_deliveries', 'week_start')
        claim = db.execute(f'''
            INSERT INTO {table} (company_id, {column}, user_id, status, attempts)
            VALUES (?, ?, ?, 'sending', 1)
            ON CONFLICT(company_id, {column}, user_id) DO UPDATE SET
                status='sending', attempts=attempts+1,
                updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
            WHERE status <> 'sent'
        ''', (report.company_id, week_start, user_id))
        return claim.rowcount == 1


def deliver(db, reports, week, generated_at, currency, config):
    sent = failed = skipped = 0
    week_start = week.start.isoformat()
    monthly = isinstance(week, Month)
    table, column = ('monthly_report_deliveries', 'month_start') if monthly else ('weekly_report_deliveries', 'week_start')
    for report in reports:
        subject, body = render_report(report, week, generated_at, currency)
        for user_id, email in report.recipients:
            if not claim_delivery(db, report, week_start, user_id, email, 'monthly' if monthly else 'weekly'):
                skipped += 1
                continue
            try:
                send_email(config, email, subject, body)
            except (OSError, ValueError, MessageError):
                status = 'failed'
                failed += 1
            else:
                status = 'sent'
                sent += 1
            # Autocommit, with no write transaction held across SMTP.
            db.execute(f'''
                UPDATE {table} SET status=?,
                    updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
                WHERE company_id=? AND {column}=? AND user_id=?
            ''', (status, report.company_id, week_start, user_id))
    return sent, failed, skipped


def main(argv=None, *, env=None, now=None):
    parser = argparse.ArgumentParser(description='Generate weekly or monthly Stocbay reports.')
    parser.add_argument('--period', choices=('weekly', 'monthly'), default='weekly')
    parser.add_argument('--month-start', metavar='YYYY-MM-01', help='first day of a completed month')
    parser.add_argument('--week-start', metavar='YYYY-MM-DD', help='Monday of a completed week')
    parser.add_argument('--dry-run', action='store_true', help='print private previews without SMTP or delivery state writes')
    args = parser.parse_args(argv)
    env = os.environ if env is None else env
    try:
        try:
            zone = ZoneInfo(env.get('REPORT_TIMEZONE', 'Africa/Lagos'))
        except (ZoneInfoNotFoundError, ValueError):
            raise ConfigurationError('REPORT_TIMEZONE is not an available IANA timezone.') from None
        if args.period == 'monthly' and args.week_start is not None:
            raise ConfigurationError('--week-start applies only to weekly reports.')
        if args.period == 'weekly' and args.month_start is not None:
            raise ConfigurationError('--month-start applies only to monthly reports.')
        week = report_month(zone, args.month_start, now) if args.period == 'monthly' else report_week(zone, args.week_start, now)
        currency = env.get('REPORT_CURRENCY') or None
        if currency and not re.fullmatch(r'[A-Z]{3}', currency):
            raise ConfigurationError('REPORT_CURRENCY must be an uppercase three-letter code.')
        config = None if args.dry_run else smtp_config(env)
        db_path = Path(env.get('INVENTORY_DB', DEFAULT_DB)).resolve()
        mode = 'ro' if args.dry_run else 'rw'  # Never create a missing app database.
        with closing(sqlite3.connect(f'{db_path.as_uri()}?mode={mode}', uri=True,
                                     timeout=15, isolation_level=None)) as db:
            if args.dry_run:
                generated_at, reports = read_reports(db, week)
                for report in reports:
                    subject, body = render_report(report, week, generated_at, currency)
                    print(f'--- Subject: {subject} ({len(report.recipients)} eligible recipients) ---\n{body}')
                if not reports:
                    print('No companies with eligible recipients.')
                return 0
            with report_lock(db_path):
                generated_at, reports = read_reports(db, week)
                db.execute(MONTHLY_DELIVERY_SCHEMA if args.period == 'monthly' else DELIVERY_SCHEMA)
                sent, failed, skipped = deliver(db, reports, week, generated_at, currency, config)
        print(f'{args.period.capitalize()} report: sent={sent} failed={failed} skipped={skipped}')
        return 1 if failed else 0
    except ConfigurationError as exc:
        print(f'{args.period.capitalize()} report: {exc}', file=sys.stderr)
        return 2
    except JobLocked:
        print(f'{args.period.capitalize()} report: another job is running; retry later.', file=sys.stderr)
        return 75
    except (OSError, sqlite3.Error, RuntimeError, OverflowError, ValueError):
        # Never log exceptions returned by libraries/servers; they can contain PII.
        print(f'{args.period.capitalize()} report: job could not complete; check database, lock and configuration.', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
