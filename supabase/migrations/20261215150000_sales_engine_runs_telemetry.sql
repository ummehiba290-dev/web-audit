create table if not exists public.sales_engine_runs (
  run_id text primary key,
  created_at timestamptz not null default now(),
  discovered_count integer not null default 0 check (discovered_count >= 0),
  verified_ready_count integer not null default 0 check (verified_ready_count >= 0),
  held_count integer not null default 0 check (held_count >= 0),
  mx_verified_count integer not null default 0 check (mx_verified_count >= 0),
  mx_failed_count integer not null default 0 check (mx_failed_count >= 0),
  emails_sent_count integer not null default 0 check (emails_sent_count >= 0),
  bounces_count integer not null default 0 check (bounces_count >= 0),
  hold_reason_counts jsonb not null default '{}'::jsonb
    check (jsonb_typeof(hold_reason_counts) = 'object')
);
create index if not exists sales_engine_runs_created_at_idx
  on public.sales_engine_runs (created_at desc);
alter table public.sales_engine_runs enable row level security;
revoke all on table public.sales_engine_runs from public, anon, authenticated;
grant select, insert, update on table public.sales_engine_runs to service_role;
