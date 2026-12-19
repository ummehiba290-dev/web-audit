"""NOWPayments USDT-BEP20 checkout validation helpers.

This module contains no wallet keys and never signs or sends blockchain transactions.
Only a signed provider callback plus an authoritative provider status lookup can qualify
an order for the paid transition.
"""
import hashlib
import hmac
import ipaddress
import json
import re
from urllib.parse import urlsplit
from decimal import Decimal, InvalidOperation

PAYMENT_CURRENCY = "usdtbsc"
PAYMENT_NETWORK = "BEP20"
PACKAGE_PRICES_USD = {
    "DIAGNOSTIC_REPORT": Decimal("29.00"),
    "TURNKEY_SPEED_BUNDLE": Decimal("99.00"),
    "ENTERPRISE_MODERNIZATION": Decimal("199.00"),
    "CORE_AUDIT_FIX": Decimal("199.00"),
    "GROWTH_SUITE": Decimal("499.00"),
    "CUSTOM_ENTERPRISE": None,
}


def _sorted_json_value(value):
    if isinstance(value, dict):
        return {key: _sorted_json_value(value[key]) for key in sorted(value)}
    if isinstance(value, list):
        return [_sorted_json_value(item) for item in value]
    return value


def canonical_ipn_body(payload):
    """NOWPayments IPN canonical form: recursively sorted keys, compact JSON."""
    if not isinstance(payload, dict):
        raise ValueError("IPN payload must be a JSON object.")
    return json.dumps(
        _sorted_json_value(payload),
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def verify_ipn_signature(payload, signature, secret):
    """Constant-time verification of NOWPayments HMAC-SHA512 IPN signature."""
    if not isinstance(signature, str) or not signature.strip() or not secret:
        return False
    expected = hmac.new(
        str(secret).encode("utf-8"),
        canonical_ipn_body(payload),
        hashlib.sha512,
    ).hexdigest()
    return hmac.compare_digest(expected, signature.strip().lower())


def normalize_email(value):
    email = str(value or "").strip()
    if len(email) > 254 or "\r" in email or "\n" in email:
        raise ValueError("A valid client email is required.")
    if not re.fullmatch(r"[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+", email):
        raise ValueError("A valid client email is required.")
    return email.lower()


def package_price(package_code, custom_amount=None):
    code = str(package_code or "").strip().upper()
    if code == "CUSTOM_ENTERPRISE":
        try:
            amount = Decimal(str(custom_amount))
        except (InvalidOperation, TypeError, ValueError) as exc:
            raise ValueError("A custom project quote at least $1,000 is required.") from exc
        if not amount.is_finite() or amount < Decimal("1000.00") or amount > Decimal("99999999.99") or amount.quantize(Decimal("0.01")) != amount:
            raise ValueError("Custom project checkout must be at least $1,000, in cents.")
        return amount
    try:
        return PACKAGE_PRICES_USD[code]
    except KeyError as exc:
        raise ValueError("Unknown package.") from exc


def validate_finished_payment(order, payment):
    """Fail closed unless provider status, order, asset, amount and paid amount all match."""
    if not isinstance(order, dict) or not isinstance(payment, dict):
        return False, "invalid_order_or_payment"
    if str(payment.get("payment_status", "")).casefold() != "finished":
        return False, "payment_not_finished"
    if str(payment.get("order_id", "")) != str(order.get("id", "")):
        return False, "order_id_mismatch"
    if str(payment.get("pay_currency", "")).casefold() != PAYMENT_CURRENCY:
        return False, "wrong_asset_or_network"
    if str(payment.get("price_currency", "")).casefold() != "usd":
        return False, "wrong_price_currency"
    try:
        expected_usd = Decimal(str(order.get("amount_usd")))
        paid_usd = Decimal(str(payment.get("price_amount")))
        required_crypto = Decimal(str(payment.get("pay_amount")))
        actual_crypto = Decimal(str(payment.get("actually_paid")))
        if not all(x.is_finite() and x > 0 for x in (expected_usd, paid_usd, required_crypto, actual_crypto)):
            return False, "invalid_amount"
    except (InvalidOperation, TypeError, ValueError):
        return False, "invalid_amount"
    if paid_usd != expected_usd:
        return False, "price_amount_mismatch"
    if actual_crypto < required_crypto:
        return False, "underpaid"
    if not str(payment.get("payment_id", "")).strip():
        return False, "missing_payment_id"
    return True, "verified_finished_payment"


def normalize_target_url(value):
    """Accept a public HTTP(S) website URL; reject credentials, local/private IPs and unsafe hosts."""
    raw = str(value or "").strip()
    if len(raw) > 2048:
        raise ValueError("A valid public website URL is required.")
    candidate = raw if re.match(r"^https?://", raw, re.I) else "https://" + raw
    try:
        parsed = urlsplit(candidate)
        if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
            raise ValueError
        if parsed.username or parsed.password:
            raise ValueError
        host = parsed.hostname.rstrip(".").lower()
        if host == "localhost" or "." not in host:
            raise ValueError
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            if re.fullmatch(r"[0-9.]+", host):
                raise
        else:
            if not address.is_global:
                raise ValueError
        if any(ord(ch) < 32 for ch in raw):
            raise ValueError
        return candidate
    except Exception as exc:
        raise ValueError("A valid public website URL is required.") from exc
