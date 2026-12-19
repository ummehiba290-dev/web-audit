-- Recreate the package/price invariant that is already applied in production.
-- This migration is safe to re-run and does not alter existing order rows.
alter table public.client_orders
  drop constraint if exists client_orders_package_price_guard;

alter table public.client_orders
  add constraint client_orders_package_price_guard
  check (
    (package_type = 'DIAGNOSTIC_REPORT' and amount_usd = 29.00) or
    (package_type = 'TURNKEY_SPEED_BUNDLE' and amount_usd = 99.00) or
    (package_type = 'ENTERPRISE_MODERNIZATION' and amount_usd = 199.00) or
    (package_type = 'CORE_AUDIT_FIX' and amount_usd = 199.00) or
    (package_type = 'GROWTH_SUITE' and amount_usd = 499.00) or
    (package_type = 'CUSTOM_ENTERPRISE' and amount_usd >= 1000.00)
  );
