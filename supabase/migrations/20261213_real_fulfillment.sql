-- Metadata for real, verified email delivery after crypto checkout migration.
alter table public.crypto_orders add column if not exists target_url text;
alter table public.crypto_orders add column if not exists delivery_message_id text;
alter table public.crypto_orders add column if not exists delivered_at timestamptz;
alter table public.crypto_orders add column if not exists delivery_error_code text;
create unique index if not exists crypto_orders_delivery_message_id_uidx
 on public.crypto_orders(delivery_message_id) where delivery_message_id is not null;
-- Historical orders may lack target_url; worker skips these instead of fabricating a delivery.
