# Production readiness and safe activation

## Implemented in this change
- Public checkout form calls the hosted checkout API rather than opening a mailto draft.
- Checkout is fixed to the two allowlisted packages: USD 199 and USD 499.
- Target website URL is validated and persisted with the order.
- Non-public IP literals, localhost, URL credentials and non-HTTP(S) schemes are rejected.
- Turnstile token is required server-side.
- Checkout API and provider IPN use server-side secrets only.
- Checkout is fail-closed unless both `ENABLE_LIVE_CHECKOUT=true` and `FULFILLMENT_WORKER_READY=true`.

## Not yet production-ready
- No real fulfillment worker currently consumes the paid-order queue and completes measurable client work.
- No end-to-end sandbox payment and verified delivery run has been evidenced.
- Client source/hosting authorization is not yet integrated. A public website URL alone does not grant permission to change its code or deploy.
- The static GitHub Pages UI still requires the deployed Vercel API origin and Cloudflare Turnstile public site key.
- Supabase migration and NOWPayments account/credentials must be configured in their respective dashboards.

## Safe activation sequence
1. Deploy the API to a dedicated Vercel project and configure server-side environment variables.
2. Apply both Supabase migrations and verify RLS/service-role access.
3. Configure NOWPayments merchant wallet for USDTBSC and set the IPN callback URL.
4. Configure Turnstile; add the public site key and API URL to the static frontend.
5. Implement the real worker with a leased/idempotent queue claim, real PageSpeed/HTTP diagnostics, authorized repository access, tests, preview deployment, production authorization, email receipt and durable audit logs.
6. Run sandbox tests for valid payment, invalid signature, wrong asset/network, underpayment, duplicate IPN, expired payment, worker retry, email failure and deployment failure.
7. Only then set `FULFILLMENT_WORKER_READY=true`; set `ENABLE_LIVE_CHECKOUT=true` last.

Never store wallet private keys or seed phrases. Never claim an audit fix, deployment, payment or delivery based only on a webhook or Discord message.
