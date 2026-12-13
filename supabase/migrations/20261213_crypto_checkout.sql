-- Persistent, idempotent order and paid-delivery queue for USDT-BEP20 checkout.
-- Run in the Supabase SQL editor before enabling the Vercel API.
create extension if not exists pgcrypto;

create table if not exists public.crypto_orders (
    id uuid primary key,
    client_email text not null,
    package_code text not null check (package_code in ('CORE_AUDIT_FIX', 'GROWTH_SUITE')),
    amount_usd numeric(12,2) not null check (amount_usd > 0),
    payment_network text not null check (payment_network = 'BEP20'),
    payment_currency text not null check (payment_currency = 'usdtbsc'),
    status text not null default 'CREATING' check (status in (
        'CREATING', 'AWAITING_PAYMENT', 'PAYMENT_SETUP_FAILED',
        'PAID', 'DELIVERY_QUEUED', 'DELIVERED', 'REFUND_REVIEW'
    )),
    provider_invoice_id text unique,
    provider_payment_id text unique,
    invoice_url text,
    paid_tx_id text,
    paid_at timestamptz,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create table if not exists public.crypto_delivery_queue (
    id uuid primary key default gen_random_uuid(),
    order_id uuid not null unique references public.crypto_orders(id),
    status text not null default 'QUEUED' check (status in ('QUEUED', 'CLAIMED', 'DELIVERED', 'FAILED_REVIEW')),
    attempts integer not null default 0 check (attempts >= 0),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create index if not exists crypto_orders_status_created_idx
    on public.crypto_orders(status, created_at);
create index if not exists crypto_delivery_queue_status_created_idx
    on public.crypto_delivery_queue(status, created_at);

alter table public.crypto_orders enable row level security;
alter table public.crypto_delivery_queue enable row level security;
revoke all on public.crypto_orders from anon, authenticated;
revoke all on public.crypto_delivery_queue from anon, authenticated;
grant all on public.crypto_orders to service_role;
grant all on public.crypto_delivery_queue to service_role;

create or replace function public.mark_crypto_order_paid(
    p_order_id uuid,
    p_payment_id text,
    p_tx_id text default ''
) returns jsonb
language plpgsql
security definer
set search_path = public
as $$
declare
    changed_id uuid;
begin
    update public.crypto_orders
       set status = 'PAID',
           provider_payment_id = p_payment_id,
           paid_tx_id = nullif(p_tx_id, ''),
           paid_at = now(),
           updated_at = now()
     where id = p_order_id
       and status = 'AWAITING_PAYMENT'
       and (provider_payment_id is null or provider_payment_id = p_payment_id)
    returning id into changed_id;

    if changed_id is null then
        return jsonb_build_object('ok', true, 'already_processed', true);
    end if;

    insert into public.crypto_delivery_queue(order_id, status)
    values (changed_id, 'QUEUED')
    on conflict (order_id) do nothing;

    update public.crypto_orders
       set status = 'DELIVERY_QUEUED', updated_at = now()
     where id = changed_id;

    return jsonb_build_object('ok', true, 'already_processed', false, 'order_id', changed_id);
end;
$$;

revoke all on function public.mark_crypto_order_paid(uuid, text, text) from public, anon, authenticated;
grant execute on function public.mark_crypto_order_paid(uuid, text, text) to service_role;
