from contextlib import closing, redirect_stderr, redirect_stdout
from datetime import date, datetime, timezone
import io
from pathlib import Path
import smtplib
import sqlite3
import ssl
import tempfile
import unittest
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo

import app
import reports


NOW = datetime(2025, 1, 12, 23, 15, tzinfo=timezone.utc)  # Monday in Lagos


class CalendarTests(unittest.TestCase):
    def test_default_week_changes_at_local_monday_not_utc_monday(self):
        zone = ZoneInfo('Africa/Lagos')
        before = NOW.replace(hour=22, minute=59, second=59, microsecond=999999)
        self.assertEqual(reports.report_week(zone, now=before).start, date(2024, 12, 30))
        week = reports.report_week(zone, now=NOW)
        self.assertEqual(week.start, date(2025, 1, 6))
        self.assertEqual(week.end, date(2025, 1, 13))
        self.assertEqual(week.utc_bounds(), ('2025-01-05T23:00:00', '2025-01-12T23:00:00'))

    def test_recovery_week_crosses_dst_with_independent_utc_offsets(self):
        zone = ZoneInfo('America/New_York')
        now = datetime(2025, 3, 12, tzinfo=timezone.utc)
        week = reports.report_week(zone, '2025-03-03', now=now)
        self.assertEqual(week.utc_bounds(), ('2025-03-03T05:00:00', '2025-03-10T04:00:00'))
        for invalid in ('2025-3-03', '2025-03-04', '2025-03-10', '2025-03-17'):
            with self.subTest(invalid=invalid), self.assertRaises(reports.ConfigurationError):
                reports.report_week(zone, invalid, now=now)


class ReportJobTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / 'stock #1.db'
        self.env = {
            'INVENTORY_DB': str(self.path),
            'REPORT_SMTP_HOST': 'smtp.example.invalid',
            'REPORT_SMTP_PORT': '587',
            'REPORT_SMTP_USERNAME': 'secret-user',
            'REPORT_SMTP_PASSWORD': 'secret-password',
            'REPORT_FROM_EMAIL': 'reports@example.invalid',
        }
        with closing(self.connect()) as db, db:
            db.executescript(app.SCHEMA)
            db.executemany('INSERT INTO companies VALUES (?,?)', [(1, 'Alpha'), (2, 'Beta'), (3, 'No-Recipient')])
            db.executemany('''
                INSERT INTO users (id,company_id,name,email,password_hash,salt,role,disabled)
                VALUES (?,?,'Sample',?,'unused','unused',?,?)
            ''', [
                (1, 1, 'alpha-owner@example.invalid', 'owner', 0),
                (2, 1, 'alpha-manager@example.invalid', 'manager', 0),
                (3, 1, 'alpha-disabled@example.invalid', 'manager', 1),
                (4, 1, 'alpha-staff@example.invalid', 'staff', 0),
                (5, 1, 'alpha-viewer@example.invalid', 'viewer', 0),
                (6, 2, 'beta-owner@example.invalid', 'owner', 0),
                (7, 3, 'disabled-owner@example.invalid', 'owner', 1),
            ])
            db.executemany('INSERT INTO products (id,company_id,name,sku,category,price_cents,quantity,reorder_level) VALUES (?,?,?,?,?,?,?,?)', [
                (1, 1, 'Current Bolts', 'SHARED', '', 500, 2, 2),
                (2, 1, 'Merch', 'A-02', '', 1000, 10, 2),
                (3, 2, 'Beta-only Part', 'SHARED', '', 250, 0, 1),
            ])
            db.executemany('INSERT INTO sales VALUES (?,?,?,?,?,\'\')', [
                (1, 1, '2025-01-05T22:59:59.999Z', 99999, 'Author'),
                (2, 1, '2025-01-05T23:00:00.000Z', 1710, 'Author'),
                (3, 1, '2025-01-12T22:59:59.999Z', 501, 'Author'),
                (4, 1, '2025-01-12T23:00:00.000Z', 88888, 'Author'),
                (5, 2, '2025-01-05T23:00:00Z', 750, 'Author'),
                (6, 2, '2025-01-12T23:00:00Z', 10000, 'Author'),
            ])
            db.executemany('''INSERT INTO sale_items
                (company_id,sale_id,product_id,name,sku,quantity,unit_price_cents)
                VALUES (?,?,?,?,?,?,?)''', [
                (1, 1, 1, 'Before', 'SHARED', 99, 100),
                (1, 2, 1, 'Old Bolts', 'OLD', 6, 100),
                (1, 2, 2, 'Merch', 'A-02', 1, 1110),
                (1, 3, 1, 'Sold Bolts', 'SHARED', 3, 167),
                (1, 4, 1, 'After', 'SHARED', 99, 100),
                (2, 5, 3, 'Beta-only Part', 'SHARED', 3, 250),
                (2, 6, 3, 'After', 'SHARED', 99, 100),
            ])
        # Keep network blocked across individual tests, including on error paths.
        for name in ('SMTP', 'SMTP_SSL'):
            guard = patch.object(reports.smtplib, name, side_effect=AssertionError(f'unexpected {name}'))
            guard.start()
            self.addCleanup(guard.stop)

    def connect(self):
        db = sqlite3.connect(self.path)
        db.execute('PRAGMA foreign_keys=ON')
        return db

    def run_job(self, *args, env=None):
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = reports.main(list(args), env=self.env if env is None else env, now=NOW)
        return code, stdout.getvalue(), stderr.getvalue()

    def states(self):
        with closing(self.connect()) as db:
            return db.execute('''SELECT company_id, week_start, user_id, status, attempts
                FROM weekly_report_deliveries ORDER BY week_start, company_id, user_id''').fetchall()

    def assert_no_state(self):
        with closing(self.connect()) as db:
            self.assertIsNone(db.execute('SELECT 1 FROM sqlite_master WHERE name=?', ('weekly_report_deliveries',)).fetchone())
        self.assertFalse(self.path.with_name(self.path.name + '.weekly-report.lock').exists())

    def test_preview_is_read_only_and_uses_configured_timezone(self):
        env = {'INVENTORY_DB': str(self.path), 'REPORT_TIMEZONE': 'UTC'}
        with patch.object(reports, 'send_email') as send:
            code, output, err = self.run_job('--dry-run', env=env)
        self.assertEqual((code, err), (0, ''))
        send.assert_not_called()
        self.assert_no_state()
        self.assertIn('Week of 2024-12-30', output)
        self.assertIn('[UTC]', output)
        self.assertIn('without a currency code', output)
        self.assertNotIn('@example.invalid', output)
        self.assertNotIn('No-Recipient', output)

    def test_separate_messages_and_company_metrics_with_fractional_boundaries(self):
        with patch.object(reports, 'send_email') as send:
            status, out, err = self.run_job('--week-start', '2025-01-06', env={**self.env, 'REPORT_CURRENCY': 'NGN'})
        self.assertEqual((status, out, err), (0, 'Weekly report: sent=3 failed=0 skipped=0\n', ''))
        messages = {call.args[1]: call.args[2:] for call in send.call_args_list}
        self.assertEqual(set(messages), {'alpha-owner@example.invalid', 'alpha-manager@example.invalid', 'beta-owner@example.invalid'})
        alpha_subject, alpha = messages['alpha-owner@example.invalid']
        self.assertEqual(messages['alpha-manager@example.invalid'], (alpha_subject, alpha))
        self.assertEqual(alpha_subject, 'Alpha | Weekly stock report | Week of 2025-01-06')
        for summary in (
            'Sales period: from 2025-01-06 00:00 up to, but not including, 2025-01-13 00:00 [Africa/Lagos]',
            'Sales total: NGN 22.11', 'Sale count: 2', 'Items sold: 10',
            'Average sale value: NGN 11.06', 'Top 5 products by items sold:\n- Sold Bolts',
            'Top 5 products by sales:\n- Merch', '9 items; NGN 11.01 sales',
            'Current number of items: 12', 'Value of current stock at current selling prices: NGN 110.00',
            'Low stock (at or below the number you set):',
            'Current Bolts (SHARED): 2 items left; low-stock number 2',
            'Stock when this report was created:', 'not the stock count at the end',
        ):
            self.assertIn(summary, alpha)
        self.assertNotIn('Beta-only', alpha)
        self.assertNotIn('Old Bolts', alpha)
        beta_subject, beta = messages['beta-owner@example.invalid']
        self.assertIn('Beta', beta_subject)
        self.assertIn('Sales total: NGN 7.50', beta)
        self.assertIn('Sale count: 1', beta)
        self.assertIn('Beta-only Part (SHARED): 0 items left; low-stock number 1', beta)
        self.assertNotIn('Bolts', beta)

    def test_email_low_stock_number_includes_equal_and_zero(self):
        with closing(self.connect()) as db, db:
            db.executemany('INSERT INTO products (id,company_id,name,sku,category,price_cents,quantity,reorder_level) VALUES (?,?,?,?,?,?,?,?)', [
                (10 + qty, 1, f'Example {qty}', f'EX-{qty}', '', 100, qty, 3)
                for qty in range(5)
            ])
        with patch.object(reports, 'send_email') as send:
            status, _, _ = self.run_job('--week-start', '2025-01-06')
        self.assertEqual(status, 0)
        body = next(call.args[3] for call in send.call_args_list
                    if call.args[1] == 'alpha-owner@example.invalid')
        self.assertIn('Low stock (at or below the number you set):', body)
        for qty in range(4):
            self.assertIn(f'Example {qty} (EX-{qty}): {qty} items left; low-stock number 3', body)
        self.assertNotIn('Example 4 (EX-4)', body)
        self.assertNotIn('reorder level', body)

    def test_missing_or_unsafe_smtp_configuration_cannot_send_or_write_state(self):
        for change, expected in (
            ({}, 'REPORT_SMTP_HOST'),
            ({**self.env, 'REPORT_SMTP_TLS': 'off'}, 'REPORT_SMTP_TLS'),
            ({**self.env, 'REPORT_FROM_EMAIL': 'secret-sender@'}, 'REPORT_FROM_EMAIL'),
        ):
            with self.subTest(expected=expected), patch.object(reports, 'send_email') as send:
                code, out, err = self.run_job(env={'INVENTORY_DB': str(self.path), **change})
                self.assertEqual((code, out), (2, ''))
                self.assertIn(expected, err)
                self.assertNotIn('secret', err)
                send.assert_not_called()
                self.assert_no_state()

    def test_retry_only_unsent_and_do_not_log_smtp_response(self):
        with patch.object(reports, 'send_email', side_effect=[None, smtplib.SMTPServerDisconnected('secret email diagnostic'), None]):
            code, out, err = self.run_job()
        self.assertEqual((code, out, err), (1, 'Weekly report: sent=2 failed=1 skipped=0\n', ''))
        self.assertEqual([(r[2], r[3], r[4]) for r in self.states()], [(1, 'sent', 1), (2, 'failed', 1), (6, 'sent', 1)])
        with patch.object(reports, 'send_email') as send:
            self.assertEqual(self.run_job(), (0, 'Weekly report: sent=1 failed=0 skipped=2\n', ''))
            self.assertEqual([c.args[1] for c in send.call_args_list], ['alpha-manager@example.invalid'])
        with patch.object(reports, 'send_email') as send:
            self.assertEqual(self.run_job(), (0, 'Weekly report: sent=0 failed=0 skipped=3\n', ''))
            send.assert_not_called()
            # A different week has independent delivery state.
            self.assertEqual(self.run_job('--week-start', '2024-12-30')[0], 0)
            self.assertEqual(send.call_count, 3)
        self.assertEqual([(r[2], r[3], r[4]) for r in self.states() if r[1] == '2025-01-06'],
                         [(1, 'sent', 1), (2, 'sent', 2), (6, 'sent', 1)])

    def test_overlapping_run_cannot_send_and_interrupted_claim_is_retried(self):
        def interrupt(*_):
            code, out, err = self.run_job()
            self.assertEqual((code, out), (75, ''))
            self.assertIn('another job is running', err)
            raise KeyboardInterrupt

        with patch.object(reports, 'send_email', side_effect=interrupt) as send:
            with self.assertRaises(KeyboardInterrupt):
                self.run_job()
            send.assert_called_once()
        self.assertEqual(self.states(), [(1, '2025-01-06', 1, 'sending', 1)])
        with patch.object(reports, 'send_email') as send:
            self.assertEqual(self.run_job()[0], 0)
            self.assertEqual(send.call_count, 3)
        self.assertEqual(self.states()[0], (1, '2025-01-06', 1, 'sent', 2))

    def test_recipient_disabled_after_snapshot_is_not_sent(self):
        def disable_manager(_, email, subject, body):
            if email == 'alpha-owner@example.invalid':
                with closing(self.connect()) as db, db:
                    db.execute('UPDATE users SET disabled=1 WHERE id=2')

        with patch.object(reports, 'send_email', side_effect=disable_manager) as send:
            self.assertEqual(self.run_job(), (0, 'Weekly report: sent=2 failed=0 skipped=1\n', ''))
        self.assertEqual([c.args[1] for c in send.call_args_list], ['alpha-owner@example.invalid', 'beta-owner@example.invalid'])


class SMTPTests(unittest.TestCase):
    def test_starttls_before_auth_and_single_recipient(self):
        config = reports.SMTPConfig('smtp.example.invalid', 587, 'username', 'password', 'from@example.invalid', 'starttls')
        client = Mock()
        client.send_message.return_value = {}
        with patch.object(reports.smtplib, 'SMTP', return_value=client) as smtp:
            reports.send_email(config, 'to@example.invalid', 'Report subject', 'Private body')
        smtp.assert_called_once_with('smtp.example.invalid', 587, timeout=30)
        self.assertEqual([call[0] for call in client.method_calls], ['starttls', 'login', 'send_message', 'close'])
        context = client.starttls.call_args.kwargs['context']
        self.assertTrue(context.check_hostname)
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        message = client.send_message.call_args.args[0]
        self.assertEqual(message.get_content_type(), 'text/plain')
        self.assertEqual(message['To'], 'to@example.invalid')
        self.assertIsNone(message['Bcc'])
        self.assertEqual(client.send_message.call_args.kwargs['to_addrs'], ['to@example.invalid'])

    def test_failed_starttls_never_proceeds_to_auth_or_delivery(self):
        config = reports.SMTPConfig('smtp.example.invalid', 587, 'username', 'password', 'from@example.invalid', 'starttls')
        client = Mock()
        client.starttls.side_effect = smtplib.SMTPNotSupportedError()
        with patch.object(reports.smtplib, 'SMTP', return_value=client), self.assertRaises(smtplib.SMTPNotSupportedError):
            reports.send_email(config, 'to@example.invalid', 'Report subject', 'Private body')
        client.login.assert_not_called()
        client.send_message.assert_not_called()
        client.close.assert_called_once()

    def test_implicit_ssl_verifies_certificate(self):
        config = reports.SMTPConfig('smtp.example.invalid', 465, 'username', 'password', 'from@example.invalid', 'ssl')
        client = Mock()
        client.send_message.return_value = {}
        with patch.object(reports.smtplib, 'SMTP_SSL', return_value=client) as smtp, patch.object(reports.smtplib, 'SMTP') as plain:
            reports.send_email(config, 'to@example.invalid', 'Report subject', 'Private body')
        self.assertEqual(smtp.call_args.args, ('smtp.example.invalid', 465))
        self.assertTrue(smtp.call_args.kwargs['context'].check_hostname)
        self.assertEqual(smtp.call_args.kwargs['context'].verify_mode, ssl.CERT_REQUIRED)
        plain.assert_not_called()
        client.starttls.assert_not_called()
        client.login.assert_called_once_with('username', 'password')


if __name__ == '__main__':
    unittest.main()
