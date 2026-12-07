-- Stockroom maintenance jobs for Supabase Cron.
-- Apply only after Stockroom's SQLite schema has been migrated to Supabase
-- Postgres and the `sessions` and `login_attempts` tables exist with the
-- columns used below. This is useful cleanup; it is not an uptime guarantee.

create extension if not exists pg_cron with schema pg_catalog;

-- Remove expired sessions once a day. The app stores expiry as Unix seconds.
select cron.schedule(
  'stockroom-clean-expired-sessions',
  '17 3 * * *',
  $$delete from public.sessions
    where expires_at < extract(epoch from now())::bigint$$
);

-- Remove login-throttle entries only after their 15-minute failure window
-- and any temporary block have both passed. Deleting blocked_until=0 rows
-- immediately would reset the app's failed-login counter and weaken throttling.
select cron.schedule(
  'stockroom-clean-login-attempts',
  '27 3 * * *',
  $$delete from public.login_attempts
    where window_start < extract(epoch from now())::bigint - 900
      and blocked_until < extract(epoch from now())::bigint$$
);
