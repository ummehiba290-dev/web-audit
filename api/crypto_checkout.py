"""Vercel serverless endpoint for hosted USDT-BEP20 checkout and NOWPayments IPN.

Required server-side environment variables:
NOWPAYMENTS_API_KEY, NOWPAYMENTS_IPN_KEY (or NOWPAYMENTS_IPN_SECRET), SUPABASE_URL,
SUPABASE_SERVICE_ROLE_KEY, CRYPTO_WEBHOOK_URL, CHECKOUT_ALLOWED_ORIGIN,
TURNSTILE_SECRET_KEY. Never expose these to browser code.
"""
import json
import os
from supabase_url import normalize_supabase_base
import re
import urllib.error
import urllib.parse
import urllib.request
import uuid
from decimal import Decimal
from http.server import BaseHTTPRequestHandler

from crypto_checkout import (
    PAYMENT_CURRENCY,
    normalize_email,
    normalize_target_url,
    package_price,
    validate_finished_payment,
    verify_ipn_signature,
)


def _cors_headers(handler):
    """Attach canonical-origin CORS headers; never wildcard provider or unknown origins."""
    configured_origin = os.getenv(
        "CHECKOUT_ALLOWED_ORIGIN", "https://ummehiba290-dev.github.io"
    ).strip()
    request_origin = handler.headers.get("Origin", "").strip()
    # Emit an allow-origin header only for the canonical browser origin.
    # Provider IPNs and server-to-server requests do not need browser CORS.
    if request_origin and request_origin == configured_origin:
        handler.send_header("Access-Control-Allow-Origin", configured_origin)
    handler.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS, PUT, DELETE")
    handler.send_header(
        "Access-Control-Allow-Headers",
        "Content-Type, X-Turnstile-Token, Authorization, x-requested-with, X-Nowpayments-Sig"
    )
    handler.send_header("Access-Control-Max-Age", "600")
    handler.send_header("Vary", "Origin")


def _json_response(handler, status, payload):
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("X-Content-Type-Options", "nosniff")
    _cors_headers(handler)
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def _read_json(handler):
    try:
        length = int(handler.headers.get("Content-Length", "0"))
    except ValueError:
        raise ValueError("Invalid request length.")
    if length < 2 or length > 16000:
        raise ValueError("Request body size is invalid.")
    raw = handler.rfile.read(length)
    value = json.loads(raw.decode("utf-8"))
    if not isinstance(value, dict):
        raise ValueError("JSON object required.")
    return value


def _build_invoice_payload(price, order_id, callback, description):
    """Return the canonical hosted-invoice payload with USDT-BEP20 explicitly locked."""
    return {
        "price_amount": (
            int(Decimal(str(price)))
            if Decimal(str(price)) == Decimal(str(price)).to_integral_value()
            else float(Decimal(str(price)))
        ),
        "price_currency": "usd",
        "pay_currency": PAYMENT_CURRENCY,
        "ipn_callback_url": callback,
        "order_id": order_id,
        "order_description": description,
        "is_fixed_rate": True,
        "is_fee_paid_by_user": True,
    }


def _is_usdtbsc_wallet_configuration_error(message):
    text = str(message or "")
    return bool(re.search(
        r"(?:usdtbsc|bep.?20|payout.?wallet|wallet).{0,100}"
        r"(?:not configured|not set|missing|unsupported|invalid)|"
        r"(?:not configured|not set|missing|unsupported|invalid).{0,100}"
        r"(?:usdtbsc|bep.?20|payout.?wallet|wallet)",
        text, re.IGNORECASE
    ))


def _request_json(url, method="GET", payload=None, headers=None, timeout=15):
    data = None if payload is None else json.dumps(payload, separators=(",", ":")).encode("utf-8")
    request_headers = {"Accept": "application/json", "User-Agent": "UmmehibaCryptoCheckout/1.0"}
    if data is not None:
        request_headers["Content-Type"] = "application/json"
    request_headers.update(headers or {})
    request = urllib.request.Request(url, data=data, headers=request_headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read(256000)
            if response.status < 200 or response.status >= 300:
                raise RuntimeError("Upstream provider returned a non-success response.")
    except urllib.error.HTTPError as exc:
        raw = exc.read(16000)
        try:
            detail = json.loads(raw.decode("utf-8"))
        except Exception:
            detail = {"message": raw.decode("utf-8", errors="replace")[:1000]}
        message = str(detail.get("message") or detail.get("error") or detail)
        if "api.nowpayments.io" in url and _is_usdtbsc_wallet_configuration_error(message):
            raise RuntimeError(
                "NOWPAYMENTS_USDTBSC_WALLET_NOT_CONFIGURED: NOWPayments rejected USDT on BNB Smart Chain (usdtbsc). Configure and enable the USDT-BEP20 payout wallet/network in the NOWPayments merchant dashboard, then retry."
            ) from exc
        raise RuntimeError("NOWPayments/API request failed (HTTP %s): %s" % (exc.code, message[:300])) from exc
    parsed = json.loads(raw.decode("utf-8"))
    if not isinstance(parsed, (dict, list)):
        raise RuntimeError("Upstream provider response was invalid.")
    return parsed


def _supabase(method, resource, payload=None, query="", prefer="return=representation"):
    base = normalize_supabase_base(os.getenv("SUPABASE_URL", ""))
    key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "")
    if not base or not key:
        raise RuntimeError("Payment database is not configured.")
    url = base + "/rest/v1/" + resource + (("?" + query) if query else "")
    headers = {
        "apikey": key,
        "Authorization": "Bearer " + key,
        "Prefer": prefer,
    }
    return _request_json(url, method=method, payload=payload, headers=headers)


def _verify_turnstile(token, remote_ip=""):
    secret = os.getenv("TURNSTILE_SECRET_KEY", "").strip()
    # Fail closed in production. An explicit test-only bypass is allowed only when
    # Vercel confirms this is not production and live checkout remains disabled.
    if not secret:
        test_mode = os.getenv("CHECKOUT_TEST_MODE", "").strip().lower() == "true"
        vercel_env = os.getenv("VERCEL_ENV", "").strip().lower()
        live_checkout = os.getenv("ENABLE_LIVE_CHECKOUT", "").strip().lower() != "false"
        return test_mode and vercel_env in ("development", "preview") and not live_checkout
    if not token:
        return False
    form = urllib.parse.urlencode({"secret": secret, "response": token, "remoteip": remote_ip}).encode()
    request = urllib.request.Request(
        "https://challenges.cloudflare.com/turnstile/v0/siteverify",
        data=form,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=8) as response:
            result = json.loads(response.read(16000).decode("utf-8"))
        return bool(result.get("success"))
    except Exception:
        return False


def _create_checkout(payload, remote_ip):
    if payload.get("website"):
        raise ValueError("Request rejected.")
    email = normalize_email(payload.get("email"))
    target_url = normalize_target_url(payload.get("target_url"))
    package_code = str(payload.get("package", "")).strip().upper()
    price = package_price(package_code, payload.get("custom_amount_usd"))
    api_key = os.getenv("NOWPAYMENTS_API_KEY", "").strip()
    ipn_secret = (os.getenv("NOWPAYMENTS_IPN_KEY", "").strip() or
                  os.getenv("NOWPAYMENTS_IPN_SECRET", "").strip())
    supabase_url = os.getenv("SUPABASE_URL", "").strip()
    supabase_key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    callback = os.getenv("CRYPTO_WEBHOOK_URL", "").strip()
    missing = []
    if not api_key: missing.append("NOWPAYMENTS_API_KEY")
    if not ipn_secret: missing.append("NOWPAYMENTS_IPN_SECRET")
    if not supabase_url: missing.append("SUPABASE_URL")
    if not supabase_key: missing.append("SUPABASE_SERVICE_ROLE_KEY")
    parsed_callback = urllib.parse.urlparse(callback)
    if parsed_callback.scheme != "https" or not parsed_callback.netloc:
        missing.append("CRYPTO_WEBHOOK_URL (valid HTTPS URL)")
    if missing:
        raise RuntimeError("MISSING_CHECKOUT_CONFIG: " + ", ".join(missing))
    if not _verify_turnstile(str(payload.get("turnstile_token", "")), remote_ip):
        raise PermissionError("Please complete the security check and try again.")

    order_id = str(uuid.uuid4())
    _supabase("POST", "client_orders", {
        "order_id": order_id,
        "client_email": email,
        "target_url": target_url,
        "package_type": package_code,
        "amount_usd": str(price),
        "pay_currency": PAYMENT_CURRENCY,
        "payment_status": "PENDING",
        "delivery_status": "NOT_QUEUED",
    })
    try:
        invoice = _request_json(
            "https://api.nowpayments.io/v1/invoice",
            method="POST",
            payload=_build_invoice_payload(
                price, order_id, callback,
                "Ummehiba Enterprises " + package_code.replace("_", " ").title()
            ),
            headers={"x-api-key": api_key},
        )
        invoice_id = str(invoice.get("id", "")).strip()
        invoice_url = str(invoice.get("invoice_url", "")).strip()
        if not invoice_id or not invoice_url.startswith("https://"):
            raise RuntimeError("Payment provider did not return a valid hosted invoice.")
        _supabase("PATCH", "client_orders", {
            "provider_invoice_id": invoice_id,
            "invoice_url": invoice_url,
            "payment_status": "WAITING",
        }, query="order_id=eq." + urllib.parse.quote(order_id, safe=""))
        return {"ok": True, "status": "CREATED", "order_id": order_id, "invoice_url": invoice_url,
                "amount_usd": str(price), "asset": "USDT", "currency": PAYMENT_CURRENCY, "network": "BEP20"}
    except Exception:
        # Preserve the original NOWPayments diagnostic even if the cleanup write fails.
        try:
            _supabase("PATCH", "client_orders", {"payment_status": "FAILED"},
                      query="order_id=eq." + urllib.parse.quote(order_id, safe=""))
        except Exception:
            pass
        raise


def _send_verified_payment_alert(order_id, payment_id, tx_id, amount, package):
    """Notify only after the PAID transition is committed and a TxID exists."""
    webhook = os.getenv("DISCORD_PAYMENT_WEBHOOK", "").strip()
    if not webhook or not tx_id:
        return False
    if not webhook.startswith(("https://discord.com/api/webhooks/", "https://discordapp.com/api/webhooks/")):
        return False
    payload = {
        "content": "@everyone 🔥 BOSS PAYMENT ALERT! 🔥\\nVerified payment committed as PAID in Supabase.",
        "embeds": [{
            "title": "🔴 PAID — NOWPayments / USDT-BEP20",
            "color": 15158332,
            "fields": [
                {"name": "Order", "value": str(order_id)[:100], "inline": True},
                {"name": "Package", "value": str(package)[:80], "inline": True},
                {"name": "Amount (USD)", "value": str(amount)[:40], "inline": True},
                {"name": "Provider Payment ID", "value": str(payment_id)[:80], "inline": True},
                {"name": "Verified TxID", "value": (str(tx_id)[:10] + "…" + str(tx_id)[-8:]) if len(str(tx_id)) > 20 else "masked", "inline": False}
            ]
        }]
    }
    try:
        request = urllib.request.Request(
            webhook, data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "User-Agent": "Ummehiba-Payment-Alert/1.0"},
            method="POST"
        )
        with urllib.request.urlopen(request, timeout=8) as response:
            return response.status in (200, 204)
    except Exception as exc:
        print("[PAYMENT ALERT] Delivery failed: " + type(exc).__name__)
        return False


class InvalidIPNSignature(Exception):
    """An IPN signature was present but did not authenticate the canonical payload."""


def _process_ipn(payload, signature):
    secret = (os.getenv("NOWPAYMENTS_IPN_SECRET", "").strip() or
              os.getenv("NOWPAYMENTS_IPN_KEY", "").strip())
    if not secret:
        raise RuntimeError("NOWPayments IPN verification is not configured.")
    if not verify_ipn_signature(payload, signature, secret):
        raise InvalidIPNSignature("Invalid payment notification signature.")
    payment_id = str(payload.get("payment_id", "")).strip()
    invoice_id = str(payload.get("invoice_id", "")).strip()
    if not payment_id and not invoice_id:
        raise ValueError("Invalid payment or invoice reference.")
    if payment_id and not payment_id.isdigit():
        raise ValueError("Invalid payment reference.")
    if invoice_id and not invoice_id.isdigit():
        raise ValueError("Invalid invoice reference.")
    api_key = os.getenv("NOWPAYMENTS_API_KEY", "")
    if not api_key:
        raise RuntimeError("Payment verification is not configured.")

    # Hosted-invoice callbacks can identify the invoice, while payment callbacks
    # identify the individual payment. Resolve invoice-only callbacks through the
    # authenticated invoice endpoint, then independently verify the payment status.
    invoice_snapshot = None
    if invoice_id:
        invoice_snapshot = _request_json(
            "https://api.nowpayments.io/v1/invoice/" + urllib.parse.quote(invoice_id, safe=""),
            headers={"x-api-key": api_key},
        )
        if str(invoice_snapshot.get("id", "")).strip() != invoice_id:
            raise ValueError("Provider invoice reference mismatch.")
        invoice_payment_id = str(invoice_snapshot.get("payment_id", "")).strip()
        if payment_id and (not invoice_payment_id or invoice_payment_id != payment_id):
            raise ValueError("Provider invoice/payment reference mismatch.")
        if not payment_id:
            payment_id = invoice_payment_id
            if not payment_id:
                # An invoice can be created before an individual payment exists.
                # Acknowledge without changing WAITING or triggering fulfillment.
                return {"ok": True, "status": "PENDING", "invoice_id": invoice_id}
            if not payment_id.isdigit():
                raise ValueError("Invalid payment reference resolved from invoice.")

    verified = _request_json(
        "https://api.nowpayments.io/v1/payment/" + urllib.parse.quote(payment_id, safe=""),
        headers={"x-api-key": api_key},
    )
    verified_payment_id = str(verified.get("payment_id", "")).strip()
    if verified_payment_id != payment_id:
        raise ValueError("Provider payment reference mismatch.")
    verified_invoice_id = str(verified.get("invoice_id", "")).strip()
    if invoice_id and verified_invoice_id != invoice_id:
        raise ValueError("Provider invoice/payment reference mismatch.")
    order_id = str(verified.get("order_id", "")).strip()
    if not re.fullmatch(r"[0-9a-fA-F-]{36}", order_id):
        raise ValueError("Payment has no valid merchant order reference.")
    rows = _supabase("GET", "client_orders", query="order_id=eq." + urllib.parse.quote(order_id, safe="") +
                     "&select=order_id,amount_usd,package_type,pay_currency,payment_status,provider_payment_id,provider_invoice_id")
    if not isinstance(rows, list) or len(rows) != 1:
        raise ValueError("Order was not found.")
    order = rows[0]
    stored_invoice_id = str(order.get("provider_invoice_id", "")).strip()
    if not stored_invoice_id or verified_invoice_id != stored_invoice_id:
        raise ValueError("Provider payment does not match the stored order invoice.")
    if invoice_id and stored_invoice_id != invoice_id:
        raise ValueError("Invoice does not belong to the matched order.")
    if invoice_snapshot and str(invoice_snapshot.get("order_id", "")).strip() and str(invoice_snapshot.get("order_id", "")).strip() != order_id:
        raise ValueError("Provider invoice/order reference mismatch.")
    validation_order = {**order, "id": order["order_id"]}
    valid, reason = validate_finished_payment(validation_order, verified)
    if not valid:
        # Non-final states are acknowledged but never fulfilled. Mismatches remain for manual review.
        if reason == "payment_not_finished":
            return {"ok": True, "status": "PENDING"}
        raise ValueError("Payment verification failed: " + reason)
    tx_id = str(verified.get("payin_hash", "") or verified.get("outcome_hash", "") or "").strip()
    if not re.fullmatch(r"0x[a-fA-F0-9]{64}", tx_id):
        raise ValueError("Finished payment has no valid EVM transaction hash.")
    paid_result = _supabase("POST", "rpc/mark_client_order_paid", {
        "p_order_id": order_id,
        "p_payment_id": payment_id,
        "p_txid": tx_id[:200],
    })
    # The RPC response is the proof that the atomic PAID + queue transition committed.
    # Fail closed on an unexpected response; never infer a first transition from null/empty data.
    if not isinstance(paid_result, dict) or paid_result.get("ok") is not True or not isinstance(paid_result.get("already_processed"), bool):
        raise RuntimeError("Paid transition returned an invalid database result.")
    if paid_result["already_processed"]:
        return {"ok": True, "status": "already_processed", "order_id": order_id}
    # Only the first committed PAID transition can emit a red alert.
    _send_verified_payment_alert(order_id, payment_id, tx_id, order["amount_usd"], order["package_type"])
    return {"ok": True, "status": "PAID_VERIFIED", "order_id": order_id}


class handler(BaseHTTPRequestHandler):
    def do_OPTIONS(self):
        self.send_response(200)
        _cors_headers(self)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        _json_response(self, 405, {"ok": False, "status": "METHOD_NOT_ALLOWED", "error": "Use POST with a JSON body."})

    def do_POST(self):
        try:
            payload = _read_json(self)
            if payload.get("action") == "create":
                origin = os.getenv("CHECKOUT_ALLOWED_ORIGIN", "https://ummehiba290-dev.github.io").strip()
                if self.headers.get("Origin", "") != origin:
                    raise PermissionError("Checkout origin is not allowed.")
                result = _create_checkout(payload, self.client_address[0] if self.client_address else "")
                result["success"] = True
                _json_response(self, 200, result)
                return
            result = _process_ipn(payload, self.headers.get("x-nowpayments-sig", ""))
            _json_response(self, 200, result)
        except InvalidIPNSignature as exc:
            _json_response(self, 401, {"ok": False, "status": "UNAUTHORIZED", "error": str(exc)})
        except PermissionError as exc:
            _json_response(self, 403, {"ok": False, "status": "FORBIDDEN", "error": str(exc)})
        except (ValueError, json.JSONDecodeError) as exc:
            _json_response(self, 400, {"ok": False, "status": "BAD_REQUEST", "error": str(exc)})
        except Exception as exc:
            # Configuration diagnostics name missing variable keys only; never values.
            message = str(exc)
            if message.startswith("MISSING_CHECKOUT_CONFIG:"):
                missing = [item.strip() for item in message.split(":", 1)[1].split(",") if item.strip()]
                _json_response(self, 503, {"ok": False, "status": "CONFIGURATION_REQUIRED", "error_code": "MISSING_CHECKOUT_CONFIG", "missing_variables": missing})
                return
            if message.startswith("NOWPAYMENTS_USDTBSC_WALLET_NOT_CONFIGURED:"):
                _json_response(self, 502, {
                    "ok": False, "success": False,
                    "status": "PROVIDER_CONFIGURATION_REQUIRED",
                    "error_code": "NOWPAYMENTS_USDTBSC_WALLET_NOT_CONFIGURED",
                    "error": message.split(":", 1)[1].strip(),
                })
                return
            if message.startswith("LIVE_CHECKOUT_KILL_SWITCH:"):
                _json_response(self, 503, {"ok": False, "status": "DISABLED", "error_code": "LIVE_CHECKOUT_KILL_SWITCH", "error": "Live checkout is disabled by the emergency kill-switch."})
                return
            print("[CRYPTO CHECKOUT] Request failed: " + type(exc).__name__)
            _json_response(self, 503, {"ok": False, "status": "SERVICE_UNAVAILABLE", "error": "Payment service temporarily unavailable."})

    def log_message(self, format, *args):
        # Avoid logging request data or query strings that may contain identifiers.
        print("[CRYPTO CHECKOUT] HTTP request processed.")
