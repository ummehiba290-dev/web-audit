# Ummehiba Enterprises — Global Web Audit & Agency Engine

A combined public website-audit funnel and global B2B software-services sales workflow.

## What the system does

- Public website portal uses real Google PageSpeed Insights mobile performance and SEO measurements; unavailable measurements are shown as unavailable, never replaced with invented scores.
- Global B2B discovery uses sourced business domains and published business contact addresses. Guessed `contact@` addresses are not generated.
- Email checks validate address syntax, company-domain relationship and DNS/MX evidence. **MX is not proof that a mailbox exists or that a message will reach the inbox.** SMTP probing is not used as a mailbox-existence guarantee.
- CRM records attempted/sent contacts, processed replies, opt-outs, bounces and deal stages. Previously contacted and suppressed addresses are not sent another first-contact campaign email.
- Compliance is fail-closed: verified recipient-country evidence, supported country policy, operator country allowlist, real verified sender mailing address, applicable consent/LIA evidence, and STOP suppression are required.
- Up to 2 first-contact emails per run (maximum 24 per rolling 24 hours across 12 scheduled run opportunities). Scheduled workflow is configured for 12 run opportunities/day (every 2 hours); GitHub may delay or skip scheduled starts.
- Daily volume ramps gradually: 6/day warm-up, then 10, 15 and up to 24/day only after sustained sending volume and acceptable observed bounce/opt-out rates. This is a ceiling, not a guaranteed quota. A poor signal freezes the sender at warm-up.
- Safe AI client replies may answer questions and qualify requirements. The agent cannot accept binding scope/contract terms, invent pricing or deadlines, issue invoices, or send payment instructions.
- A payment-stage message creates a private Discord red alert. Scope, quotation, delivery commitment and payment confirmation remain human-controlled.
- Optional public crypto receiving-wallet details may be shown in the private Discord payment alert only. No private key or seed phrase is accepted or stored. A wallet address alone does not prove payment; verify the correct network and transaction before marking a deal paid.
- The developer agent can generate a constrained client project and create a preview. Production deployment requires the configured GitHub environment approval; it is not silently published.

## Required GitHub Actions secrets

- `ENABLE_AUTONOMOUS_OUTREACH` — set to `true` only after every production preflight check is ready.
- `GMAIL_USER`, `GMAIL_APP_PASSWORD`
- `SERPAPI_API_KEY`
- `GEMINI_API_KEY` (or `GEMINI_KEY`)
- `CRM_ENCRYPTION_KEY`
- `BUSINESS_POSTAL_ADDRESS` — genuine, usable sender postal address.

## Required GitHub Actions variables

- `BUSINESS_POSTAL_ADDRESS_VERIFIED=true` only after verifying the address.
- `OUTREACH_APPROVED_COUNTRIES` — explicit country allowlist; no wildcard.
- UK campaign LIA sign-off, where applicable: `UK_B2B_LIA_POLICY_APPROVED`, `UK_B2B_LIA_REVIEWER`, `UK_B2B_LIA_REVIEWED_AT`.
- Optional private Discord payment-alert wallet details: `CRYPTO_WALLET_ADDRESS`, `CRYPTO_NETWORK`, `CRYPTO_ASSET`. Use a public receiving address only; never add private keys or seed phrases.

## Discord

Configure `DISCORD_BOSS_WEBHOOK` and/or `DEAL_LOCK_WEBHOOK`. Each run reports actual CRM/send counts, search usage, newly discovered prospects, inbound replies, bounces, daily ramp status and deals awaiting human payment review. A failed cycle attempts a separate failure alert.

## Client delivery setup

The `Autonomous Client Preview & Approved Deployment` workflow can generate a constrained website from a client brief, run validation, deploy a Vercel preview and request production approval through the `client-production` GitHub environment. Configure `GEMINI_API_KEY`, `VERCEL_TOKEN`, `VERCEL_ORG_ID`, and the client-specific Vercel project ID. Production deployment is not an automatic payment-verification action.

## Run modes

- `agency.yml`: scheduled every 2 hours and manually selectable audit, preflight, delivery-test or production mode. Scheduled sends remain disabled unless the live secret is explicitly enabled and preflight succeeds.
- `audit_engine.yml`: manual diagnostics-only workflow.
- `client-delivery.yml`: manual client preview and gated production delivery.

## Local tests

```bash
python -m pip install -r requirements.txt
python -m unittest discover -s tests -p "test_*.py" -v
python audit_hunter.py --targets audit_targets.txt
```

## Honest operating limits

No system can guarantee clients, replies, inbox placement, deals, revenue or uninterrupted 24/7 execution. GitHub Actions schedules are best-effort. Public webmail/DNS checks do not confirm mailbox existence. Only actual SMTP success is counted as sent; only a verified inbound reply is counted as a reply.

## USDT-BEP20 checkout: deployment gate (not live by default)

The hosted checkout API and public checkout form are prepared, but payment creation is fail-closed until the real fulfillment worker is deployed and passes end-to-end tests.

Required Vercel server-side environment variables:
- `NOWPAYMENTS_API_KEY`
- `NOWPAYMENTS_IPN_SECRET`
- `SUPABASE_URL`
- `SUPABASE_SERVICE_ROLE_KEY`
- `CRYPTO_WEBHOOK_URL` (the exact HTTPS API callback URL)
- `CHECKOUT_ALLOWED_ORIGIN` (the exact GitHub Pages origin)
- `TURNSTILE_SECRET_KEY` (recommended; if omitted, checkout uses a honeypot plus a durable Supabase IP rate limit of 8 attempts per 15 minutes; apply the checkout rate-limit migration first)
- `ENABLE_LIVE_CHECKOUT=true` only after production verification
- `FULFILLMENT_WORKER_READY=true` only after the real worker has passed sandbox payment, queue, delivery and failure-recovery tests

Public frontend configuration in `index.html`:
- Replace `YOUR-WEB-AUDIT-VERCEL-DOMAIN` with the deployed API origin.
- Replace `REPLACE_WITH_CLOUDFLARE_TURNSTILE_SITE_KEY` with the public Turnstile site key.

Before accepting money:
1. Apply `supabase/migrations/20261213_canonical_client_orders.sql` to create the canonical, service-role-only `client_orders` table. The earlier `crypto_orders` migrations are legacy and are no longer used by the hosted checkout or fulfillment worker.
2. Configure NOWPayments for USDT on BNB Smart Chain (BEP20 / `usdtbsc`).
3. Configure Cloudflare Turnstile and exact-origin CORS.
4. Implement and test a real worker. Payment verification currently creates a durable queue item; it does not itself modify or deploy a client website.
5. Require the client to authorize the source repository and hosting project before any code change or production deployment. Never ask for passwords, private keys or seed phrases in chat.

A payment is not a delivered service. Only mark an order delivered after the real work, QA, deployment (where authorized), and client email delivery have each been verified.


## Option B — five-file turnkey delivery

After the payment is verified as PAID, the fulfillment worker prepares and emails an in-memory-built ZIP containing exactly:
- `audit-report.html` — interactive audit report.
- `critical-speed.css` — reviewable CSS optimization candidate.
- `defer-loader.js` — optional JavaScript source helper; it loads only assets explicitly marked by the site owner.
- `image-optimization-guide.md` — WebP/AVIF and responsive image guidance.
- `README.txt` — installation and staging instructions.

Option B is a file-only, non-invasive handoff. The client is never asked for GitHub, Vercel, cPanel, FTP, SSH, or hosting credentials. The JavaScript file is source code (not an OS executable); it is not installed or run by the worker. The ZIP rejects OS-level executables and scans generated deliverables and delivery email for phone-number and WhatsApp contact leaks.

The delivery email uses the canonical sign-off, UK postal address, advertisement notice, and STOP opt-out text. SMTP acceptance is recorded only after Gmail accepts the message; it does not prove inbox placement or opening.

## Real audit and verified fulfillment worker

The fulfillment worker now:
- Calls Google PageSpeed Insights Lighthouse on mobile and records the returned performance/SEO scores, LCP, server-response-time (TTFB proxy) and failed SEO audits. Missing metrics remain unavailable.
- Fetches bounded same-origin CSS/JS assets from the public website, minifies CSS and JavaScript, and packages the actual report, asset manifest and Website JSON-LD candidate into a per-order ZIP.
- Sends the ZIP as an email attachment through Gmail SMTP. The worker records a generated RFC Message-ID only after SMTP accepts the recipient; it marks the database order DELIVERED only after the Supabase update returns the matching Message-ID and DELIVERED state.
- Does not modify or deploy the client's live site. Option B is a file-only bundle and does not require client credentials or live-site access.

Apply `supabase/migrations/20261213_canonical_client_orders.sql` in Supabase before configuring the worker. The checkout API and worker both use `public.client_orders`; no `crypto_orders` queue is read. Set GitHub Actions secrets `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, `GMAIL_SMTP_USER` / `GMAIL_SMTP_APP_PASSWORD` (or legacy `GMAIL_USER` / `GMAIL_APP_PASSWORD`), and optionally `PAGESPEED_API_KEY`. Set repository variable `FULFILLMENT_WORKER_READY=true` only after applying migrations and completing an end-to-end sandbox order. The worker schedule is every 10 minutes and remains gated by that variable; manual dispatch requires the same credentials.

Important: SMTP acceptance plus a valid Message-ID proves the sending server accepted the message, not that the recipient opened it or that it reached the inbox. The database status means SMTP accepted the message and the delivery record was verified, not that live-site deployment occurred.
