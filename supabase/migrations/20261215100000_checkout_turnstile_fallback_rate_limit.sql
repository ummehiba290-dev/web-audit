-- Durable fallback checkout rate limiting when Turnstile is not configured.
-- Raw client IPs are never stored; the API sends a keyed SHA-256 digest.
create table if not exists public.checkout_rate_limits (
  ip_hash text primary key,
  window_started_at timestamptz not null default now(),
  request_count integer not null default 0,
  constraint checkout_rate_limits_hash_format check (ip_hash ~ '^[0-9a-f]{64}$'),
  constraint checkout_rate_limits_count_nonnegative check (request_count >= 0)
);

alter table public.checkout_rate_limits enable row level security;
revoke all on table public.checkout_rate_limits from anon, authenticated;
grant all on table public.checkout_rate_limits to service_role;

create or replace function public.consume_checkout_rate_limit(
  p_ip_hash text,
  p_limit integer default 20,
  p_window_seconds integer default 900
)
returns boolean
language plpgsql
security invoker
set search_path = pg_catalog, public
as $$
declare
  v_count integer;
begin
  if p_ip_hash is null or p_ip_hash !~ '^[0-9a-f]{64}$'
     or p_limit < 1 or p_limit > 100
     or p_window_seconds < 60 or p_window_seconds > 86400 then
    raise exception 'Invalid checkout rate-limit arguments';
  end if;

  -- Serialize concurrent requests for the same digest before incrementing.
  perform pg_advisory_xact_lock(hashtextextended(p_ip_hash, 0));

  insert into public.checkout_rate_limits (ip_hash, window_started_at, request_count)
  values (p_ip_hash, now(), 1)
  on conflict (ip_hash) do update
    set window_started_at = case
          when public.checkout_rate_limits.window_started_at <= now() - make_interval(secs => p_window_seconds)
          then now() else public.checkout_rate_limits.window_started_at end,
        request_count = case
          when public.checkout_rate_limits.window_started_at <= now() - make_interval(secs => p_window_seconds)
          then 1 else public.checkout_rate_limits.request_count + 1 end
  returning request_count into v_count;

  return v_count <= p_limit;
end;
$$;

revoke all on function public.consume_checkout_rate_limit(text, integer, integer) from public, anon, authenticated;
grant execute on function public.consume_checkout_rate_limit(text, integer, integer) to service_role;
