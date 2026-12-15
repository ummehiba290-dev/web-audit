'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const handler = require('../api/create-order.js');

function response() {
  return {
    headers: {}, statusCode: null, payload: null, ended: false,
    setHeader(k, v) { this.headers[k] = v; return this; },
    status(code) { this.statusCode = code; return this; },
    json(value) { this.payload = value; return this; },
    end() { this.ended = true; return this; },
  };
}

test('OPTIONS returns 200 with wildcard CORS headers', async () => {
  const res = response();
  await handler({ method: 'OPTIONS', headers: {} }, res);
  assert.equal(res.statusCode, 200);
  assert.equal(res.headers['Access-Control-Allow-Origin'], '*');
  assert.match(res.headers['Access-Control-Allow-Headers'], /Content-Type/);
});

test('invalid package returns JSON 400 with CORS', async () => {
  const res = response();
  await handler({ method: 'POST', headers: {}, body: {
    action: 'create', package: 'FREE', email: 'a@example.com', target_url: 'example.com'
  } }, res);
  assert.equal(res.statusCode, 400);
  assert.match(res.payload.error, /Unknown package/);
  assert.equal(res.headers['Access-Control-Allow-Origin'], '*');
});

test('non-POST method returns JSON 405 with CORS', async () => {
  const res = response();
  await handler({ method: 'GET', headers: {} }, res);
  assert.equal(res.statusCode, 405);
  assert.equal(res.headers['Access-Control-Allow-Origin'], '*');
});

test('network/configuration failure returns JSON and CORS rather than throwing', async () => {
  const res = response();
  const oldFetch = global.fetch;
  global.fetch = async () => { throw new Error('simulated upstream outage'); };
  const oldEnv = { ...process.env };
  Object.assign(process.env, {
    ENABLE_LIVE_CHECKOUT: 'true', FULFILLMENT_WORKER_READY: 'true',
    TURNSTILE_SECRET_KEY: 'test-secret', NOWPAYMENTS_API_KEY: 'test-key',
    NOWPAYMENTS_IPN_SECRET: 'test-ipn', CRYPTO_WEBHOOK_URL: 'https://example.com/ipn',
    SUPABASE_URL: 'https://project.supabase.co', SUPABASE_SERVICE_ROLE_KEY: 'test-service-role',
  });
  try {
    await handler({ method: 'POST', headers: {}, body: {
      action: 'create', package: 'CORE_AUDIT_FIX', email: 'a@example.com',
      target_url: 'https://example.com', turnstile_token: 'test-token'
    } }, res);
    assert.equal(res.statusCode, 500);
    assert.equal(res.headers['Access-Control-Allow-Origin'], '*');
    assert.equal(typeof res.payload.error, 'string');
  } finally {
    global.fetch = oldFetch;
    for (const key of Object.keys(process.env)) if (!(key in oldEnv)) delete process.env[key];
    Object.assign(process.env, oldEnv);
  }
});
