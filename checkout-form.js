(function (root, factory) {
  const api = factory();
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  if (root) root.AuditOSCheckout = api;
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';
  function safeSetValue(doc, elementId, value) {
    const el = doc && doc.getElementById(elementId);
    if (!el) {
      if (typeof console !== 'undefined' && console.warn) console.warn('[AuditOS SafeDOM] Element #' + elementId + ' not found in DOM.');
      return false;
    }
    el.value = value == null ? '' : String(value);
    return true;
  }
  function safeSetText(doc, elementId, value) {
    const el = doc && doc.getElementById(elementId);
    if (!el) return false;
    el.textContent = value == null ? '' : String(value);
    return true;
  }
  function createSubmitHandler(options) {
    const doc = options.document;
    return async function submitCheckout(e) {
      if (e && typeof e.preventDefault === 'function') e.preventDefault();
      const banner = doc && doc.getElementById('checkout-error-banner');
      const status = doc && doc.getElementById('checkoutStatus');
      const form = doc && doc.getElementById('checkout-form');
      const button = doc && doc.getElementById('checkout-submit-btn');
      const tierInput = doc && doc.getElementById('checkout-tier');
      const urlInput = doc && doc.getElementById('checkout-url');
      const emailInput = doc && doc.getElementById('checkout-email');
      const honeypot = doc && doc.getElementById('websiteHoneypot');
      const showError = message => {
        if (banner) { banner.textContent = message; if (banner.classList) banner.classList.remove('hidden'); }
        if (status) status.textContent = message;
      };
      if (banner && banner.classList) banner.classList.add('hidden');
      if (!form || !button || !tierInput || !urlInput || !emailInput) {
        showError('Checkout form is incomplete. Please refresh the page and retry.');
        return false;
      }
      const rawUrl = String(urlInput.value || '').trim();
      const targetUrl = typeof options.cleanUrl === 'function' ? options.cleanUrl(rawUrl) : rawUrl;
      const email = String(emailInput.value || '').trim();
      const tier = String(tierInput.value || (options.fallbackTier && options.fallbackTier()) || 'TURNKEY_SPEED_BUNDLE');
      if (!targetUrl || !email) {
        showError('Please provide both your website URL and email address.');
        return false;
      }
      if (honeypot && honeypot.value) return false;
      if (!/^[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+$/.test(email)) {
        showError('Please provide a valid email address.');
        return false;
      }
      let token = '';
      try { token = typeof options.getTurnstileToken === 'function' ? options.getTurnstileToken() || '' : ''; }
      catch (_) { token = ''; }
      button.disabled = true;
      button.textContent = 'Connecting to NOWPayments gateway...';
      if (status) status.textContent = 'Connecting to NOWPayments gateway...';
      try {
        const response = await options.fetchImpl(options.endpoint, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ action: 'create', package: tier, email, target_url: targetUrl, turnstile_token: token }),
          signal: typeof AbortSignal !== 'undefined' && AbortSignal.timeout ? AbortSignal.timeout(20000) : undefined
        });
        const raw = await response.text();
        let result;
        try { result = raw ? JSON.parse(raw) : {}; }
        catch (_) { throw new Error('Checkout server returned a non-JSON response. Please retry.'); }
        if (!response.ok || !(result.success || result.ok) || !result.invoice_url) {
          throw new Error(result.error || result.message || 'NOWPayments invoice could not be created.');
        }
        if (status) status.textContent = 'Invoice created. Redirecting to secure USDT-BEP20 payment...';
        if (typeof options.redirect === 'function') options.redirect(result.invoice_url);
        return true;
      } catch (error) {
        showError(String(error && error.message || 'Unable to connect to NOWPayments gateway. Please retry.'));
        if (typeof options.resetTurnstile === 'function') {
          try { options.resetTurnstile(); } catch (_) {}
        }
        return false;
      } finally {
        button.disabled = false;
        button.textContent = 'Request Official Invoice & Lock Slot →';
      }
    };
  }
  return { safeSetValue, safeSetText, createSubmitHandler };
});
