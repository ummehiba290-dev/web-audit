'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
let handler;

test.before(async () => { handler = (await import('../api/create-order.mjs')).default; });

function response() {
  return {
    headers: {}, statusCode: null, payload: null, ended: false,
    setHeader(k, v) { this.headers[k] = v; return this; },
    status(code) { this.statusCode = code; return this; },
    json(value) { this.payload = value; return this; },
    end() { this.ended = true; return this; },
  };
}

test('OPTIONS returns 200 with canonical production CORS headers', async () => {
  const res = response();
  await handler({ method: 'OPTIONS', headers: { origin: 'https://ummehiba290-dev.github.io', 'x-forwarded-for': '203.0.113.45' } }, res);
  assert.equal(res.statusCode, 200);
  assert.equal(res.headers['Access-Control-Allow-Origin'], 'https://ummehiba290-dev.github.io');
  assert.match(res.headers['Access-Control-Allow-Headers'], /Content-Type/);
});

test('invalid package returns JSON 400 with CORS', async () => {
  const res = response();
  await handler({ method: 'POST', headers: { origin: 'https://ummehiba290-dev.github.io', 'x-forwarded-for': '203.0.113.45' }, body: {
    action: 'create', package: 'FREE', email: 'a@example.com', target_url: 'example.com'
  } }, res);
  assert.equal(res.statusCode, 400);
  assert.match(res.payload.error, /Unknown package/);
  assert.equal(res.headers['Access-Control-Allow-Origin'], 'https://ummehiba290-dev.github.io');
});

test('non-POST method returns JSON 405 with CORS', async () => {
  const res = response();
  await handler({ method: 'GET', headers: { origin: 'https://ummehiba290-dev.github.io', 'x-forwarded-for': '203.0.113.45' } }, res);
  assert.equal(res.statusCode, 405);
  assert.equal(res.headers['Access-Control-Allow-Origin'], 'https://ummehiba290-dev.github.io');
});

test('network/configuration failure returns JSON and CORS rather than throwing', async () => {
  const res = response();
  const oldFetch = global.fetch;
  global.fetch = async () => { throw new Error('simulated upstream outage'); };
  const oldEnv = { ...process.env };
  Object.assign(process.env, {
    ENABLE_LIVE_CHECKOUT: 'true', FULFILLMENT_WORKER_READY: 'true',
    TURNSTILE_SECRET_KEY: 'test-secret', TURNSTILE_SITE_KEY: 'test-site-key', NOWPAYMENTS_API_KEY: 'test-key',
    NOWPAYMENTS_IPN_SECRET: 'test-ipn', CRYPTO_WEBHOOK_URL: 'https://example.com/ipn',
    SUPABASE_URL: 'https://project.supabase.co/rest/v1/rest/v1///', SUPABASE_SERVICE_ROLE_KEY: 'test-service-role',
  });
  try {
    await handler({ method: 'POST', headers: { origin: 'https://ummehiba290-dev.github.io', 'x-forwarded-for': '203.0.113.26' }, body: {
      action: 'create', package: 'CORE_AUDIT_FIX', email: 'a@example.com',
      target_url: 'https://example.com', turnstile_token: 'test-token'
    } }, res);
    assert.equal(res.statusCode, 503);
    assert.equal(res.payload.error_code, 'CHECKOUT_RATE_LIMIT_UNAVAILABLE');
    assert.equal(res.headers['Access-Control-Allow-Origin'], 'https://ummehiba290-dev.github.io');
  } finally {
    global.fetch = oldFetch;
    for (const key of Object.keys(process.env)) if (!(key in oldEnv)) delete process.env[key];
    Object.assign(process.env, oldEnv);
  }
});

test('synthetic $499 checkout creates pending Supabase order and returns hosted invoice', async () => {
  const res = response();
  const oldFetch = global.fetch;
  const oldEnv = { ...process.env };
  Object.assign(process.env, {
    ENABLE_LIVE_CHECKOUT: 'true', FULFILLMENT_WORKER_READY: 'true',
    TURNSTILE_SECRET_KEY: 'test-secret', TURNSTILE_SITE_KEY: 'test-site-key', NOWPAYMENTS_API_KEY: 'test-key',
    NOWPAYMENTS_IPN_SECRET: 'test-ipn', CRYPTO_WEBHOOK_URL: 'https://example.com/api/payment-webhook',
    SUPABASE_URL: 'https://project.supabase.co', SUPABASE_SERVICE_ROLE_KEY: 'test-service-role',
  });
  const calls = [];
  global.fetch = async (url, options = {}) => {
    calls.push({ url: String(url), options });
    let payload = {};
    if (String(url).includes('/siteverify')) payload = { success: true };
    else if (String(url).includes('/rpc/consume_checkout_rate_limit')) payload = true;
    else if (String(url).includes('/v1/invoice')) payload = { id: 'invoice-123', invoice_url: 'https://nowpayments.io/payment/?iid=invoice-123' };
    else payload = [];
    return { ok: true, status: 200, async text() { return JSON.stringify(payload); } };
  };
  try {
    await handler({ method: 'POST', headers: { origin: 'https://ummehiba290-dev.github.io', 'x-forwarded-for': '203.0.113.45' }, body: {
      action: 'create', package: 'GROWTH_SUITE', email: 'client@example.com',
      target_url: 'https://client.example.com', turnstile_token: 'valid-test-token'
    } }, res);
    assert.equal(res.statusCode, 200);
    assert.equal(res.payload.success, true);
    assert.equal(res.payload.ok, true);
    assert.equal(res.payload.invoice_url, 'https://nowpayments.io/payment/?iid=invoice-123');
    assert.equal(res.payload.amount_usd, '499.00');
    const insert = calls.find(call => call.url.includes('/rest/v1/client_orders') && call.options.method === 'POST');
    assert.ok(insert, 'pending order must be inserted before invoice creation');
    assert.equal(insert.url, 'https://project.supabase.co/rest/v1/client_orders');
    assert.ok(calls.some(call => call.url === 'https://api.nowpayments.io/v1/invoice'));
    const order = JSON.parse(insert.options.body);
    assert.equal(order.package_type, 'GROWTH_SUITE');
    assert.equal(order.amount_usd, '499.00');
    assert.equal(order.payment_status, 'PENDING');
    assert.ok(calls.some(call => call.url.includes('/rest/v1/client_orders?order_id=eq.') && call.options.method === 'PATCH'));
    assert.equal(res.headers['Access-Control-Allow-Origin'], 'https://ummehiba290-dev.github.io');
  } finally {
    global.fetch = oldFetch;
    for (const key of Object.keys(process.env)) if (!(key in oldEnv)) delete process.env[key];
    Object.assign(process.env, oldEnv);
  }
});

test('valid Turnstile tokens cannot bypass the durable 20-per-15-minute IP budget', async () => {
  const oldEnv = { ...process.env }, oldFetch = global.fetch;
  Object.assign(process.env, {
    ENABLE_LIVE_CHECKOUT: 'true', FULFILLMENT_WORKER_READY: 'true',
    TURNSTILE_SECRET_KEY: 'test-secret', TURNSTILE_SITE_KEY: 'test-site-key',
    NOWPAYMENTS_API_KEY: 'test-key', NOWPAYMENTS_IPN_SECRET: 'test-ipn',
    CRYPTO_WEBHOOK_URL: 'https://example.com/api/payment-webhook',
    SUPABASE_URL: 'https://project.supabase.co', SUPABASE_SERVICE_ROLE_KEY: 'test-service-role',
  });
  let rateCount = 0, invoiceCount = 0, orderInsertCount = 0;
  global.fetch = async (url, options = {}) => {
    const target = String(url);
    let payload = [];
    if (target.includes('/siteverify')) payload = { success: true };
    else if (target.includes('/rpc/consume_checkout_rate_limit')) {
      rateCount += 1; payload = rateCount <= 20;
    } else if (target.includes('/v1/invoice')) {
      invoiceCount += 1; payload = { id: 'burst-' + invoiceCount, invoice_url: 'https://nowpayments.io/payment/?iid=burst-' + invoiceCount };
    } else if (target.endsWith('/rest/v1/client_orders') && options.method === 'POST') {
      orderInsertCount += 1; payload = [];
    }
    return { ok: true, status: 200, async text() { return JSON.stringify(payload); } };
  };
  try {
    const statuses = [];
    for (let i = 0; i < 21; i += 1) {
      const res = response();
      await handler({ method: 'POST', headers: {
        origin: 'https://ummehiba290-dev.github.io', 'x-forwarded-for': '203.0.113.77'
      }, body: {
        action: 'create', package: 'TURNKEY_SPEED_BUNDLE',
        email: 'buyer@example.com', target_url: 'https://buyer.example.com',
        turnstile_token: 'valid-test-token'
      } }, res);
      statuses.push(res.statusCode);
    }
    assert.equal(statuses.filter(code => code === 200).length, 20);
    assert.equal(statuses[20], 429);
    assert.equal(rateCount, 21);
    assert.equal(invoiceCount, 20);
    assert.equal(orderInsertCount, 20);
  } finally {
    global.fetch = oldFetch;
    for (const key of Object.keys(process.env)) if (!(key in oldEnv)) delete process.env[key];
    Object.assign(process.env, oldEnv);
  }
});

test('checkout succeeds without Turnstile secret using honeypot and IP rate limit', async () => {
  const res = response();
  const oldFetch = global.fetch;
  const oldEnv = { ...process.env };
  delete process.env.TURNSTILE_SECRET_KEY;
  Object.assign(process.env, {
    ENABLE_LIVE_CHECKOUT: 'true', FULFILLMENT_WORKER_READY: 'true',
    NOWPAYMENTS_API_KEY: 'test-key', NOWPAYMENTS_IPN_SECRET: 'test-ipn',
    CRYPTO_WEBHOOK_URL: 'https://example.com/api/payment-webhook',
    SUPABASE_URL: 'https://project.supabase.co',
    SUPABASE_SERVICE_ROLE_KEY: 'test-service-role',
  });
  const calls = [];
  global.fetch = async (url, options = {}) => {
    calls.push({ url: String(url), options });
    let payload = [];
    if (String(url).includes('/rpc/consume_checkout_rate_limit')) payload = true;
    else if (String(url).includes('/v1/invoice')) payload = {
      id: 'invoice-no-turnstile',
      invoice_url: 'https://nowpayments.io/payment/?iid=invoice-no-turnstile'
    };
    return { ok: true, status: 200, async text() { return JSON.stringify(payload); } };
  };
  try {
    await handler({
      method: 'POST',
      headers: { origin: 'https://ummehiba290-dev.github.io', 'x-forwarded-for': '203.0.113.25, 10.0.0.1' },
      body: {
        action: 'create', package: 'CORE_AUDIT_FIX', email: 'buyer@example.com',
        target_url: 'https://buyer.example.com', turnstile_token: ''
      }
    }, res);
    assert.equal(res.statusCode, 200);
    assert.equal(res.payload.success, true);
    assert.equal(res.payload.invoice_url, 'https://nowpayments.io/payment/?iid=invoice-no-turnstile');
    assert.equal(res.headers['Access-Control-Allow-Origin'], 'https://ummehiba290-dev.github.io');
    const rateCall = calls.find(call => call.url.includes('/rpc/consume_checkout_rate_limit'));
    assert.ok(rateCall, 'fallback must consume a durable IP rate-limit slot');
    const rateArgs = JSON.parse(rateCall.options.body);
    assert.equal(rateArgs.p_limit, 20);
    assert.equal(rateArgs.p_window_seconds, 900);
    assert.match(rateArgs.p_ip_hash, /^[0-9a-f]{64}$/);
    assert.ok(!rateArgs.p_ip_hash.includes('203.0.113.25'), 'raw IP must not be sent to Supabase');
    assert.ok(calls.some(call => call.url.includes('/rest/v1/client_orders') && call.options.method === 'POST'));
    assert.ok(calls.some(call => call.url.includes('/v1/invoice')));
    assert.ok(!calls.some(call => call.url.includes('challenges.cloudflare.com')));
  } finally {
    global.fetch = oldFetch;
    for (const key of Object.keys(process.env)) if (!(key in oldEnv)) delete process.env[key];
    Object.assign(process.env, oldEnv);
  }
});

test('rate-limit RPC outage fails closed and never creates a payment invoice', async () => {
  const oldEnv = { ...process.env }, oldFetch = global.fetch;
  Object.assign(process.env, {
    ENABLE_LIVE_CHECKOUT: 'true', FULFILLMENT_WORKER_READY: 'true',
    TURNSTILE_SECRET_KEY: '', NOWPAYMENTS_API_KEY: 'test-key', NOWPAYMENTS_IPN_SECRET: 'test-ipn',
    CRYPTO_WEBHOOK_URL: 'https://web-audit-pi.vercel.app/api/payment-webhook',
    SUPABASE_URL: 'https://project.supabase.co', SUPABASE_SERVICE_ROLE_KEY: 'test-service-role',
  });
  const calls = [];
  global.fetch = async (url, options={}) => {
    calls.push(String(url));
    if (String(url).includes('/rpc/consume_checkout_rate_limit')) {
      return { ok: false, status: 503, async text() { return '{"message":"RPC unavailable"}'; } };
    }
    throw new Error('unexpected upstream call');
  };
  try {
    const res = response();
    await handler({ method: 'POST', headers: {
      origin: 'https://ummehiba290-dev.github.io', 'x-forwarded-for': '203.0.113.25'
    }, body: {
      action: 'create', package: 'CORE_AUDIT_FIX', email: 'buyer@example.com',
      target_url: 'https://buyer.example.com'
    } }, res);
    assert.equal(res.statusCode, 503);
    assert.equal(res.payload.error_code, 'CHECKOUT_RATE_LIMIT_UNAVAILABLE');
    assert.ok(calls.some(url => url.includes('/rpc/consume_checkout_rate_limit')));
    assert.ok(!calls.some(url => url.includes('nowpayments')));
  } finally {
    global.fetch = oldFetch;
    for (const key of Object.keys(process.env)) if (!(key in oldEnv)) delete process.env[key];
    Object.assign(process.env, oldEnv);
  }
});

test('checkout fallback rejects a filled honeypot before database or payment calls', async () => {
  const res = response();
  const oldFetch = global.fetch;
  let called = false;
  global.fetch = async () => { called = true; throw new Error('must not call upstream'); };
  try {
    await handler({ method: 'POST', headers: { origin: 'https://ummehiba290-dev.github.io', 'x-forwarded-for': '203.0.113.45' }, body: {
      action: 'create', package: 'CORE_AUDIT_FIX', email: 'bot@example.com',
      target_url: 'https://example.com', website: 'spam'
    } }, res);
    assert.equal(res.statusCode, 400);
    assert.equal(res.headers['Access-Control-Allow-Origin'], 'https://ummehiba290-dev.github.io');
    assert.equal(called, false);
  } finally {
    global.fetch = oldFetch;
  }
});


test('synthetic $199 checkout creates pending Supabase order and returns hosted invoice', async () => {
  const res = response();
  const oldFetch = global.fetch;
  const oldEnv = { ...process.env };
  Object.assign(process.env, {
    ENABLE_LIVE_CHECKOUT: 'true', FULFILLMENT_WORKER_READY: 'true',
    TURNSTILE_SECRET_KEY: 'test-secret', TURNSTILE_SITE_KEY: 'test-site-key', NOWPAYMENTS_API_KEY: 'test-key',
    NOWPAYMENTS_IPN_SECRET: 'test-ipn', CRYPTO_WEBHOOK_URL: 'https://example.com/api/payment-webhook',
    SUPABASE_URL: 'https://project.supabase.co/rest/v1/', SUPABASE_SERVICE_ROLE_KEY: 'test-service-role',
  });
  const calls = [];
  global.fetch = async (url, options = {}) => {
    calls.push({ url: String(url), options });
    const payload = String(url).includes('/siteverify') ? { success: true } :
      String(url).includes('/rpc/consume_checkout_rate_limit') ? true :
      String(url).includes('/v1/invoice') ? {
        id: 'invoice-199', invoice_url: 'https://nowpayments.io/payment/?iid=invoice-199'
      } : [];
    return { ok: true, status: 200, async text() { return JSON.stringify(payload); } };
  };
  try {
    await handler({ method: 'POST', headers: { origin: 'https://ummehiba290-dev.github.io', 'x-forwarded-for': '203.0.113.45' }, body: {
      action: 'create', package: 'CORE_AUDIT_FIX', email: 'client@example.com',
      target_url: 'https://client.example.com', turnstile_token: 'valid-test-token'
    } }, res);
    assert.equal(res.statusCode, 200);
    assert.equal(res.payload.success, true);
    assert.equal(res.payload.amount_usd, '199.00');
    assert.equal(res.payload.invoice_url, 'https://nowpayments.io/payment/?iid=invoice-199');
    const insert = calls.find(call => call.options.method === 'POST' && call.url.endsWith('/rest/v1/client_orders'));
    assert.ok(insert);
    assert.equal(insert.url, 'https://project.supabase.co/rest/v1/client_orders');
    assert.equal(JSON.parse(insert.options.body).amount_usd, '199.00');
    assert.ok(calls.some(call => call.url === 'https://api.nowpayments.io/v1/invoice'));
  } finally {
    global.fetch = oldFetch;
    for (const key of Object.keys(process.env)) if (!(key in oldEnv)) delete process.env[key];
    Object.assign(process.env, oldEnv);
  }
});

test('upstream Supabase error is returned as structured JSON instead of an unhandled crash', async () => {
  const res = response();
  const oldFetch = global.fetch;
  const oldEnv = { ...process.env };
  Object.assign(process.env, {
    ENABLE_LIVE_CHECKOUT: 'true', FULFILLMENT_WORKER_READY: 'true',
    TURNSTILE_SECRET_KEY: 'test-secret', TURNSTILE_SITE_KEY: 'test-site-key', NOWPAYMENTS_API_KEY: 'test-key',
    NOWPAYMENTS_IPN_SECRET: 'test-ipn', CRYPTO_WEBHOOK_URL: 'https://example.com/api/payment-webhook',
    SUPABASE_URL: 'https://project.supabase.co/rest/v1/rest/v1', SUPABASE_SERVICE_ROLE_KEY: 'test-service-role',
  });
  global.fetch = async (url) => {
    if (String(url).includes('/siteverify')) return { ok: true, status: 200, async text() { return '{"success":true}'; } };
    if (String(url).includes('/rpc/consume_checkout_rate_limit')) return { ok: true, status: 200, async text() { return 'true'; } };
    return { ok: false, status: 400, async text() { return '{"code":"PGRST204","message":"Column not found"}'; } };
  };
  try {
    await handler({ method: 'POST', headers: { origin: 'https://ummehiba290-dev.github.io', 'x-forwarded-for': '203.0.113.45' }, body: {
      action: 'create', package: 'CORE_AUDIT_FIX', email: 'client@example.com',
      target_url: 'https://client.example.com', turnstile_token: 'valid-test-token'
    } }, res);
    assert.equal(res.statusCode, 502);
    assert.equal(res.payload.success, false);
    assert.equal(res.payload.upstream.service, 'project.supabase.co');
    assert.equal(res.payload.upstream.status, 400);
    assert.equal(res.payload.upstream.response.code, 'PGRST204');
    assert.match(res.payload.error, /Column not found/);
  } finally {
    global.fetch = oldFetch;
    for (const key of Object.keys(process.env)) if (!(key in oldEnv)) delete process.env[key];
    Object.assign(process.env, oldEnv);
  }
});


test('NOWPayments upstream failure is returned with provider status and response JSON', async () => {
  const res = response();
  const oldFetch = global.fetch;
  const oldEnv = { ...process.env };
  Object.assign(process.env, {
    ENABLE_LIVE_CHECKOUT: 'true', FULFILLMENT_WORKER_READY: 'true',
    TURNSTILE_SECRET_KEY: 'test-secret', TURNSTILE_SITE_KEY: 'test-site-key', NOWPAYMENTS_API_KEY: 'test-key',
    NOWPAYMENTS_IPN_SECRET: 'test-ipn', CRYPTO_WEBHOOK_URL: 'https://example.com/api/payment-webhook',
    SUPABASE_URL: 'https://project.supabase.co', SUPABASE_SERVICE_ROLE_KEY: 'test-service-role',
  });
  const calls = [];
  global.fetch = async (url, options = {}) => {
    calls.push({ url: String(url), options });
    if (String(url).includes('/siteverify')) return { ok: true, status: 200, async text() { return '{"success":true}'; } };
    if (String(url).includes('/rpc/consume_checkout_rate_limit')) return { ok: true, status: 200, async text() { return 'true'; } };
    if (String(url) === 'https://api.nowpayments.io/v1/invoice') {
      return { ok: false, status: 422, async text() { return '{"code":"INVALID_CURRENCY","message":"Currency is not available"}'; } };
    }
    return { ok: true, status: 200, async text() { return '[]'; } };
  };
  try {
    await handler({ method: 'POST', headers: { origin: 'https://ummehiba290-dev.github.io', 'x-forwarded-for': '203.0.113.45' }, body: {
      action: 'create', package: 'GROWTH_SUITE', email: 'client@example.com',
      target_url: 'https://client.example.com', turnstile_token: 'valid-test-token'
    } }, res);
    assert.equal(res.statusCode, 502);
    assert.equal(res.payload.upstream.service, 'api.nowpayments.io');
    assert.equal(res.payload.upstream.status, 422);
    assert.equal(res.payload.upstream.response.code, 'INVALID_CURRENCY');
    assert.match(res.payload.error, /Currency is not available/);
    assert.ok(calls.some(call => call.url.includes('/rest/v1/client_orders?order_id=eq.') && call.options.method === 'PATCH'));
  } finally {
    global.fetch = oldFetch;
    for (const key of Object.keys(process.env)) if (!(key in oldEnv)) delete process.env[key];
    Object.assign(process.env, oldEnv);
  }
});


test('disallowed browser origins are rejected without an allow-origin header', async () => {
  const res = response();
  await handler({ method: 'OPTIONS', headers: { origin: 'https://attacker.example' } }, res);
  assert.equal(res.statusCode, 403);
  assert.equal(res.headers['Access-Control-Allow-Origin'], undefined);
});

test('live create is blocked when either production safety gate is disabled', async () => {
  const oldEnv = { ...process.env };
  const oldFetch = global.fetch;
  let called = false;
  Object.assign(process.env, {
    ENABLE_LIVE_CHECKOUT: 'false', FULFILLMENT_WORKER_READY: 'true',
    SUPABASE_URL: 'https://project.supabase.co', SUPABASE_SERVICE_ROLE_KEY: 'test-service-role',
    NOWPAYMENTS_API_KEY: 'test-key', NOWPAYMENTS_IPN_SECRET: 'test-ipn',
    CRYPTO_WEBHOOK_URL: 'https://web-audit-pi.vercel.app/api/payment-webhook',
  });
  global.fetch = async () => { called = true; throw new Error('must not call upstream'); };
  try {
    const res = response();
    await handler({ method: 'POST', headers: { origin: 'https://ummehiba290-dev.github.io', 'x-forwarded-for': '203.0.113.45' }, body: {
      action: 'create', package: 'CORE_AUDIT_FIX', email: 'buyer@example.com',
      target_url: 'https://buyer.example.com'
    } }, res);
    assert.equal(res.statusCode, 503);
    assert.equal(res.payload.error_code, 'LIVE_CHECKOUT_DISABLED');
    assert.equal(called, false);
  } finally {
    global.fetch = oldFetch;
    for (const key of Object.keys(process.env)) if (!(key in oldEnv)) delete process.env[key];
    Object.assign(process.env, oldEnv);
  }
});

test('safe preflight reports disabled production gates without creating an invoice', async () => {
  const oldEnv = { ...process.env }, oldFetch = global.fetch;
  Object.assign(process.env, {
    SUPABASE_URL: 'https://project.supabase.co', SUPABASE_SERVICE_ROLE_KEY: 'test-service-role',
    NOWPAYMENTS_API_KEY: 'test-key', NOWPAYMENTS_IPN_SECRET: 'test-ipn',
    CRYPTO_WEBHOOK_URL: 'https://web-audit-pi.vercel.app/api/payment-webhook',
    ENABLE_LIVE_CHECKOUT: 'false', FULFILLMENT_WORKER_READY: 'false',
  });
  global.fetch = async () => ({ ok: true, status: 200, async text() { return '[]'; } });
  try {
    for (const pkg of ['CORE_AUDIT_FIX', 'GROWTH_SUITE']) {
      const res = response();
      await handler({ method: 'POST', headers: { origin: 'https://ummehiba290-dev.github.io', 'x-forwarded-for': '203.0.113.45' }, body: { action: 'preflight', package: pkg } }, res);
      assert.equal(res.statusCode, 200);
      assert.equal(res.payload.success, false);
      assert.equal(res.payload.readiness.live_checkout_enabled, false);
      assert.equal(res.payload.readiness.fulfillment_worker_ready, false);
      assert.equal(res.payload.chargeable, false);
    }
  } finally {
    global.fetch = oldFetch;
    for (const key of Object.keys(process.env)) if (!(key in oldEnv)) delete process.env[key];
    Object.assign(process.env, oldEnv);
  }
});

test('safe preflight validates $199/$499 packages and never creates orders or invoices', async () => {
  const oldFetch = global.fetch; const oldEnv = { ...process.env }; const calls = [];
  Object.assign(process.env, { SUPABASE_URL: 'https://project.supabase.co/rest/v1/', SUPABASE_SERVICE_ROLE_KEY: 'test-service-role', NOWPAYMENTS_API_KEY: 'test-key', NOWPAYMENTS_IPN_SECRET: 'test-ipn', CRYPTO_WEBHOOK_URL: 'https://web-audit-pi.vercel.app/api/payment-webhook', ENABLE_LIVE_CHECKOUT: 'true', FULFILLMENT_WORKER_READY: 'true' });
  global.fetch = async (url, options={}) => { calls.push({url:String(url),options}); return {ok:true,status:200,async text(){return '[]';}}; };
  try {
    for (const [pkg,amount] of [['199',199],['499',499]]) {
      const res=response(); await handler({method:'POST',headers:{origin:'https://ummehiba290-dev.github.io'},body:{action:'preflight',package:pkg}},res);
      assert.equal(res.statusCode,200); assert.equal(res.payload.package.valid,true); assert.equal(res.payload.package.amount_usd,amount);
      assert.equal(res.payload.chargeable,false); assert.equal(res.payload.order_created,false); assert.equal(res.payload.nowpayments_called,false);
      assert.equal(res.payload.supabase.read_only_probe,true);
    }
    assert.equal(calls.length,2);
    assert.ok(calls.every(x=>x.url==='https://project.supabase.co/rest/v1/client_orders?select=order_id&limit=1'));
    assert.equal(calls.every(x=>x.options.method==='GET'), true);
    assert.ok(!calls.some(x=>x.url.includes('rpc/consume_checkout_rate_limit') || x.url.includes('nowpayments')));
  } finally { global.fetch=oldFetch; for(const k of Object.keys(process.env)) if(!(k in oldEnv)) delete process.env[k]; Object.assign(process.env,oldEnv); }
});

test('unset checkout kill-switches default enabled when core credentials are present', async () => {
  const oldEnv = { ...process.env }, oldFetch = global.fetch;
  for (const key of ['ENABLE_LIVE_CHECKOUT', 'FULFILLMENT_WORKER_READY']) delete process.env[key];
  Object.assign(process.env, {
    SUPABASE_URL: 'https://project.supabase.co', SUPABASE_SERVICE_ROLE_KEY: 'test-service-role',
    NOWPAYMENTS_API_KEY: 'test-key', NOWPAYMENTS_IPN_SECRET: 'test-ipn',
    CRYPTO_WEBHOOK_URL: 'https://web-audit-pi.vercel.app/api/payment-webhook',
  });
  global.fetch = async () => ({ ok: true, status: 200, async text() { return '[]'; } });
  try {
    for (const pkg of ['199', '499']) {
      const res = response();
      await handler({ method: 'POST', headers: { origin: 'https://ummehiba290-dev.github.io', 'x-forwarded-for': '203.0.113.45' },
        body: { action: 'preflight', package: pkg } }, res);
      assert.equal(res.statusCode, 200);
      assert.equal(res.payload.success, true);
      assert.equal(res.payload.package.valid, true);
      assert.equal(res.payload.readiness.live_checkout_enabled, true);
      assert.equal(res.payload.readiness.fulfillment_worker_ready, true);
      assert.equal(res.payload.chargeable, false);
      assert.equal(res.payload.order_created, false);
      assert.equal(res.payload.nowpayments_called, false);
    }
  } finally {
    global.fetch = oldFetch;
    for (const key of Object.keys(process.env)) if (!(key in oldEnv)) delete process.env[key];
    Object.assign(process.env, oldEnv);
  }
});

test('explicit false-like values remain emergency checkout kill-switches', async () => {
  const oldEnv = { ...process.env }, oldFetch = global.fetch;
  Object.assign(process.env, {
    SUPABASE_URL: 'https://project.supabase.co', SUPABASE_SERVICE_ROLE_KEY: 'test-service-role',
    NOWPAYMENTS_API_KEY: 'test-key', NOWPAYMENTS_IPN_SECRET: 'test-ipn',
    CRYPTO_WEBHOOK_URL: 'https://web-audit-pi.vercel.app/api/payment-webhook',
  });
  global.fetch = async () => ({ ok: true, status: 200, async text() { return '[]'; } });
  try {
    for (const [flag, value, expected] of [
      ['ENABLE_LIVE_CHECKOUT', 'false', 'LIVE_CHECKOUT_DISABLED'],
      ['ENABLE_LIVE_CHECKOUT', '0', 'LIVE_CHECKOUT_DISABLED'],
      ['ENABLE_LIVE_CHECKOUT', 'no', 'LIVE_CHECKOUT_DISABLED'],
      ['FULFILLMENT_WORKER_READY', 'false', 'FULFILLMENT_NOT_READY'],
      ['FULFILLMENT_WORKER_READY', '0', 'FULFILLMENT_NOT_READY'],
      ['FULFILLMENT_WORKER_READY', 'no', 'FULFILLMENT_NOT_READY'],
    ]) {
      delete process.env.ENABLE_LIVE_CHECKOUT;
      delete process.env.FULFILLMENT_WORKER_READY;
      process.env[flag] = value;
      const res = response();
      await handler({ method: 'POST', headers: { origin: 'https://ummehiba290-dev.github.io', 'x-forwarded-for': '203.0.113.45' },
        body: { action: 'create', package: 'CORE_AUDIT_FIX', email: 'buyer@example.com',
          target_url: 'https://buyer.example.com' } }, res);
      assert.equal(res.statusCode, 503);
      assert.equal(res.payload.error_code, expected);
    }
  } finally {
    global.fetch = oldFetch;
    for (const key of Object.keys(process.env)) if (!(key in oldEnv)) delete process.env[key];
    Object.assign(process.env, oldEnv);
  }
});
