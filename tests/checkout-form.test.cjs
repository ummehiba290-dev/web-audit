const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { safeSetValue, safeSetText, createSubmitHandler } = require('../checkout-form.js');

function node(value = '') {
  const classes = new Set();
  return {
    value, textContent: '', disabled: false, classList: {
      add: (...names) => names.forEach(n => classes.add(n)),
      remove: (...names) => names.forEach(n => classes.delete(n)),
      contains: n => classes.has(n)
    }
  };
}
function fixture(overrides = {}) {
  const nodes = {
    'checkout-form': node(), 'checkout-submit-btn': node(),
    'checkout-tier': node('TURNKEY_SPEED_BUNDLE'),
    'checkout-url': node('https://example.com/'),
    'checkout-email': node('owner@example.com'),
    'checkout-error-banner': node(), 'checkout-price-display': node(), checkoutStatus: node(),
    websiteHoneypot: node()
  };
  Object.assign(nodes, overrides);
  return { nodes, document: { getElementById: id => nodes[id] || null } };
}
const html = () => fs.readFileSync(path.join(__dirname, '..', 'index.html'), 'utf8');

test('index.html exposes every canonical checkout ID and form input name', () => {
  const source = html();
  for (const id of ['checkout-form','checkout-tier','checkout-url','checkout-email','checkout-price-display','checkout-error-banner','checkout-submit-btn']) {
    assert.match(source, new RegExp('id="' + id + '"'));
  }
  assert.match(source, /name="tier"/);
  assert.match(source, /name="url"/);
  assert.match(source, /name="email"/);
  assert.match(source, /id="checkout-form"[\s\S]*?id="checkout-tier"/);
  assert.doesNotMatch(source, /getElementById\(['"](?:selectedPackageCode|modalDomain|modalEmail|checkoutForm)['"]\)/);
});

test('safeSetValue and safeSetText tolerate absent DOM elements', () => {
  const doc = { getElementById: () => null };
  assert.doesNotThrow(() => safeSetValue(doc, 'missing', 'value'));
  assert.doesNotThrow(() => safeSetText(doc, 'missing', 'value'));
  assert.equal(safeSetValue(doc, 'missing', 'value'), false);
});

test('tier field and price display can be populated without null value exceptions', () => {
  const { document, nodes } = fixture();
  assert.equal(safeSetValue(document, 'checkout-tier', 'DIAGNOSTIC_REPORT'), true);
  assert.equal(safeSetText(document, 'checkout-price-display', '$29 USDT'), true);
  assert.equal(nodes['checkout-price-display'].textContent, '$29 USDT');
  assert.equal(nodes['checkout-tier'].value, 'DIAGNOSTIC_REPORT');
});

test('form submission dispatches correct invoice payload and redirects to hosted invoice', async () => {
  const { document, nodes } = fixture();
  let request, redirected;
  const handler = createSubmitHandler({
    document, endpoint: 'https://web-audit-pi.vercel.app/api/create-order',
    cleanUrl: value => value,
    fetchImpl: async (url, options) => {
      request = { url, options };
      return { ok: true, text: async () => JSON.stringify({ success: true, invoice_url: 'https://nowpayments.io/payment/test' }) };
    },
    redirect: url => { redirected = url; }
  });
  let prevented = false;
  const result = await handler({ preventDefault() { prevented = true; } });
  assert.equal(result, true);
  assert.equal(prevented, true);
  assert.equal(request.url, 'https://web-audit-pi.vercel.app/api/create-order');
  assert.deepEqual(JSON.parse(request.options.body), {
    action: 'create', package: 'TURNKEY_SPEED_BUNDLE',
    email: 'owner@example.com', target_url: 'https://example.com/', turnstile_token: ''
  });
  assert.equal(redirected, 'https://nowpayments.io/payment/test');
  assert.match(nodes.checkoutStatus.textContent, /Redirecting/);
});

test('missing checkout input node reports validation state and never throws TypeError', async () => {
  const { document, nodes } = fixture({ 'checkout-url': null });
  let fetchCalled = false;
  const handler = createSubmitHandler({
    document, endpoint: '/api/create-order', fetchImpl: async () => { fetchCalled = true; },
    cleanUrl: value => value, redirect: () => {}
  });
  await assert.doesNotReject(handler({ preventDefault() {} }));
  assert.equal(fetchCalled, false);
  assert.match(nodes['checkout-error-banner'].textContent, /incomplete/);
});

test('invalid email or missing values never dispatch invoice creation', async () => {
  const { document, nodes } = fixture({ 'checkout-email': node('bad-email') });
  let fetchCalled = false;
  const handler = createSubmitHandler({
    document, endpoint: '/api/create-order', fetchImpl: async () => { fetchCalled = true; },
    cleanUrl: value => value, redirect: () => {}
  });
  await handler({ preventDefault() {} });
  assert.equal(fetchCalled, false);
  assert.match(nodes['checkout-error-banner'].textContent, /valid email/);
});

test('checkout markup retains BEP20, UK footer, and no WhatsApp or phone links', () => {
  const source = html();
  const modal = source.slice(source.indexOf('id="checkout-modal"'), source.indexOf('<footer'));
  assert.match(modal, /USDT on BNB Smart Chain \(BEP20\)/);
  assert.doesNotMatch(modal, /wa\.me|api\.whatsapp|whatsapp|\+923308466519/i);
  assert.match(source, /71-75 Shelton Street<br>Covent Garden<br>London, WC2H 9JQ<br>United Kingdom/);
});
