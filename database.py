"""SQLite for local use and PostgreSQL for hosted deployments.

The PostgreSQL adapter deliberately keeps the small DB-API surface used by the
application. SQLite remains the zero-setup local default; set DATABASE_URL to
use Supabase Postgres. PostgreSQL schema lives in supabase/migrations.
"""
from __future__ import annotations

import re
import sqlite3
from pathlib import Path


ROOT = Path(__file__).resolve().parent
try:
    import psycopg
    INTEGRITY_ERRORS = (sqlite3.IntegrityError, psycopg.IntegrityError)
except ImportError:
    INTEGRITY_ERRORS = (sqlite3.IntegrityError,)
PG_ID_TABLES = {
    'companies', 'users', 'products', 'sales', 'sale_items', 'cost_events',
    'movements', 'cost_events_v2',
}


def using_postgres() -> bool:
    import os
    return bool(os.environ.get('DATABASE_URL', '').strip())


def _replace_placeholders(sql: str) -> str:
    """Translate qmark parameters without changing question marks in literals."""
    out = []
    quote = None
    i = 0
    while i < len(sql):
        ch = sql[i]
        if quote:
            out.append(ch)
            if ch == quote:
                if quote == "'" and i + 1 < len(sql) and sql[i + 1] == "'":
                    out.append(sql[i + 1])
                    i += 1
                else:
                    quote = None
        elif ch in ("'", '"'):
            quote = ch
            out.append(ch)
        elif ch == '?':
            out.append('%s')
        else:
            out.append(ch)
        i += 1
    return ''.join(out)


def _translate_sql(sql: str) -> str:
    q = sql.strip().rstrip(';')
    q = re.sub(r'^BEGIN\s+IMMEDIATE\s*$', 'BEGIN', q, flags=re.I)
    # SQLite's replace semantics here are an upsert on login_attempts.key.
    q = re.sub(
        r'^\s*INSERT\s+OR\s+REPLACE\s+INTO\s+login_attempts\b',
        'INSERT INTO login_attempts', q, flags=re.I)
    if re.match(r'^\s*INSERT\s+INTO\s+login_attempts\b', q, re.I) and 'ON CONFLICT' not in q.upper():
        q += (' ON CONFLICT(key) DO UPDATE SET failures=EXCLUDED.failures, '
              'window_start=EXCLUDED.window_start, blocked_until=EXCLUDED.blocked_until')
    was_ignore = bool(re.match(r'^\s*INSERT\s+OR\s+IGNORE\s+INTO\b', q, re.I))
    q = re.sub(r'^\s*INSERT\s+OR\s+IGNORE\s+INTO\b', 'INSERT INTO', q, flags=re.I)
    if was_ignore:
        q += ' ON CONFLICT DO NOTHING'
    timestamp = "to_char((clock_timestamp(){} ) at time zone 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.MS\"Z\"')"
    q = re.sub(
        r"strftime\('%Y-%m-%dT%H:%M:%fZ',\s*'now'(?:,\s*'(-?\d+) minutes')?\)",
        lambda m: timestamp.format((' - interval ' + repr(m.group(1) + ' minutes')) if m.group(1) else ''),
        q, flags=re.I)
    q = re.sub(r'lower\(hex\(randomblob\(16\)\)\)',
               "replace(gen_random_uuid()::text, '-', '')", q, flags=re.I)
    q = _replace_placeholders(q)
    return q


def _split_sql_script(script: str):
    """Split a migration on semicolons outside SQL quotes and dollar blocks."""
    start = i = 0
    quote = None
    dollar_tag = None
    line_comment = False
    block_depth = 0
    while i < len(script):
        if line_comment:
            if script[i] == '\n':
                line_comment = False
            i += 1
            continue
        if block_depth:
            if script.startswith('/*', i):
                block_depth += 1
                i += 2
            elif script.startswith('*/', i):
                block_depth -= 1
                i += 2
            else:
                i += 1
            continue
        if dollar_tag:
            if script.startswith(dollar_tag, i):
                i += len(dollar_tag)
                dollar_tag = None
            else:
                i += 1
            continue
        ch = script[i]
        if quote:
            if ch == quote:
                if quote == "'" and i + 1 < len(script) and script[i + 1] == "'":
                    i += 2
                    continue
                quote = None
            i += 1
            continue
        if script.startswith('--', i):
            line_comment = True
            i += 2
            continue
        if script.startswith('/*', i):
            block_depth = 1
            i += 2
            continue
        if ch in ("'", '"'):
            quote = ch
            i += 1
            continue
        if ch == '$':
            match = re.match(r'\$[A-Za-z_0-9]*\$', script[i:])
            if match:
                dollar_tag = match.group(0)
                i += len(dollar_tag)
                continue
        if ch == ';':
            statement = script[start:i].strip()
            if statement:
                yield statement
            start = i + 1
        i += 1
    statement = script[start:].strip()
    if statement:
        yield statement


class _HybridRow(dict):
    """Mapping row that also supports sqlite3.Row-style numeric indexing."""
    def __init__(self, names, values):
        super().__init__(zip(names, values))
        self._names = names

    def __getitem__(self, key):
        if isinstance(key, int):
            key = self._names[key]
        return super().__getitem__(key)

    def __iter__(self):
        # sqlite3.Row iterates values so existing tuple-unpacking report code
        # works, while dict(row) still sees this object's mapping keys/values.
        return iter(self.values())


class _PostgresCursor:
    def __init__(self, cursor, lastrowid=False):
        self._cursor = cursor
        self._lastrowid_pending = lastrowid
        self._lastrowid = None

    @property
    def rowcount(self):
        return self._cursor.rowcount

    @property
    def lastrowid(self):
        if self._lastrowid_pending:
            row = self._cursor.fetchone()
            self._lastrowid = row[0] if row else None
            self._lastrowid_pending = False
        return self._lastrowid

    def fetchone(self):
        return self._cursor.fetchone()

    def fetchall(self):
        return self._cursor.fetchall()

    def __iter__(self):
        return iter(self._cursor)


class PostgresConnection:
    def __init__(self, url: str):
        try:
            import psycopg
            from psycopg.pq import TransactionStatus
            from psycopg.rows import tuple_row
        except ImportError as exc:
            raise RuntimeError('DATABASE_URL is set but psycopg is not installed.') from exc

        def row_factory(cursor):
            names = [col.name for col in (cursor.description or ())]
            return lambda values: _HybridRow(names, values)

        self._conn = psycopg.connect(url, autocommit=True, row_factory=row_factory)
        self._TransactionStatus = TransactionStatus
        self._tuple_row = tuple_row
        self._integrity_error = psycopg.IntegrityError

    @property
    def integrity_error(self):
        return self._integrity_error

    @property
    def in_transaction(self):
        return self._conn.info.transaction_status != self._TransactionStatus.IDLE

    def execute(self, sql, params=()):
        raw = sql.strip().rstrip(';')
        if re.match(r'^BEGIN\s+IMMEDIATE\s*$', raw, re.I):
            self._conn.execute('BEGIN')
            # Preserve the serialized-writer guarantee SQLite gave this app.
            cursor = self._conn.cursor(row_factory=self._tuple_row)
            cursor.execute('SELECT pg_advisory_xact_lock(7265, 1)')
            return _PostgresCursor(cursor)
        # These legacy introspection queries are used by optional old-SQLite
        # migrations and workspace cleanup. The PG schema is versioned in SQL.
        if re.match(r"SELECT\s+sql\s+FROM\s+sqlite_master", raw, re.I):
            cursor = self._conn.cursor(row_factory=self._tuple_row)
            cursor.execute('SELECT NULL::text AS sql WHERE false')
            return _PostgresCursor(cursor)
        if re.match(r"SELECT\s+1\s+FROM\s+sqlite_master", raw, re.I):
            table = params[0]
            cursor = self._conn.cursor(row_factory=self._tuple_row)
            cursor.execute(
                'SELECT 1 FROM information_schema.tables WHERE table_schema = current_schema() AND table_name = %s LIMIT 1',
                (table,))
            return _PostgresCursor(cursor)
        query = _translate_sql(raw)
        match = re.match(r'^INSERT\s+INTO\s+([a-z_][a-z0-9_]*)\b', query, re.I)
        has_id = bool(match and match.group(1).lower() in PG_ID_TABLES and
                       not re.search(r'\bRETURNING\b', query, re.I))
        if has_id:
            query += ' RETURNING id'
        cursor = self._conn.cursor(row_factory=self._conn_row_factory())
        cursor.execute(query, params)
        return _PostgresCursor(cursor, lastrowid=has_id)

    def _conn_row_factory(self):
        # psycopg's cursor-specific row factory receives column metadata.
        def factory(cursor):
            names = [col.name for col in (cursor.description or ())]
            return lambda values: _HybridRow(names, values)
        return factory

    def executescript(self, script):
        for statement in _split_sql_script(script):
            self._conn.execute(statement)

    def commit(self):
        if self.in_transaction:
            self._conn.execute('COMMIT')

    def rollback(self):
        if self.in_transaction:
            self._conn.execute('ROLLBACK')

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type:
            self.rollback()
        else:
            self.commit()


def connect(database_path: str):
    """Open the configured backend; local projects need only Python's stdlib."""
    import os
    url = os.environ.get('DATABASE_URL', '').strip()
    if url:
        return PostgresConnection(url)
    db = sqlite3.connect(database_path, timeout=15, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys=ON')
    db.execute('PRAGMA busy_timeout=15000')
    return db


def apply_postgres_schema(db):
    migrations = sorted((ROOT / 'supabase' / 'migrations').glob('*.sql'))
    for migration in migrations:
        db.executescript(migration.read_text(encoding='utf-8'))
