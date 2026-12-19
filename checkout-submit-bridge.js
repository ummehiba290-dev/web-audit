/* AuditOS checkout submit bridge.
 * Independent of the large inline page script so a scanner/UI script error
 * cannot silently leave the payment form without a submit handler.
 */
(function () {
  'use strict';

  function initializeCheckoutBridge() {
    const form = document.getElementById('checkout-form');
    if (!form || form.dataset.checkoutBridgeInstalled === 'true') return;
    const button = document.getElementById('checkout-submit-btn');
    const tierInput = document.getElementById('checkout-tier');
    const urlInput = document.getElementById('checkout-url');
    const emailInput = document.getElementById('checkout-email');
    const banner = document.getElementById('checkout-error-banner');
    const status = document.getElementById('checkoutStatus');

    if (!button || !tierInput || !urlInput || !emailInput) {
      if (status) status.textContent = 'Checkout could not initialize. Please refresh and retry.';
      return;
    }

    form.dataset.checkoutBridgeInstalled = 'true';
    // Use our own visible validation so an invalid native field never looks
    // like a dead button to the customer.
    form.noValidate = true;

    function message(text, isError) {
      if (banner) {
        banner.textContent = text;
        banner.classList.toggle('hidden', !isError);
      }
      if (status) status.textContent = text;
    }

    form.addEventListener('submit', async function (event) {
      event.preventDefault();
      event.stopImmediatePropagation();
      if (button.disabled) return;

      if (banner) banner.classList.add('hidden');
      const email = String(emailInput.value || '').trim();
      const rawUrl = String(urlInput.value || '').trim();
      const packageCode = String(tierInput.value || 'TURNKEY_SPEED_BUNDLE').trim().toUpperCase();

      if (!rawUrl) {
        message('Please enter your public website URL.', true);
        urlInput.focus();
        return;
      }
      if (!email || !/^[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+$/.test(email)) {
        message('Please enter a valid corporate email address.', true);
        emailInput.focus();
        return;
      }

      let targetUrl;
      try {
        targetUrl = new URL(/^https?:\/\//i.test(rawUrl) ? rawUrl : 'https://' + rawUrl);
        if (!['http:', 'https:'].includes(targetUrl.protocol) || !targetUrl.hostname.includes('.') ||
            targetUrl.username || targetUrl.password) throw new Error('invalid');
      } catch (_) {
        message('Please enter a valid public website URL, such as https://example.com.', true);
        urlInput.focus();
        return;
      }

      const honeypot = document.getElementById('websiteHoneypot');
      if (honeypot && honeypot.value) return;

      let turnstileToken = '';
      try {
        const widget = document.getElementById('turnstileWidget');
        if (window.turnstile && widget && widget.dataset.sitekey) {
          turnstileToken = window.turnstile.getResponse() || '';
        }
      } catch (_) { /* Server-side rate limiting remains enforced. */ }

      const originalText = button.textContent;
      button.disabled = true;
      button.textContent = 'Connecting to NOWPayments gateway...';
      message('Connecting securely. Please wait; do not refresh this page.', false);

      try {
        const response = await fetch('https://web-audit-pi.vercel.app/api/create-order', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            action: 'create',
            package: packageCode,
            email: email,
            target_url: targetUrl.toString(),
            turnstile_token: turnstileToken
          }),
          credentials: 'omit',
          cache: 'no-store'
        });
        const raw = await response.text();
        let result;
        try { result = raw ? JSON.parse(raw) : {}; }
        catch (_) { throw new Error('Payment service returned an unreadable response. Please retry later.'); }
        if (!response.ok || !(result.success || result.ok) || !result.invoice_url) {
          throw new Error(result.error || result.message || ('Invoice service unavailable (HTTP ' + response.status + ').'));
        }
        const invoice = new URL(result.invoice_url);
        if (invoice.protocol !== 'https:' || !['nowpayments.io', 'nowpayments.com'].includes(invoice.hostname)) {
          throw new Error('Payment provider returned an invalid invoice link. No payment was started.');
        }
        message('Secure invoice created. Redirecting to NOWPayments...', false);
        window.location.assign(invoice.toString());
      } catch (error) {
        message(String(error && error.message || 'Unable to connect to payment service. Please retry later.'), true);
        button.disabled = false;
        button.textContent = originalText || 'Create secure USDT-BEP20 invoice →';
      }
    }, true);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initializeCheckoutBridge, { once: true });
  } else {
    initializeCheckoutBridge();
  }
})();
