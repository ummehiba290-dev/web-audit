import { createHash, randomUUID } from 'node:crypto';
import { normalizeSupabaseBase } from './supabase-url.mjs';

// Vercel Node.js serverless function for USDT-BEP20 invoice creation.
// All responses, including failures and preflight, carry CORS headers.
const ALLOWED_PACKAGES = Object.freeze({
  DIAGNOSTIC_REPORT: 29,
  TURNKEY_SPEED_BUNDLE: 99,
  ENTERPRISE_MODERNIZATION: 199,
  // Legacy package identifiers remain accepted for existing outstanding quotes.
  CORE_AUDIT_FIX: 199,
  GROWTH_SUITE: 499,
});
const PAYMENT_CURRENCY = 'usdtbsc';
const MAX_BODY_BYTES = 16000;
const ALLOWED_ORIGINS = new Set(['https://ummehiba290-dev.github.io']);

// Keep the invoice request deterministic: the customer must pay USDT on BNB Smart Chain.
function buildInvoicePayload(amount, orderId, callback, description) {
  return {
    price_amount: amount,
    price_currency: 'usd',
    pay_currency: PAYMENT_CURRENCY,
    ipn_callback_url: callback,
    order_id: orderId,
    order_description: description,
    is_fixed_rate: true,
    is_fee_paid_by_user: true,
  };
}

function isUsdtBscWalletConfigurationError(error) {
  const detail = [error?.message, JSON.stringify(error?.upstream?.response || {})].join(' ');
  return /(?:usdtbsc|bep.?20|payout.?wallet|wallet).{0,100}(?:not configured|not set|missing|unsupported|invalid)|(?:not configured|not set|missing|unsupported|invalid).{0,100}(?:usdtbsc|bep.?20|payout.?wallet|wallet)/i.test(detail);
}

function cors(res, origin = '') {
  const allowed = !origin || ALLOWED_ORIGINS.has(origin);
  if (origin && allowed) res.setHeader('Access-Control-Allow-Origin', origin);
  res.setHeader('Access-Control-Allow-Methods', 'POST, OPTIONS');
  res.setHeader('Access-Control-Allow-Headers', 'Content-Type, X-Turnstile-Token, Authorization, X-Nowpayments-Sig');
  res.setHeader('Access-Control-Max-Age', '600');
  res.setHeader('Cache-Control', 'no-store');
  res.setHeader('Vary', 'Origin');
  return allowed;
}

function reply(res, status, payload) {
  return res.status(status).json(payload);
}

function parseBody(req) {
  if (req.body && typeof req.body === 'object' && !Buffer.isBuffer(req.body)) return req.body;
  const raw = Buffer.isBuffer(req.body) ? req.body.toString('utf8') : String(req.body || '');
  if (!raw || Buffer.byteLength(raw) > MAX_BODY_BYTES) throw Object.assign(new Error('Request body is missing or too large.'), { statusCode: 400 });
  try {
    const value = JSON.parse(raw);
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error();
    return value;
  } catch (_) {
    throw Object.assign(new Error('A valid JSON object is required.'), { statusCode: 400 });
  }
}

function validatePayload(body) {
  if (body.website) throw Object.assign(new Error('Request rejected.'), { statusCode: 400 });
  const email = String(body.email || '').trim().toLowerCase();
  if (email.length > 254 || !/^[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+$/.test(email)) {
    throw Object.assign(new Error('A valid client email is required.'), { statusCode: 400 });
  }
  const targetUrl = String(body.target_url || '').trim();
  let parsed;
  try { parsed = new URL(/^https?:\/\//i.test(targetUrl) ? targetUrl : 'https://' + targetUrl); }
  catch (_) { throw Object.assign(new Error('A valid public website URL is required.'), { statusCode: 400 }); }
  if (!['http:', 'https:'].includes(parsed.protocol) || !parsed.hostname.includes('.') ||
      parsed.username || parsed.password || parsed.hostname === 'localhost' ||
      /^(?:\d{1,3}\.){3}\d{1,3}$/.test(parsed.hostname) ||
      parsed.hostname.endsWith('.local') || parsed.hostname.endsWith('.internal')) {
    throw Object.assign(new Error('A valid public website URL is required.'), { statusCode: 400 });
  }

  const code = String(body.package || '').trim().toUpperCase();
  let amount = ALLOWED_PACKAGES[code];
  if (code === 'CUSTOM_ENTERPRISE') {
    amount = Number(body.custom_amount_usd);
    if (!Number.isFinite(amount) || amount < 1000 || amount > 99999999.99 || Math.round(amount * 100) !== amount * 100) {
      throw Object.assign(new Error('Custom project checkout must be an agreed amount of at least $1,000.'), { statusCode: 400 });
    }
  } else if (!amount) {
    throw Object.assign(new Error('Unknown package. Choose one of the published AuditOS package tiers.'), { statusCode: 400 });
  }
  return { email, targetUrl: parsed.toString(), code, amount };
}

async function fetchJson(url, options = {}) {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 15000);
  try {
    const response = await fetch(url, { ...options, signal: controller.signal });
    const raw = await response.text();
    let data = {};
    try { data = raw ? JSON.parse(raw) : {}; }
    catch (_) { data = raw ? { raw: raw.slice(0, 2000) } : {}; }
    if (!response.ok) {
      const message = data.message || data.error || data.errors?.[0]?.message ||
        ('Upstream service returned HTTP ' + response.status);
      const service = (() => { try { return new URL(url).hostname; } catch (_) { return 'upstream'; } })();
      throw Object.assign(new Error(String(message).slice(0, 300)), {
        statusCode: 502,
        upstream: { service, status: response.status, response: data },
      });
    }
    return data;
  } finally {
    clearTimeout(timeout);
  }
}

// Turnstile fallback never bypasses abuse controls: it must consume the
// durable per-IP slot before any order or invoice side effect.
async function consumeCheckoutRateLimit(remoteIp) {
  if (!remoteIp) throw Object.assign(new Error('Unable to verify the client network. Please retry.'), {
    statusCode: 503, code: 'CHECKOUT_RATE_LIMIT_UNAVAILABLE',
  });
  const serviceKey = String(process.env.SUPABASE_SERVICE_ROLE_KEY || '').trim();
  if (!serviceKey) throw Object.assign(new Error('Checkout rate-limit service is not configured.'), {
    statusCode: 503, code: 'CHECKOUT_RATE_LIMIT_UNAVAILABLE',
  });
  const ipHash = createHash('sha256').update(serviceKey).update(':').update(remoteIp).digest('hex');
  let allowed;
  try {
    allowed = await supabaseRequest('POST', 'rpc/consume_checkout_rate_limit', {
      p_ip_hash: ipHash,
      p_limit: 20,
      p_window_seconds: 900,
    });
  } catch (_) {
    // Fail closed if the abuse-control service is unavailable; never issue an
    // unmetered invoice when both Turnstile and the durable limiter are down.
    throw Object.assign(new Error('Checkout rate-limit service is temporarily unavailable. Please retry.'), {
      statusCode: 503, code: 'CHECKOUT_RATE_LIMIT_UNAVAILABLE',
    });
  }
  if (allowed !== true) throw Object.assign(new Error('Too many checkout attempts from this network. Please wait 15 minutes and retry.'), { statusCode: 429 });
}

async function verifyTurnstile(token, remoteIp) {
  const secret = String(process.env.TURNSTILE_SECRET_KEY || '').trim();
  // No configured secret or no browser token: use the durable IP limiter.
  // An explicitly invalid token remains a hard 403, not a fallback bypass.
  if (!secret || !token) return consumeCheckoutRateLimit(remoteIp);
  const form = new URLSearchParams({ secret, response: token });
  if (remoteIp) form.set('remoteip', remoteIp);
  let result;
  try {
    result = await fetchJson('https://challenges.cloudflare.com/turnstile/v0/siteverify', {
      method: 'POST',
      headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
      body: form.toString(),
    });
  } catch (_) {
    // Cloudflare outage is handled by the same durable rate limiter.
    return consumeCheckoutRateLimit(remoteIp);
  }
  if (!result.success) throw Object.assign(new Error('Security verification failed. Please retry.'), { statusCode: 403 });
  // Turnstile is an additional challenge, not a replacement for the durable
  // per-IP request budget. Every successful checkout attempt consumes one slot.
  return consumeCheckoutRateLimit(remoteIp);
}

async function supabaseRequest(method, table, payload, query = '') {
  // Accept either the project root URL or a URL that accidentally already
  // contains /rest/v1 (including duplicated suffixes and trailing slashes).
  const base = normalizeSupabaseBase(process.env.SUPABASE_URL);
  const key = String(process.env.SUPABASE_SERVICE_ROLE_KEY || '').trim();
  if (!base || !key) throw new Error('Supabase payment database is not configured.');
  const supabaseUrl = base;
  const url = `${supabaseUrl}/rest/v1/${table}` + (query ? '?' + query : '');
  return fetchJson(url, {
    method,
    headers: {
      apikey: key,
      Authorization: 'Bearer ' + key,
      'Content-Type': 'application/json',
      Prefer: 'return=representation',
    },
    ...(payload === undefined ? {} : { body: JSON.stringify(payload) }),
  });
}

export default async function handler(req, res) {
  const origin = String(req.headers?.origin || req.headers?.Origin || '').trim();
  if (!cors(res, origin)) return reply(res, 403, { success: false, error: 'Origin is not allowed.' });
  if (req.method === 'OPTIONS') return res.status(200).end();
  if (req.method !== 'POST') return reply(res, 405, { success: false, error: 'Method not allowed. Use POST.' });

  let orderId = null;
  try {
    const body = parseBody(req);
    if (body.action === 'preflight') {
      const requestedPackage = String(body.package || '').trim().toUpperCase();
      const packageCode = requestedPackage === '29' ? 'DIAGNOSTIC_REPORT' :
        requestedPackage === '99' ? 'TURNKEY_SPEED_BUNDLE' :
        requestedPackage === '199' ? 'ENTERPRISE_MODERNIZATION' :
        requestedPackage === '499' ? 'GROWTH_SUITE' : requestedPackage;
      const packageValid = Object.prototype.hasOwnProperty.call(ALLOWED_PACKAGES, packageCode);
      const turnstileSecret = Boolean(String(process.env.TURNSTILE_SECRET_KEY || '').trim());
      const turnstileSiteKey = String(process.env.TURNSTILE_SITE_KEY || '').trim();
      const coreCredentialsReady = Boolean(
        String(process.env.NOWPAYMENTS_API_KEY || '').trim() &&
        String(process.env.NOWPAYMENTS_IPN_SECRET || '').trim() &&
        normalizeSupabaseBase(process.env.SUPABASE_URL) &&
        String(process.env.SUPABASE_SERVICE_ROLE_KEY || '').trim()
      );
      const explicitlyDisabled = (name) => ['false', '0', 'no'].includes(
        String(process.env[name] || '').trim().toLowerCase()
      );
      const readiness = {
        nowpayments_api_key: Boolean(String(process.env.NOWPAYMENTS_API_KEY || '').trim()),
        nowpayments_ipn_secret: Boolean(String(process.env.NOWPAYMENTS_IPN_SECRET || '').trim()),
        crypto_webhook_url: /^https:\/\//i.test(String(process.env.CRYPTOWEBHOOK_URL || process.env.CRYPTO_WEBHOOK_URL || 'https://web-audit-pi.vercel.app/api/payment-webhook').trim()),
        supabase_url: Boolean(normalizeSupabaseBase(process.env.SUPABASE_URL)),
        supabase_service_role_key: Boolean(String(process.env.SUPABASE_SERVICE_ROLE_KEY || '').trim()),
        live_checkout_enabled: coreCredentialsReady && !explicitlyDisabled('ENABLE_LIVE_CHECKOUT'),
        fulfillment_worker_ready: coreCredentialsReady && !explicitlyDisabled('FULFILLMENT_WORKER_READY'),
        turnstile_secret_key: turnstileSecret,
        turnstile_site_key: Boolean(turnstileSiteKey && !turnstileSiteKey.startsWith('REPLACE_')),
        turnstile_fallback: !turnstileSecret || !turnstileSiteKey || turnstileSiteKey.startsWith('REPLACE_'),
      };
      readiness.missing_variables = [];
      if (!readiness.nowpayments_api_key) readiness.missing_variables.push('NOWPAYMENTS_API_KEY');
      if (!readiness.nowpayments_ipn_secret) readiness.missing_variables.push('NOWPAYMENTS_IPN_SECRET');
      if (!readiness.supabase_url) readiness.missing_variables.push('SUPABASE_URL');
      if (!readiness.supabase_service_role_key) readiness.missing_variables.push('SUPABASE_SERVICE_ROLE_KEY');
      if (!readiness.crypto_webhook_url) readiness.missing_variables.push('CRYPTO_WEBHOOK_URL (valid HTTPS URL)');
      let supabaseRpc = false;
      if (readiness.supabase_url && readiness.supabase_service_role_key) {
        const probeHash = createHash('sha256').update('auditos-preflight:').update(randomUUID()).digest('hex');
        const result = await supabaseRequest('POST', 'rpc/consume_checkout_rate_limit', {
          p_ip_hash: probeHash, p_limit: 20, p_window_seconds: 900,
        });
        supabaseRpc = result === true;
      }
      const requiredReady = coreCredentialsReady && readiness.crypto_webhook_url &&
        readiness.live_checkout_enabled && readiness.fulfillment_worker_ready;
      return reply(res, 200, {
        success: packageValid && supabaseRpc && requiredReady,
        mode: 'SAFE_PREFLIGHT', chargeable: false, order_created: false, nowpayments_called: false,
        package: { code: packageCode, amount_usd: packageValid ? ALLOWED_PACKAGES[packageCode] : null, valid: packageValid },
        supabase: { connectivity: supabaseRpc, consume_checkout_rate_limit: supabaseRpc },
        readiness,
      });
    }
    if (body.action !== 'create') throw Object.assign(new Error('Unsupported checkout action.'), { statusCode: 400 });
    const values = validatePayload(body);
    const explicitlyDisabled = (name) => ['false', '0', 'no'].includes(
      String(process.env[name] || '').trim().toLowerCase()
    );
    if (explicitlyDisabled('ENABLE_LIVE_CHECKOUT')) {
      throw Object.assign(new Error('Live checkout is disabled by the emergency kill-switch.'), { statusCode: 503, code: 'LIVE_CHECKOUT_DISABLED' });
    }
    if (explicitlyDisabled('FULFILLMENT_WORKER_READY')) {
      throw Object.assign(new Error('Fulfillment is explicitly marked not ready; live checkout is paused.'), { statusCode: 503, code: 'FULFILLMENT_NOT_READY' });
    }
    const apiKey = String(process.env.NOWPAYMENTS_API_KEY || '').trim();
    const ipnSecret = String(process.env.NOWPAYMENTS_IPN_SECRET || '').trim();
    const callback = String(process.env.CRYPTOWEBHOOK_URL || process.env.CRYPTO_WEBHOOK_URL || 'https://web-audit-pi.vercel.app/api/payment-webhook').trim();
    const supabaseUrl = normalizeSupabaseBase(process.env.SUPABASE_URL);
    const supabaseKey = String(process.env.SUPABASE_SERVICE_ROLE_KEY || '').trim();
    let callbackValid = false;
    try { const parsedCallback = new URL(callback); callbackValid = parsedCallback.protocol === 'https:' && Boolean(parsedCallback.hostname); } catch (_) {}
    const missing = [];
    if (!apiKey) missing.push('NOWPAYMENTS_API_KEY');
    if (!ipnSecret) missing.push('NOWPAYMENTS_IPN_SECRET');
    if (!supabaseUrl) missing.push('SUPABASE_URL');
    if (!supabaseKey) missing.push('SUPABASE_SERVICE_ROLE_KEY');
    if (!callbackValid) missing.push('CRYPTO_WEBHOOK_URL (valid HTTPS URL)');
    if (missing.length) throw Object.assign(new Error('Checkout configuration incomplete: ' + missing.join(', ')), { statusCode: 503, code: 'MISSING_CHECKOUT_CONFIG', missing_variables: missing });
    await verifyTurnstile(String(body.turnstile_token || ''), String(req.headers['x-forwarded-for'] || '').split(',')[0].trim());

    orderId = randomUUID();
    await supabaseRequest('POST', 'client_orders', {
      order_id: orderId,
      client_email: values.email,
      target_url: values.targetUrl,
      package_type: values.code,
      amount_usd: values.amount.toFixed(2),
      pay_currency: PAYMENT_CURRENCY,
      payment_status: 'PENDING',
      delivery_status: 'NOT_QUEUED',
    });

    try {
      const invoice = await fetchJson('https://api.nowpayments.io/v1/invoice', {
        method: 'POST',
        headers: { 'x-api-key': apiKey, 'Content-Type': 'application/json' },
        body: JSON.stringify(buildInvoicePayload(
          values.amount, orderId, callback,
          'Ummehiba Enterprises ' + values.code.replace(/_/g, ' ')
        )),
      });
      const invoiceId = String(invoice.id || '').trim();
      const invoiceUrl = String(invoice.invoice_url || '').trim();
      let invoiceHost = '';
      try { invoiceHost = new URL(invoiceUrl).hostname; } catch (_) {}
      if (!invoiceId || !invoiceUrl.startsWith('https://') || !['nowpayments.io', 'nowpayments.com'].includes(invoiceHost)) {
        throw new Error('NOWPayments did not return a valid hosted invoice URL.');
      }
      await supabaseRequest('PATCH', 'client_orders', {
        provider_invoice_id: invoiceId,
        invoice_url: invoiceUrl,
        payment_status: 'WAITING',
      }, 'order_id=eq.' + encodeURIComponent(orderId));
      return reply(res, 200, {
        success: true, ok: true, order_id: orderId,
        invoice_url: invoiceUrl, amount_usd: values.amount.toFixed(2),
        asset: 'USDT', currency: PAYMENT_CURRENCY, network: 'BEP20',
      });
    } catch (providerError) {
      if (isUsdtBscWalletConfigurationError(providerError)) {
        providerError.message = 'NOWPAYMENTS_USDTBSC_WALLET_NOT_CONFIGURED: NOWPayments rejected USDT on BNB Smart Chain (usdtbsc). Configure and enable the USDT-BEP20 payout wallet/network in the NOWPayments merchant dashboard, then retry.';
        providerError.code = 'NOWPAYMENTS_USDTBSC_WALLET_NOT_CONFIGURED';
        providerError.statusCode = 502;
      }
      try {
        await supabaseRequest('PATCH', 'client_orders', { payment_status: 'FAILED' },
          'order_id=eq.' + encodeURIComponent(orderId));
      } catch (_) {}
      throw providerError;
    }
  } catch (error) {
    const status = Number.isInteger(error.statusCode) ? error.statusCode :
      (/Unknown package|valid client email|valid public website|valid JSON|Request body|Unsupported checkout/i.test(error.message) ? 400 : 500);
    return reply(res, status, {
      success: false,
      ok: false,
      error: String(error.message || 'Checkout failed.').slice(0, 400),
      ...(error.code ? { error_code: error.code } : {}),
      ...(error.missing_variables ? { missing_variables: error.missing_variables } : {}),
      ...(error.upstream ? { upstream: error.upstream } : {}),
    });
  }
};
