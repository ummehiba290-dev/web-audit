-- Strictly isolate production and synthetic sandbox queue claims.
CREATE OR REPLACE FUNCTION public.claim_next_client_order()
RETURNS SETOF public.client_orders
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path TO 'public'
AS $function$
BEGIN
    RETURN QUERY
    WITH candidate AS (
        SELECT id FROM public.client_orders
        WHERE payment_status = 'PAID'
          AND order_id NOT LIKE 'SANDBOX-%'
          AND (delivery_status IN ('QUEUED', 'RETRY')
               OR (delivery_status = 'PROCESSING' AND delivery_lease_until < now()))
        ORDER BY created_at
        FOR UPDATE SKIP LOCKED LIMIT 1
    )
    UPDATE public.client_orders o
    SET delivery_status = 'PROCESSING',
        delivery_attempts = o.delivery_attempts + 1,
        delivery_lease_until = now() + interval '15 minutes',
        delivery_error_code = NULL
    FROM candidate c WHERE o.id = c.id
    RETURNING o.*;
END;
$function$;

CREATE OR REPLACE FUNCTION public.claim_next_sandbox_client_order()
RETURNS SETOF public.client_orders
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path TO 'public'
AS $function$
BEGIN
    RETURN QUERY
    WITH candidate AS (
        SELECT id FROM public.client_orders
        WHERE payment_status = 'PAID'
          AND order_id LIKE 'SANDBOX-%'
          AND (delivery_status IN ('QUEUED', 'RETRY')
               OR (delivery_status = 'PROCESSING' AND delivery_lease_until < now()))
        ORDER BY created_at
        FOR UPDATE SKIP LOCKED LIMIT 1
    )
    UPDATE public.client_orders o
    SET delivery_status = 'PROCESSING',
        delivery_attempts = o.delivery_attempts + 1,
        delivery_lease_until = now() + interval '15 minutes',
        delivery_error_code = NULL
    FROM candidate c WHERE o.id = c.id
    RETURNING o.*;
END;
$function$;

CREATE INDEX IF NOT EXISTS idx_client_orders_live_fulfillment_queue
ON public.client_orders (created_at)
WHERE payment_status = 'PAID'
  AND order_id NOT LIKE 'SANDBOX-%'
  AND delivery_status IN ('QUEUED', 'RETRY', 'PROCESSING');

CREATE INDEX IF NOT EXISTS idx_client_orders_sandbox_fulfillment_queue
ON public.client_orders (created_at)
WHERE payment_status = 'PAID'
  AND order_id LIKE 'SANDBOX-%'
  AND delivery_status IN ('QUEUED', 'RETRY', 'PROCESSING');

-- Queue-claim RPCs are privileged worker operations, not public API actions.
REVOKE ALL ON FUNCTION public.claim_next_client_order() FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.claim_next_sandbox_client_order() FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.claim_next_client_order() TO service_role;
GRANT EXECUTE ON FUNCTION public.claim_next_sandbox_client_order() TO service_role;
