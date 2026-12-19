const test = require('node:test');
const assert = require('node:assert/strict');
const { install, TIERS } = require('../checkout-modal.js');

function element(id) {
  const classes = new Set(['hidden']);
  return {
    id, value: '', textContent: '', attrs: {}, focused: false,
    classList: {
      add: (...xs) => xs.forEach(x => classes.add(x)),
      remove: (...xs) => xs.forEach(x => classes.delete(x)),
      contains: x => classes.has(x)
    },
    setAttribute(k,v) { this.attrs[k] = v; },
    getAttribute(k) { return this.attrs[k] || null; },
    querySelector() { return null; },
    focus() { this.focused = true; }
  };
}
function harness() {
  const ids = ['checkout-modal','checkout-tier','selectedPackageTitle','checkout-price-display','checkout-url','checkout-email','domainInput','auditEmail','customAmount','customAmountWrap','checkoutStatus','loadingBox','auditFallbackMessage'];
  const nodes = Object.fromEntries(ids.map(id => [id, element(id)]));
  const listeners = {};
  const doc = {
    __auditosCheckoutDelegationInstalled: false,
    getElementById: id => nodes[id] || null,
    addEventListener: (type, fn) => { listeners[type] = fn; }
  };
  install(doc, {});
  return { nodes, listeners };
}
function click(h, code) {
  const trigger = { dataset: { package: code }, getAttribute: key => key === 'data-package' ? code : null, closest: selector => selector.includes('saas-select') || selector.includes('data-package') ? trigger : null };
  let prevented = false;
  h.listeners.click({ target: trigger, preventDefault() { prevented = true; } });
  assert.equal(prevented, true);
}

test('Diagnostic button click opens $29 modal with diagnostic code', () => {
  const h = harness(); click(h, 'DIAGNOSTIC_REPORT');
  assert.equal(h.nodes['checkout-tier'].value, 'DIAGNOSTIC_REPORT');
  assert.match(h.nodes.selectedPackageTitle.textContent, /Diagnostic/);
  assert.equal(h.nodes['checkout-price-display'].textContent, '$29 USDT');
  assert.equal(h.nodes['checkout-modal'].classList.contains('hidden'), false);
});
test('Turnkey button click opens $99 modal with turnkey code', () => {
  const h = harness(); click(h, 'TURNKEY_SPEED_BUNDLE');
  assert.equal(h.nodes['checkout-tier'].value, 'TURNKEY_SPEED_BUNDLE');
  assert.match(h.nodes.selectedPackageTitle.textContent, /Turnkey/);
  assert.equal(h.nodes['checkout-price-display'].textContent, '$99 USDT');
  assert.equal(h.nodes['checkout-modal'].classList.contains('active'), true);
});
test('Enterprise button click opens $199 modal with enterprise code', () => {
  const h = harness(); click(h, 'ENTERPRISE_MODERNIZATION');
  assert.equal(h.nodes['checkout-tier'].value, 'ENTERPRISE_MODERNIZATION');
  assert.match(h.nodes.selectedPackageTitle.textContent, /Enterprise/);
  assert.equal(h.nodes['checkout-price-display'].textContent, '$199 USDT');
});
test('modal contract keeps BEP20 badge, no phone/WhatsApp, and four-line UK address', () => {
  const fs = require('node:fs');
  const html = fs.readFileSync(require('node:path').join(__dirname, '..', 'index.html'), 'utf8');
  const modal = html.slice(html.indexOf('id="checkout-modal"'), html.indexOf('<footer'));
  assert.match(modal, /USDT on BNB Smart Chain \(BEP20\)/);
  assert.doesNotMatch(modal, /wa\.me|api\.whatsapp|whatsapp|\+?\d[\d ()-]{8,}/i);
  assert.match(html, /71-75 Shelton Street<br>Covent Garden<br>London, WC2H 9JQ<br>United Kingdom/);
  assert.deepEqual(Object.keys(TIERS), ['DIAGNOSTIC_REPORT','TURNKEY_SPEED_BUNDLE','ENTERPRISE_MODERNIZATION']);
});
test('typed scanner URL and email are copied into checkout fields', () => {
  const h = harness();
  h.nodes.domainInput.value = 'https://example.com/';
  h.nodes.auditEmail.value = 'owner@example.com';
  click(h, 'DIAGNOSTIC_REPORT');
  assert.equal(h.nodes['checkout-url'].value, 'https://example.com/');
  assert.equal(h.nodes['checkout-email'].value, 'owner@example.com');
});
