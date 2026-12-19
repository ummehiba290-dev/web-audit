"""Six-hour synthetic health checks for the AuditOS and agency pipeline.

Read-only checks only: no email is sent, no order is created, and no queue item
is modified. Authentication checks use SMTP/IMAP login only.
"""
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from supabase_url import normalize_supabase_base
from discord_transport import post_discord_webhook


def _safe(value):
    text = str(value or "")
    text = re.sub(r"(?i)(password|secret|token|authorization|api[_-]?key)\s*[:=]\s*[^\s,;]+", r"\1=[REDACTED]", text)
    return text[:500]


def _get(url, headers=None, method="GET", timeout=15):
    req = urllib.request.Request(url, headers=headers or {"User-Agent": "Ummehiba-AuditOS-Watchdog/1.0"}, method=method)
    return urllib.request.urlopen(req, timeout=timeout)


def _check_frontend():
    base = os.getenv("AUDITOS_SITE_URL", "https://ummehiba290-dev.github.io/web-audit/").strip()
    with _get(base) as response:
        html = response.read(2_000_000).decode("utf-8", "replace")
        if response.status != 200:
            raise RuntimeError(f"frontend HTTP {response.status}")
    required_markers = (
        'id="auditForm"', 'id="checkout-form"', 'id="checkout-url"',
        'id="checkout-email"', 'id="checkout-tier"',
    )
    missing = [marker for marker in required_markers if marker not in html]
    if missing:
        raise RuntimeError("active production frontend selectors missing: " + ", ".join(missing))
    for tier in ("DIAGNOSTIC_REPORT", "TURNKEY_SPEED_BUNDLE", "ENTERPRISE_MODERNIZATION"):
        if tier not in html:
            raise RuntimeError("active production tier missing: " + tier)
    for price in ("$29", "$99", "$199"):
        if price not in html:
            raise RuntimeError("active production price missing: " + price)
    for asset in ("app.js", "checkout-submit-bridge.js"):
        if asset in html:
            script_url = urllib.parse.urljoin(base, asset)
            with _get(script_url) as script:
                body = script.read(500_000)
                if script.status != 200 or not body:
                    raise RuntimeError(asset + " unavailable or empty")
                if asset == "app.js" and b"auditosGuarded" not in body:
                    raise RuntimeError("app.js guard marker missing")
                if asset == "checkout-submit-bridge.js" and b"checkout-form" not in body:
                    raise RuntimeError("checkout bridge selector marker missing")
    return "HTTP 200; audit form, active checkout selectors, all 3 tiers/prices and scripts present"


def _check_checkout():
    endpoint = os.getenv("AUDITOS_CHECKOUT_API", "https://web-audit-pi.vercel.app/api/create-order").strip()
    origin = os.getenv("AUDITOS_SITE_ORIGIN", "https://ummehiba290-dev.github.io").strip()
    failures = []
    req = urllib.request.Request(endpoint, data=b"", headers={
        "Origin": origin, "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "content-type",
    }, method="OPTIONS")
    try:
        with urllib.request.urlopen(req, timeout=20) as response:
            options_status = response.status
            allow_origin = response.headers.get("Access-Control-Allow-Origin", "")
            allow_methods = response.headers.get("Access-Control-Allow-Methods", "")
    except urllib.error.HTTPError as exc:
        options_status = exc.code
        allow_origin = exc.headers.get("Access-Control-Allow-Origin", "")
        allow_methods = exc.headers.get("Access-Control-Allow-Methods", "")
    options_valid = options_status in (200, 204) and allow_origin == origin and "POST" in allow_methods.upper()
    print(
        f"[WATCHDOG CHECKOUT] OPTIONS HTTP {options_status}; "
        f"allow_origin={allow_origin or 'missing'}; allow_methods={allow_methods or 'missing'}; valid={options_valid}"
    )
    if not options_valid:
        failures.append(f"OPTIONS CORS invalid (HTTP {options_status}, origin={allow_origin or 'missing'})")

    results = []
    for package, expected_amount in (("DIAGNOSTIC_REPORT", 29), ("TURNKEY_SPEED_BUNDLE", 99), ("ENTERPRISE_MODERNIZATION", 199)):
        payload = json.dumps({"action": "preflight", "package": package}).encode("utf-8")
        post = urllib.request.Request(endpoint, data=payload, headers={
            "Origin": origin, "Content-Type": "application/json", "Accept": "application/json",
            "User-Agent": "Ummehiba-AuditOS-Watchdog/1.0",
        }, method="POST")
        try:
            with urllib.request.urlopen(post, timeout=25) as response:
                status = response.status
                response_origin = response.headers.get("Access-Control-Allow-Origin", "")
                raw = response.read(100_000).decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            status = exc.code
            response_origin = exc.headers.get("Access-Control-Allow-Origin", "")
            raw = exc.read(100_000).decode("utf-8", "replace")
        try:
            body = json.loads(raw)
        except (TypeError, ValueError):
            body = {"non_json_response": _safe(raw)}
        print(
            f"[WATCHDOG CHECKOUT] POST package={package} HTTP {status}; "
            f"allow_origin={response_origin or 'missing'}; response={json.dumps(body, sort_keys=True)}"
        )
        package_info = body.get("package") if isinstance(body, dict) else {}
        post_valid = (
            status == 200 and response_origin == origin and isinstance(body, dict) and
            body.get("success") is True and isinstance(package_info, dict) and
            package_info.get("valid") is True and package_info.get("amount_usd") == expected_amount and
            body.get("chargeable") is False and body.get("order_created") is False and
            body.get("nowpayments_called") is False
        )
        if not post_valid:
            failures.append(f"POST package={package} preflight invalid (HTTP {status})")
        else:
            results.append(str(package) + "=$" + str(expected_amount) + " HTTP " + str(status) + " SAFE_PREFLIGHT")
    if failures:
        raise RuntimeError("; ".join(failures))
    return f"OPTIONS HTTP {options_status}; " + "; ".join(results)


def _check_gmail():
    from commander import EmailCommander
    commander = EmailCommander(audit_mode=True)
    if not commander.verify_connectivity():
        raise RuntimeError("Gmail SMTP/IMAP authentication failed or credentials unavailable")
    return "SMTP and IMAP authentication passed; no message sent"


def _load_crm():
    key = os.getenv("CRM_ENCRYPTION_KEY", "").strip()
    if not key:
        raise RuntimeError("CRM_ENCRYPTION_KEY unavailable")
    from crypto_guard import CryptoGuard
    state = CryptoGuard(key=key).load_crm_state()
    if not isinstance(state, dict):
        raise RuntimeError("encrypted CRM did not return a valid state")
    return state


def _recent_sales_engine_sends_24h():
    base = normalize_supabase_base(os.getenv("SUPABASE_URL", ""))
    key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    if not base or not key:
        return None
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat()
    query = urllib.parse.urlencode({"select": "run_id,emails_sent_count", "created_at": "gte." + cutoff, "order": "created_at.desc", "limit": "200"})
    url = base + "/rest/v1/sales_engine_runs?" + query
    try:
        with _get(url, {"apikey": key, "Authorization": "Bearer " + key, "Accept": "application/json"}) as response:
            rows = json.loads(response.read(500000).decode("utf-8"))
        if not isinstance(rows, list):
            raise RuntimeError("sales_engine_runs returned an invalid 24-hour payload")
        return sum(max(0, int(row.get("emails_sent_count", 0) or 0)) for row in rows if isinstance(row, dict))
    except Exception as exc:
        print(f"[WATCHDOG] sales_engine_runs 24h telemetry unavailable ({type(exc).__name__}); using CRM evidence.")
        return None


def _rolling_send_health(state):
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=24)
    attempts = state.get("outreach_attempts", []) or []
    sent = 0
    discovered = len(state.get("discovered_domains", []) or [])
    discovered += len(state.get("prospect_pool", []) or [])
    for item in attempts:
        if not isinstance(item, dict) or str(item.get("status", "")).upper() != "SENT":
            continue
        stamp = item.get("sent_at") or item.get("attempted_at")
        try:
            when = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
            if when.tzinfo is None:
                when = when.replace(tzinfo=timezone.utc)
            if when >= cutoff:
                sent += 1
        except (TypeError, ValueError):
            continue
    supabase_sent = _recent_sales_engine_sends_24h()
    total_sent = max(sent, supabase_sent or 0)
    if discovered > 0 and total_sent == 0:
        raise RuntimeError(f"zero successful email sends in rolling 24h with {discovered} discovered/queued lead records")
    pending = state.get("prospect_pool", []) or []
    stuck = [x for x in pending if isinstance(x, dict) and str(x.get("status", "")).upper() in {"PENDING", "READY_FOR_DISPATCH", "SEND_FAILED"}]
    telemetry = "unavailable" if supabase_sent is None else str(supabase_sent)
    return f"CRM readable; sends_24h={total_sent} (CRM={sent}, Supabase={telemetry}); discovered_or_queued={discovered}; pending_or_failed_queue={len(stuck)}"


def _check_supabase():
    base = normalize_supabase_base(os.getenv("SUPABASE_URL", ""))
    key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    if not base or not key:
        raise RuntimeError("Supabase URL or service-role key unavailable")
    url = base + "/rest/v1/client_orders?select=order_id&limit=1"
    with _get(url, {"apikey": key, "Authorization": "Bearer " + key, "Accept": "application/json"}) as response:
        if response.status != 200:
            raise RuntimeError(f"Supabase read-only probe HTTP {response.status}")
        response.read(100_000)
    return "read-only client_orders query passed"


def _check_sales_engine_runs_7d():
    """Verify the aggregate-only telemetry feed without reading prospect data."""
    base = normalize_supabase_base(os.getenv("SUPABASE_URL", ""))
    key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    if not base or not key:
        raise RuntimeError("Supabase telemetry credentials unavailable")
    cutoff = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()
    query = urllib.parse.urlencode({
        "select": "run_id,created_at,emails_sent_count,discovered_count,held_count",
        "created_at": "gte." + cutoff, "order": "created_at.desc", "limit": "200",
    })
    url = base + "/rest/v1/sales_engine_runs?" + query
    with _get(url, {"apikey": key, "Authorization": "Bearer " + key, "Accept": "application/json"}) as response:
        rows = json.loads(response.read(500000).decode("utf-8"))
    if not isinstance(rows, list):
        raise RuntimeError("sales_engine_runs returned an invalid payload")
    sent = sum(max(0, int(row.get("emails_sent_count", 0) or 0)) for row in rows)
    discovered = sum(max(0, int(row.get("discovered_count", 0) or 0)) for row in rows)
    held = sum(max(0, int(row.get("held_count", 0) or 0)) for row in rows)
    return f"7d_runs={len(rows)}; discovered={discovered}; held={held}; SMTP-confirmed sends={sent}"



def _notify(component, error):
    hooks = [os.getenv(name, "").strip() for name in (
        "DISCORD_BOSS_WEBHOOK", "DEAL_LOCK_WEBHOOK", "BOSS_DISCORD", "BOSS_DISCORD_WEBHOOK"
    )]
    hooks = list(dict.fromkeys(x for x in hooks if x))
    payload = {
        "content": "@everyone 🚨 CRITICAL AUDITOS ALERT: Engine pipeline stuck or failing. "
                   f"Component: {_safe(component)}. Error: {_safe(error)}. Immediate inspection required.",
        "allowed_mentions": {"parse": ["everyone"]},
    }
    for hook in hooks:
        try:
            status = post_discord_webhook(hook, payload, timeout=10)
            if 200 <= status < 300:
                return True
        except Exception as exc:
            status = getattr(exc, "code", None)
            print(f"[WATCHDOG] Discord alert delivery failed: {type(exc).__name__}" + (f" HTTP {status}" if status else ""))
    return False


def run():
    checks = [
        ("frontend", _check_frontend),
        ("checkout_api_cors", _check_checkout),
        ("gmail_smtp_imap", _check_gmail),
        ("supabase", _check_supabase),
        ("sales_engine_telemetry_7d", _check_sales_engine_runs_7d),
    ]
    failures = []
    for name, check in checks:
        try:
            print(f"[WATCHDOG PASS] {name}: {check()}")
        except Exception as exc:
            detail = f"{type(exc).__name__}: {_safe(exc)}"
            print(f"[WATCHDOG FAIL] {name}: {detail}")
            failures.append((name, detail))
            _notify(name, detail)

    try:
        state = _load_crm()
        print(f"[WATCHDOG PASS] crm_queue: {_rolling_send_health(state)}")
    except Exception as exc:
        detail = f"{type(exc).__name__}: {_safe(exc)}"
        print(f"[WATCHDOG FAIL] crm_queue: {detail}")
        failures.append(("crm_queue", detail))
        _notify("crm_queue", detail)

    print(f"[WATCHDOG RESULT] {'FAIL' if failures else 'HEALTHY'}; failures={len(failures)}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(run())
