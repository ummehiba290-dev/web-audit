-- Attach the customer's target website to a paid order.
-- Existing orders remain nullable and cannot be fulfilled without a valid target URL.
alter table public.crypto_orders
  add column if not exists target_url text;

alter table public.crypto_orders
  add constraint crypto_orders_target_url_length
  check (target_url is null or length(target_url) between 8 and 2048);
