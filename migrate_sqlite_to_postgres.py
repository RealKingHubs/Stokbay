"""Copy a Stockroom SQLite database into an empty Supabase Postgres project.

Use only after the PostgreSQL schema has been applied and writes to the SQLite
source have stopped. The script refuses a non-empty target and reports row
counts only; it never prints business data or credentials.
"""
import argparse
import os
import sqlite3
import sys
from pathlib import Path

import env_config  # Load DATABASE_URL from the shared .env for local migrations.
from database import ROOT, _split_sql_script


TABLES = (
    'companies', 'import_batches', 'users', 'company_memberships', 'business_subscriptions',
    'billing_transactions', 'sessions', 'session_workspaces', 'login_attempts',
    'products', 'product_identities', 'sales', 'sale_items', 'product_costs',
    'sale_item_costs', 'cost_events', 'movements', 'sale_replays',
    'adjustment_replays', 'sale_replays_v2', 'adjustment_replays_v2',
    'cost_events_v2', 'weekly_report_deliveries', 'monthly_report_deliveries',
)
IDENTITY_TABLES = (
    'companies', 'users', 'products', 'sales', 'sale_items', 'cost_events',
    'movements', 'cost_events_v2',
)
TRIGGER_TABLES = (
    'products', 'product_identities', 'users', 'sale_replays',
    'adjustment_replays', 'cost_events_v2',
)


def source_tables(db):
    return {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def main(argv=None):
    parser = argparse.ArgumentParser(description='Copy Stockroom SQLite data to Supabase Postgres.')
    parser.add_argument('--source', default=str(ROOT / 'inventory.db'), help='SQLite file to copy (default: inventory.db)')
    args = parser.parse_args(argv)
    url = os.environ.get('DATABASE_URL', '').strip()
    if not url:
        print('Set DATABASE_URL to the Supabase Postgres connection string.', file=sys.stderr)
        return 2
    source_path = Path(args.source).resolve()
    if not source_path.is_file():
        print('The SQLite source file does not exist.', file=sys.stderr)
        return 2
    try:
        import psycopg
        from psycopg.rows import dict_row
    except ImportError:
        print('Install the project requirements before migrating data.', file=sys.stderr)
        return 2

    source_uri = source_path.as_uri() + '?mode=ro'
    src = sqlite3.connect(source_uri, uri=True)
    src.row_factory = sqlite3.Row
    try:
        available = source_tables(src)
        missing = [name for name in TABLES[:-2] if name not in available]
        if missing:
            print('The SQLite file does not have the current Stockroom schema; upgrade it locally first.', file=sys.stderr)
            return 2
        counts = {name: src.execute(f'SELECT count(*) FROM "{name}"').fetchone()[0]
                  for name in TABLES if name in available}
        conn = psycopg.connect(url, autocommit=True, row_factory=dict_row)
        try:
            migration = ROOT / 'supabase' / 'migrations' / '0001_stockroom_schema.sql'
            for statement in _split_sql_script(migration.read_text(encoding='utf-8')):
                conn.execute(statement)

            target_names = [name for name in TABLES if name in available]
            for table in TABLES:
                existing = conn.execute(f'SELECT count(*) AS n FROM public."{table}"').fetchone()['n']
                if existing:
                    print('Target database is not empty; no data was copied.', file=sys.stderr)
                    return 2

            with conn.transaction():
                for table in TRIGGER_TABLES:
                    conn.execute(f'ALTER TABLE public."{table}" DISABLE TRIGGER USER')
                for table in target_names:
                    cursor = src.execute(f'SELECT * FROM "{table}"')
                    columns = [column[0] for column in cursor.description]
                    names = ', '.join(f'"{name}"' for name in columns)
                    marks = ', '.join(['%s'] * len(columns))
                    statement = (f'INSERT INTO public."{table}" ({names}) VALUES ({marks}) '
                                 'ON CONFLICT DO NOTHING')
                    pg_cursor = conn.cursor()
                    while True:
                        batch = cursor.fetchmany(500)
                        if not batch:
                            break
                        pg_cursor.executemany(statement, [tuple(row) for row in batch])
                    pg_cursor.close()
                for table in IDENTITY_TABLES:
                    conn.execute(
                        "SELECT setval(pg_get_serial_sequence(%s, 'id'), "
                        f"GREATEST(COALESCE((SELECT max(id) FROM public.\"{table}\"), 1), 1), "
                        f"EXISTS (SELECT 1 FROM public.\"{table}\"))",
                        (f'public.{table}',))
                for table in TRIGGER_TABLES:
                    conn.execute(f'ALTER TABLE public."{table}" ENABLE TRIGGER USER')

                for table, expected in counts.items():
                    actual = conn.execute(f'SELECT count(*) AS n FROM public."{table}"').fetchone()['n']
                    if actual != expected:
                        raise RuntimeError(f'Row-count check failed for {table}; transaction rolled back.')
            print('SQLite data copied to Supabase. Source retained unchanged.')
            for table, count in counts.items():
                print(f'{table}: {count} rows')
            return 0
        finally:
            conn.close()
    except (OSError, sqlite3.Error, RuntimeError, ValueError, psycopg.Error):
        print('Migration failed; the Postgres transaction was rolled back. Check the schema, source version and connection settings.', file=sys.stderr)
        return 1
    finally:
        src.close()


if __name__ == '__main__':
    raise SystemExit(main())
