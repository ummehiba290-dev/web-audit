/* AuditOS frontend anti-freeze guard. Does not weaken server-side checkout controls. */
(() => {
  'use strict';
  const report = (message) => {
    try {
      const status = document.getElementById('checkoutStatus') || document.getElementById('auditFallbackMessage');
      if (status) {
        status.textContent = 'A temporary browser issue occurred. Your page is still usable. ' + String(message || 'Please retry or contact support.');
        status.classList.remove('hidden');
      }
      const loading = document.getElementById('loadingBox');
      if (loading) loading.classList.add('hidden');
      const form = document.getElementById('checkoutForm');
      const button = form && form.querySelector('button[type="submit"]');
      if (button) {
        button.disabled = false;
        button.textContent = 'Request Official Invoice & Lock Slot →';
      }
    } catch (_) { /* Last-resort UI guard must never throw. */ }
  };

  window.addEventListener('error', (event) => {
    try {
      report(event && event.message ? event.message : 'A script failed to load.');
    } catch (_) {}
  });

  window.addEventListener('unhandledrejection', (event) => {
    try {
      const reason = event && event.reason;
      report(reason && reason.message ? reason.message : 'A background request failed.');
    } catch (_) {}
  });

  const wrap = (name) => {
    try {
      const original = window[name];
      if (typeof original !== 'function' || original.__auditosGuarded) return;
      const guarded = function (...args) {
        try { return original.apply(this, args); }
        catch (error) {
          report(error && error.message ? error.message : 'This action could not be completed.');
          return false;
        }
      };
      guarded.__auditosGuarded = true;
      window[name] = guarded;
    } catch (error) { report('A page control could not be initialized.'); }
  };

  const initialize = () => {
    wrap('openOrderModal');
    wrap('closeOrderModal');

    const turnstile = document.getElementById('turnstileWidget');
    if (turnstile) {
      const key = String(turnstile.dataset.sitekey || '');
      if (!window.turnstile || !key || key.startsWith('REPLACE_')) {
        turnstile.textContent = 'Security verification unavailable. A protected fallback will be used where the server supports it.';
        turnstile.setAttribute('aria-live', 'polite');
        turnstile.classList.add('text-xs', 'text-amber-300');
      } else {
        try {
          const originalRender = window.renderCheckoutTurnstile;
          if (typeof originalRender === 'function') originalRender();
        } catch (_) {
          turnstile.textContent = 'Security verification unavailable. Please retry; server-side protections remain active.';
        }
      }
    }

    ['auditForm', 'checkoutForm'].forEach((id) => {
      const form = document.getElementById(id);
      if (!form || form.dataset.auditosGuardInstalled) return;
      form.dataset.auditosGuardInstalled = 'true';
      form.addEventListener('submit', () => {
        try {
          const button = form.querySelector('button[type="submit"]');
          if (button) button.disabled = false;
        } catch (_) {}
      }, true);
    });
  };

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initialize, { once: true });
  } else {
    initialize();
  }
})();
