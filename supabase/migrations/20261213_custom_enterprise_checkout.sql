-- Allow fixed Core/Growth packages and bounded custom enterprise quotes.
-- Idempotent hardening: remove legacy checks that would still reject CUSTOM_ENTERPRISE.
alter table public.client_orders
  drop constraint if exists client_orders_check,
  drop constraint if exists client_orders_package_type_check,
  drop constraint if exists client_orders_amount_usd_check,
  drop constraint if exists client_orders_package_price_guard,
  drop constraint if exists client_orders_package_type_allowed;

alter table public.client_orders
  add constraint client_orders_package_price_guard check (
    (package_type = 'CORE_AUDIT_FIX' and amount_usd = 199.00)
    or (package_type = 'GROWTH_SUITE' and amount_usd = 499.00)
    or (package_type = 'CUSTOM_ENTERPRISE' and amount_usd >= 1000.00)
  ),
  add constraint client_orders_package_type_allowed check (
    package_type in ('CORE_AUDIT_FIX', 'GROWTH_SUITE', 'CUSTOM_ENTERPRISE')
  );
