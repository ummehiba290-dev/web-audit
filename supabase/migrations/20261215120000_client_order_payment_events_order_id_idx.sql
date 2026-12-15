-- Cover the payment-event foreign key lookup used by order history and webhook diagnostics.
create index if not exists idx_client_order_payment_events_order_id
  on public.client_order_payment_events (order_id);
