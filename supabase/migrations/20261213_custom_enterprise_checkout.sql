-- Allow a bounded custom enterprise quote after written scope agreement.
alter table public.client_orders drop constraint if exists client_orders_package_price_guard;
alter table public.client_orders drop constraint if exists client_orders_package_type_check;
alter table public.client_orders drop constraint if exists client_orders_amount_usd_check;
alter table public.client_orders
  add constraint client_orders_package_price_guard check (
    (package_type='CORE_AUDIT_FIX' and amount_usd=199.00)
    or (package_type='GROWTH_SUITE' and amount_usd=499.00)
    or (package_type='CUSTOM_ENTERPRISE' and amount_usd between 1000.00 and 4500.00)
  );
alter table public.client_orders
  add constraint client_orders_package_type_allowed check (
    package_type in ('CORE_AUDIT_FIX','GROWTH_SUITE','CUSTOM_ENTERPRISE')
  );
