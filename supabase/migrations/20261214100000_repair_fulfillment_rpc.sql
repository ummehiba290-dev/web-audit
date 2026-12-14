-- Repair and re-expose the production fulfillment RPC after PostgREST schema-cache drift.
-- Safe to re-run; production queue remains isolated from SANDBOX-* orders.
create or replace function public.claim_next_client_order()
returns setof public.client_orders
language plpgsql
security definer
set search_path = public
as $function$
begin
    return query
    with candidate as (
        select id
          from public.client_orders
         where payment_status = 'PAID'
           and order_id not like 'SANDBOX-%'
           and (
               delivery_status in ('QUEUED', 'RETRY')
               or (delivery_status = 'PROCESSING' and delivery_lease_until < now())
           )
         order by created_at
         for update skip locked
         limit 1
    )
    update public.client_orders as orders
       set delivery_status = 'PROCESSING',
           delivery_attempts = orders.delivery_attempts + 1,
           delivery_lease_until = now() + interval '15 minutes',
           delivery_error_code = null
      from candidate
     where orders.id = candidate.id
    returning orders.*;
end;
$function$;

revoke all on function public.claim_next_client_order() from public, anon, authenticated;
grant execute on function public.claim_next_client_order() to service_role;

-- Ask PostgREST to refresh its function/schema cache after this migration commits.
notify pgrst, 'reload schema';
