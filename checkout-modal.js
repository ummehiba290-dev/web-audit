/* Resilient tier-to-checkout interaction. Deliberately independent of scanner startup. */
(function (root, factory) {
  const api = factory();
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  if (root && root.document) api.install(root.document, root);
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';
  const TIERS = Object.freeze({
    DIAGNOSTIC_REPORT: { title: 'Diagnostic Report — $29 USDT', amount: 29 },
    TURNKEY_SPEED_BUNDLE: { title: 'Turnkey Speed Bundle — $99 USDT', amount: 99 },
    ENTERPRISE_MODERNIZATION: { title: 'Enterprise Modernization Suite — $199 USDT', amount: 199 }
  });
  function install(doc, win) {
    if (!doc || doc.__auditosCheckoutDelegationInstalled) return;
    doc.__auditosCheckoutDelegationInstalled = true;
    const show = (code) => {
      const tier = TIERS[code];
      if (!tier) return;
      const modal = doc.getElementById('checkout-modal') || doc.getElementById('orderModal');
      if (!modal) return;
      const codeField = doc.getElementById('checkout-tier');
      const title = doc.getElementById('selectedPackageTitle');
      const priceBadge = doc.getElementById('checkout-price-display');
      const url = doc.getElementById('checkout-url');
      const email = doc.getElementById('checkout-email');
      const sourceUrl = doc.getElementById('domainInput');
      const sourceEmail = doc.getElementById('auditEmail');
      if (codeField) codeField.value = code;
      if (title) title.textContent = tier.title;
      if (priceBadge) priceBadge.textContent = String.fromCharCode(36) + tier.amount + ' USDT';
      if (url && !url.value && sourceUrl) url.value = sourceUrl.value || '';
      if (email && !email.value && sourceEmail) email.value = sourceEmail.value || '';
      const amount = doc.getElementById('customAmount');
      const amountWrap = doc.getElementById('customAmountWrap');
      if (amountWrap) amountWrap.classList.add('hidden');
      if (amount && amountWrap) amount.value = String(tier.amount);
      modal.classList.remove('hidden');
      modal.classList.add('active', 'flex');
      modal.setAttribute('aria-hidden', 'false');
      const close = modal.querySelector('[data-checkout-close]');
      if (close && typeof close.focus === 'function') close.focus();
    };
    const hide = (modal) => {
      if (!modal) return;
      modal.classList.add('hidden');
      modal.classList.remove('active', 'flex');
      modal.setAttribute('aria-hidden', 'true');
    };
    doc.addEventListener('click', function (event) {
      try {
        const target = event.target;
        const trigger = target && typeof target.closest === 'function'
          ? target.closest('.saas-select, [data-package]')
          : null;
        if (trigger) {
          const code = trigger.getAttribute('data-package') || trigger.dataset && trigger.dataset.package;
          if (code && TIERS[code]) {
            event.preventDefault();
            show(code);
          }
          return;
        }
        const modal = doc.getElementById('checkout-modal') || doc.getElementById('orderModal');
        if (modal && (target === modal || target && target.closest && target.closest('[data-checkout-close]'))) hide(modal);
      } catch (error) {
        const status = doc.getElementById('checkoutStatus');
        if (status) status.textContent = 'Checkout could not open. Please refresh and retry.';
      }
    }, true);
    doc.addEventListener('keydown', function (event) {
      if (event.key !== 'Escape') return;
      hide(doc.getElementById('checkout-modal') || doc.getElementById('orderModal'));
    });
    // Keep scanner failures isolated from the purchase controls and their listeners.
    const wrapScanner = () => {
      try {
        const original = win.runWebsiteAudit;
        if (typeof original !== 'function' || original.__auditosCheckoutSafe) return;
        const safe = async function (...args) {
          try { return await original.apply(this, args); }
          catch (error) {
            const loading = doc.getElementById('loadingBox');
            if (loading) loading.classList.add('hidden');
            const fallback = doc.getElementById('auditFallbackMessage');
            if (fallback) {
              fallback.textContent = 'PageSpeed is temporarily unavailable. Checkout remains available below.';
              fallback.classList.remove('hidden');
            }
            return null;
          }
        };
        safe.__auditosCheckoutSafe = true;
        win.runWebsiteAudit = safe;
      } catch (_) { /* Scanner protection must never block checkout initialization. */ }
    };
    if (typeof win.runWebsiteAudit === 'function') wrapScanner();
    else doc.addEventListener('DOMContentLoaded', wrapScanner, { once: true });
  }
  return { install, TIERS };
});
 + tier.amount + ' USDT';
      if (url && !url.value && sourceUrl) url.value = sourceUrl.value || '';
      if (email && !email.value && sourceEmail) email.value = sourceEmail.value || '';
      const amount = doc.getElementById('customAmount');
      const amountWrap = doc.getElementById('customAmountWrap');
      if (amountWrap) amountWrap.classList.add('hidden');
      if (amount && amountWrap) amount.value = String(tier.amount);
      modal.classList.remove('hidden');
      modal.classList.add('active', 'flex');
      modal.setAttribute('aria-hidden', 'false');
      const close = modal.querySelector('[data-checkout-close]');
      if (close && typeof close.focus === 'function') close.focus();
    };
    const hide = (modal) => {
      if (!modal) return;
      modal.classList.add('hidden');
      modal.classList.remove('active', 'flex');
      modal.setAttribute('aria-hidden', 'true');
    };
    doc.addEventListener('click', function (event) {
      try {
        const target = event.target;
        const trigger = target && typeof target.closest === 'function'
          ? target.closest('.saas-select, [data-package]')
          : null;
        if (trigger) {
          const code = trigger.getAttribute('data-package') || trigger.dataset && trigger.dataset.package;
          if (code && TIERS[code]) {
            event.preventDefault();
            show(code);
          }
          return;
        }
        const modal = doc.getElementById('checkout-modal') || doc.getElementById('orderModal');
        if (modal && (target === modal || target && target.closest && target.closest('[data-checkout-close]'))) hide(modal);
      } catch (error) {
        const status = doc.getElementById('checkoutStatus');
        if (status) status.textContent = 'Checkout could not open. Please refresh and retry.';
      }
    }, true);
    doc.addEventListener('keydown', function (event) {
      if (event.key !== 'Escape') return;
      hide(doc.getElementById('checkout-modal') || doc.getElementById('orderModal'));
    });
    // Keep scanner failures isolated from the purchase controls and their listeners.
    const wrapScanner = () => {
      try {
        const original = win.runWebsiteAudit;
        if (typeof original !== 'function' || original.__auditosCheckoutSafe) return;
        const safe = async function (...args) {
          try { return await original.apply(this, args); }
          catch (error) {
            const loading = doc.getElementById('loadingBox');
            if (loading) loading.classList.add('hidden');
            const fallback = doc.getElementById('auditFallbackMessage');
            if (fallback) {
              fallback.textContent = 'PageSpeed is temporarily unavailable. Checkout remains available below.';
              fallback.classList.remove('hidden');
            }
            return null;
          }
        };
        safe.__auditosCheckoutSafe = true;
        win.runWebsiteAudit = safe;
      } catch (_) { /* Scanner protection must never block checkout initialization. */ }
    };
    if (typeof win.runWebsiteAudit === 'function') wrapScanner();
    else doc.addEventListener('DOMContentLoaded', wrapScanner, { once: true });
  }
  return { install, TIERS };
});
