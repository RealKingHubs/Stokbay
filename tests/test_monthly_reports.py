from contextlib import closing, redirect_stderr, redirect_stdout
from datetime import date, datetime, timezone
import io
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

import app
import reports

NOW=datetime(2025,1,15,tzinfo=timezone.utc)


class MonthlyTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/'db.sqlite'
        self.env={'INVENTORY_DB':str(self.path),'REPORT_SMTP_HOST':'smtp.example.invalid','REPORT_SMTP_PORT':'587','REPORT_SMTP_USERNAME':'u','REPORT_SMTP_PASSWORD':'p','REPORT_FROM_EMAIL':'sender@example.invalid'}
        with closing(sqlite3.connect(self.path)) as db:
            db.executescript(app.SCHEMA)
            db.executemany('INSERT INTO companies VALUES (?,?)',[(1,'Alpha'),(2,'Beta')])
            db.executemany('INSERT INTO users VALUES (?,?,?,?,?,?,?,?)',[(1,1,'O','a@example.invalid','x','x','owner',0),(2,1,'M','b@example.invalid','x','x','manager',0),(3,1,'S','s@example.invalid','x','x','staff',0),(4,2,'D','d@example.invalid','x','x','owner',1)])
            db.execute('INSERT INTO products (id,company_id,name,sku,category,price_cents,quantity,reorder_level) VALUES (1,1,"Widget","A","",100,3,1)')
            db.executemany('INSERT INTO sales VALUES (?,?,?,?,?,?)',[(1,1,'2024-11-30T22:59:59.999Z',1,'x',''),(2,1,'2024-11-30T23:00:00Z',100,'x',''),(3,1,'2024-12-31T22:59:59.999Z',200,'x',''),(4,1,'2024-12-31T23:00:00Z',400,'x','')])
            db.commit()
        for name in ('SMTP','SMTP_SSL'):
            guard=patch.object(reports.smtplib,name,side_effect=AssertionError('unexpected network')); guard.start(); self.addCleanup(guard.stop)

    def run_job(self,*args):
        out,err=io.StringIO(),io.StringIO()
        with redirect_stdout(out),redirect_stderr(err):
            code=reports.main(list(args),env=self.env,now=NOW)
        return code,out.getvalue(),err.getvalue()

    def test_calendar_year_and_dst(self):
        month=reports.report_month(ZoneInfo('Africa/Lagos'),now=NOW)
        self.assertEqual((month.start,month.end),(date(2024,12,1),date(2025,1,1)))
        dst=reports.report_month(ZoneInfo('America/New_York'),'2025-03-01',datetime(2025,4,4,tzinfo=timezone.utc))
        self.assertEqual(dst.utc_bounds(),('2025-03-01T05:00:00','2025-04-01T04:00:00'))
        for value in ('2025-01-01','2025-02-01','2024-12-02','2024-2-01','not-a-date'):
            with self.subTest(value=value), self.assertRaises(reports.ConfigurationError):
                reports.report_month(ZoneInfo('UTC'),value,NOW)

    def test_dry_run_no_writes_and_private_output(self):
        with patch.object(reports,'send_email') as send:
            code,out,err=self.run_job('--period','monthly','--dry-run')
        self.assertEqual((code,err),(0,'')); send.assert_not_called()
        self.assertIn('Monthly stock report | Month of 2024-12',out)
        self.assertIn('Sales total: 3.00',out); self.assertIn('Sale count: 2',out)
        self.assertNotIn('@example.invalid',out)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name LIKE '%report_deliveries'").fetchall())
        self.assertFalse(self.path.with_name(self.path.name+'.weekly-report.lock').exists())

    def test_retry_and_separate_weekly_historical_state(self):
        with patch.object(reports,'send_email',side_effect=[None,OSError('private')]):
            self.assertEqual(self.run_job('--period','monthly')[0],1)
        with patch.object(reports,'send_email') as send:
            self.assertEqual(self.run_job('--period','monthly')[:2],(0,'Monthly report: sent=1 failed=0 skipped=1\n'))
            self.assertEqual(send.call_count,1)
            self.assertIn('Monthly stock report',send.call_args.args[2])
            self.assertEqual(self.run_job('--period','monthly')[0],0)
            self.assertEqual(send.call_count,1)
        # Existing weekly delivery rows are neither migrated nor re-sent.
        with closing(sqlite3.connect(self.path)) as db:
            db.execute(reports.DELIVERY_SCHEMA)
            db.execute("INSERT INTO weekly_report_deliveries VALUES(1,'2025-01-06',1,'sent',1,'old')")
            db.commit()
        with patch.object(reports,'send_email') as send:
            self.assertEqual(self.run_job('--period','weekly','--week-start','2025-01-06')[0],0)
            self.assertEqual([c.args[1] for c in send.call_args_list],['b@example.invalid'])
            self.assertEqual(self.run_job('--period','monthly','--month-start','2024-11-01')[0],0)
            self.assertEqual(send.call_count,3)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT status,attempts,updated_at FROM weekly_report_deliveries WHERE user_id=1").fetchone(),('sent',1,'old'))
            self.assertEqual(db.execute("SELECT attempts FROM monthly_report_deliveries WHERE month_start='2024-12-01' AND user_id=2").fetchone()[0],2)

    def test_lock_is_shared_and_invalid_options_fail_without_writes(self):
        for args in [('--period','monthly','--week-start','2024-12-30'),('--month-start','2024-12-01'),('--period','monthly','--month-start','2025-01-01')]:
            self.assertEqual(self.run_job(*args)[0],2)
        with reports.report_lock(self.path), patch.object(reports,'send_email') as send:
            self.assertEqual(self.run_job('--period','monthly')[0],75)
            self.assertEqual(self.run_job('--period','weekly')[0],75)
            send.assert_not_called()
