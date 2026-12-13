-- Canonical paid-order and delivery state for hosted USDT-BEP20 checkout.
-- Apply after the historical crypto_orders migrations. New checkout traffic uses client_orders only.
create extension if not exists pgcrypto;

create table if not exists public.client_orders (
    id uuid primary key default gen_random_uuid(),
    order_id text not null unique,
    client_email text not null check (length(client_email) between 6 and 254 and client_email = lower(trim(client_email))),
    target_url text not null check (length(target_url) between 8 and 2048),
    package_type text not null check (package_type in ('CORE_AUDIT_FIX','GROWTH_SUITE')),
    amount_usd numeric(10,2) not null check (
        (package_type = 'CORE_AUDIT_FIX' and amount_usd = 199.00) or
        (package_type = 'GROWTH_SUITE' and amount_usd = 499.00)
    ),
    pay_currency text not null default 'usdtbsc' check (pay_currency = 'usdtbsc'),
    payment_status text not null default 'PENDING' check (payment_status in
        ('PENDING','WAITING','CONFIRMING','PAID','PARTIALLY_PAID','EXPIRED','FAILED','REFUNDED','REVIEW')),
    provider_payment_id text unique,
    provider_invoice_id text unique,
    invoice_url text,
    txid text,
    payment_verified_at timestamptz,
    delivery_status text not null default 'NOT_QUEUED' check (delivery_status in
        ('NOT_QUEUED','QUEUED','PROCESSING','RETRY','DELIVERED','FAILED_REVIEW')),
    delivery_attempts integer not null default 0 check (delivery_attempts >= 0),
    delivery_lease_until timestamptz,
    report_json jsonb,
    delivery_message_id text unique,
    delivery_sent_at timestamptz,
    delivery_error_code text,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    constraint client_orders_payment_queue_guard check (
        (delivery_status = 'NOT_QUEUED' and payment_status <> 'PAID')
        or (delivery_status in ('QUEUED','PROCESSING','RETRY','DELIVERED','FAILED_REVIEW')
            and payment_status = 'PAID')
    )
);

-- Upgrade path for installations where the proposed client_orders table already exists.
alter table public.client_orders add column if not exists provider_payment_id text;
alter table public.client_orders add column if not exists provider_invoice_id text;
alter table public.client_orders add column if not exists invoice_url text;
alter table public.client_orders add column if not exists delivery_attempts integer not null default 0;
alter table public.client_orders add column if not exists delivery_lease_until timestamptz;
alter table public.client_orders add column if not exists delivery_error_code text;
alter table public.client_orders alter column pay_currency set default 'usdtbsc';
alter table public.client_orders alter column payment_status set default 'PENDING';
alter table public.client_orders alter column delivery_status set default 'NOT_QUEUED';

-- Never trust queue flags or PAID labels created by the former unverified webhook.
-- Existing records are quarantined for reconciliation; only a fresh provider-verified IPN
-- can transition a new/eligible order to PAID and QUEUED.
update public.client_orders
   set payment_status='REVIEW', delivery_status='NOT_QUEUED',
       delivery_lease_until=null, delivery_error_code='legacy_order_requires_reverification'
 where payment_status <> 'REVIEW' or delivery_status <> 'NOT_QUEUED';

do $$ begin
    if not exists (select 1 from pg_constraint where conname='client_orders_payment_status_allowed') then
        alter table public.client_orders add constraint client_orders_payment_status_allowed
        check (payment_status in ('PENDING','WAITING','CONFIRMING','PAID','PARTIALLY_PAID','EXPIRED','FAILED','REFUNDED','REVIEW')) not valid;
    end if;
    if not exists (select 1 from pg_constraint where conname='client_orders_delivery_status_allowed') then
        alter table public.client_orders add constraint client_orders_delivery_status_allowed
        check (delivery_status in ('NOT_QUEUED','QUEUED','PROCESSING','RETRY','DELIVERED','FAILED_REVIEW')) not valid;
    end if;
    if not exists (select 1 from pg_constraint where conname='client_orders_payment_queue_guard') then
        alter table public.client_orders add constraint client_orders_payment_queue_guard
        check ((delivery_status='NOT_QUEUED' and payment_status <> 'PAID')
          or (delivery_status in ('QUEUED','PROCESSING','RETRY','DELIVERED','FAILED_REVIEW') and payment_status='PAID')) not valid;
    end if;
    if not exists (select 1 from pg_constraint where conname='client_orders_package_price_guard') then
        alter table public.client_orders add constraint client_orders_package_price_guard
        check ((package_type='CORE_AUDIT_FIX' and amount_usd=199.00)
          or (package_type='GROWTH_SUITE' and amount_usd=499.00)) not valid;
    end if;
    if not exists (select 1 from pg_constraint where conname='client_orders_pay_currency_guard') then
        alter table public.client_orders add constraint client_orders_pay_currency_guard
        check (pay_currency='usdtbsc') not valid;
    end if;
    if not exists (select 1 from pg_constraint where conname='client_orders_email_normalized_guard') then
        alter table public.client_orders add constraint client_orders_email_normalized_guard
        check (client_email=lower(trim(client_email)) and length(client_email) between 6 and 254) not valid;
    end if;
    if not exists (select 1 from pg_constraint where conname='client_orders_target_url_length_guard') then
        alter table public.client_orders add constraint client_orders_target_url_length_guard
        check (length(target_url) between 8 and 2048) not valid;
    end if;
end $$;

create unique index if not exists client_orders_provider_payment_id_uidx
    on public.client_orders(provider_payment_id) where provider_payment_id is not null;
create unique index if not exists client_orders_provider_invoice_id_uidx
    on public.client_orders(provider_invoice_id) where provider_invoice_id is not null;

create unique index if not exists client_orders_txid_uidx
    on public.client_orders(txid) where txid is not null and txid <> '';
create index if not exists client_orders_paid_queue_idx
    on public.client_orders(delivery_status, created_at)
    where payment_status = 'PAID' and delivery_status in ('QUEUED','RETRY');

create table if not exists public.client_order_payment_events (
    id bigserial primary key,
    provider_payment_id text not null unique,
    order_id text not null references public.client_orders(order_id),
    event_status text not null,
    txid text,
    received_at timestamptz not null default now()
);
alter table public.client_orders enable row level security;
alter table public.client_order_payment_events enable row level security;
revoke all on public.client_orders, public.client_order_payment_events from anon, authenticated, public;
grant all on public.client_orders, public.client_order_payment_events to service_role;

create or replace function public.client_orders_touch_updated_at()
returns trigger language plpgsql set search_path = public as $$
begin new.updated_at = now(); return new; end; $$;
drop trigger if exists client_orders_updated_at on public.client_orders;
create trigger client_orders_updated_at before update on public.client_orders
for each row execute function public.client_orders_touch_updated_at();

-- Only a server-side service-role call, after signed IPN + provider API verification, can queue.
create or replace function public.mark_client_order_paid(
    p_order_id text, p_payment_id text, p_txid text default null
) returns jsonb language plpgsql security definer set search_path = public as $$
declare o public.client_orders%rowtype;
begin
    if coalesce(trim(p_payment_id),'') = '' then raise exception 'missing_provider_payment_id'; end if;
    select * into o from public.client_orders where order_id = p_order_id for update;
    if not found then raise exception 'order_not_found'; end if;

    if o.payment_status = 'PAID' then
        if o.provider_payment_id = p_payment_id then
            return jsonb_build_object('ok',true,'already_processed',true);
        end if;
        raise exception 'order_already_paid_with_different_payment';
    end if;
    if o.payment_status not in ('PENDING','WAITING','CONFIRMING') then
        raise exception 'order_not_payable';
    end if;
    if exists(select 1 from public.client_orders where provider_payment_id = p_payment_id) then
        raise exception 'provider_payment_replayed';
    end if;
    if nullif(trim(p_txid),'') is not null and exists(
        select 1 from public.client_orders where txid = trim(p_txid)
    ) then raise exception 'transaction_hash_replayed'; end if;

    insert into public.client_order_payment_events(provider_payment_id,order_id,event_status,txid)
    values(p_payment_id,p_order_id,'FINISHED',nullif(trim(p_txid),''));
    update public.client_orders set payment_status='PAID',
        provider_payment_id=p_payment_id, txid=nullif(trim(p_txid),''),
        payment_verified_at=now(), delivery_status='QUEUED',
        delivery_error_code=null
    where order_id=p_order_id;
    return jsonb_build_object('ok',true,'already_processed',false,'order_id',p_order_id);
end; $$;

-- Atomic lease: concurrent workers cannot claim the same paid order.
create or replace function public.claim_next_client_order()
returns setof public.client_orders language plpgsql security definer set search_path = public as $$
begin
    return query
    with candidate as (
        select id from public.client_orders
        where payment_status='PAID'
          and (delivery_status in ('QUEUED','RETRY')
               or (delivery_status='PROCESSING' and delivery_lease_until < now()))
        order by created_at
        for update skip locked limit 1
    )
    update public.client_orders o set delivery_status='PROCESSING',
        delivery_attempts=o.delivery_attempts+1,
        delivery_lease_until=now()+interval '15 minutes',
        delivery_error_code=null
    from candidate c where o.id=c.id
    returning o.*;
end; $$;

create or replace function public.mark_client_order_delivered(
    p_id uuid, p_message_id text, p_report jsonb
) returns jsonb language plpgsql security definer set search_path = public as $$
declare n integer;
begin
    update public.client_orders set delivery_status='DELIVERED',
        delivery_message_id=p_message_id, delivery_sent_at=now(),
        report_json=p_report, delivery_lease_until=null, delivery_error_code=null
    where id=p_id and payment_status='PAID' and delivery_status='PROCESSING'
      and delivery_message_id is null and coalesce(trim(p_message_id),'') <> '';
    get diagnostics n = row_count;
    if n <> 1 then raise exception 'delivery_state_conflict'; end if;
    return jsonb_build_object('ok',true,'status','DELIVERED');
end; $$;

create or replace function public.release_client_order_for_retry(
    p_id uuid, p_error_code text
) returns jsonb language plpgsql security definer set search_path = public as $$
begin
    update public.client_orders set delivery_status='RETRY',
        delivery_lease_until=null, delivery_error_code=left(coalesce(p_error_code,'delivery_failed'),80)
    where id=p_id and payment_status='PAID' and delivery_status='PROCESSING'
      and delivery_message_id is null;
    return jsonb_build_object('ok',true);
end; $$;

revoke all on function public.client_orders_touch_updated_at() from public, anon, authenticated;
revoke all on function public.mark_client_order_paid(text,text,text) from public, anon, authenticated;
revoke all on function public.claim_next_client_order() from public, anon, authenticated;
revoke all on function public.mark_client_order_delivered(uuid,text,jsonb) from public, anon, authenticated;
revoke all on function public.release_client_order_for_retry(uuid,text) from public, anon, authenticated;
grant execute on function public.mark_client_order_paid(text,text,text) to service_role;
grant execute on function public.claim_next_client_order() to service_role;
grant execute on function public.mark_client_order_delivered(uuid,text,jsonb) to service_role;
grant execute on function public.release_client_order_for_retry(uuid,text) to service_role;
