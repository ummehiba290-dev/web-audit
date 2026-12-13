# USDT (BEP20) checkout and paid-order queue

## Architecture

1. The client selects a fixed package and enters an email on the hosted checkout UI.
2. The server validates the package allowlist and Cloudflare Turnstile token. Browser code never receives payment-provider or database secrets.
3. The Vercel serverless endpoint creates an order in Supabase, then requests a hosted NOWPayments invoice with `pay_currency=usdtbsc`.
4. NOWPayments sends an IPN to the HTTPS callback. The endpoint verifies the HMAC-SHA512 signature, then fetches the payment directly from NOWPayments using the server-side API key.
5. Only a provider-confirmed `finished` payment with matching order ID, exact USD price, USDT-BSC currency and sufficient amount is accepted.
6. A Supabase transaction changes the order to `DELIVERY_QUEUED` and inserts one unique queue record. Duplicate callbacks cannot create duplicate queue entries.

No wallet private key, seed phrase, or signing key is used or stored. Configure the receiving wallet inside the payment provider dashboard. The selected customer asset/network is USDT on BNB Smart Chain (BEP20), ticker `USDTBSC` / `usdtbsc`.

## Fixed packages

- `CORE_AUDIT_FIX`: USD 199
- `GROWTH_SUITE`: USD 499
- Custom enterprise work is excluded from instant checkout and requires an agreed written scope and quote.

## Required setup before live checkout

### Supabase

Run `supabase/migrations/20261213_crypto_checkout.sql` in the Supabase SQL editor. Keep the service-role key server-side only.

### NOWPayments

Create/verify a merchant account, configure the receiving wallet, enable USDTBSC/BSC, create an API key and IPN secret. Set the IPN callback URL to the deployed HTTPS endpoint `https://YOUR-VERCEL-DOMAIN/api/crypto_checkout`.

### Vercel environment variables

- `NOWPAYMENTS_API_KEY` (secret)
- `NOWPAYMENTS_IPN_SECRET` (secret)
- `SUPABASE_URL`
- `SUPABASE_SERVICE_ROLE_KEY` (secret; never expose to browser)
- `CRYPTO_WEBHOOK_URL` (the HTTPS endpoint above)
- `CHECKOUT_ALLOWED_ORIGIN` (exact public checkout origin, e.g. the production website origin)
- `TURNSTILE_SECRET_KEY` (secret; require a matching public Turnstile site key in the checkout UI)

The deployment must use a Vercel project with the Python serverless function at `api/crypto_checkout.py`. The public checkout page must call this endpoint from the exact configured origin and render only the returned hosted invoice URL.

## Delivery queue boundary

Verified payment creates a durable `DELIVERY_QUEUED` order and a unique queue item. A separate least-privilege fulfillment worker must claim the queue item, generate and test the selected deliverable, deploy it to an order-isolated destination, email the verified client delivery link, and mark the queue row delivered. It must never deploy into a shared production project that overwrites another client's website. Do not mark an order delivered merely because payment is finished.

The current repository does not yet contain the public checkout UI, Supabase project, provider credentials, deployed callback endpoint, or isolated per-order fulfillment worker. Therefore this PR is an integration foundation, not a live payment activation. Keep checkout disabled until all setup and end-to-end sandbox tests pass.
