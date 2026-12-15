#!/usr/bin/env python3
"""Unmocked fulfillment smoke test against a DEDICATED Supabase sandbox.

This deliberately seeds a synthetic PAID row in the sandbox database. It does NOT
exercise NOWPayments signature verification or the Discord payment webhook; those
require a provider-signed sandbox IPN and are separate checkout tests.

Required environment:
  SUPABASE_URL                  Dedicated sandbox project's URL
  SUPABASE_SERVICE_ROLE_KEY     Sandbox-only service-role key
  WEB_AUDIT_SANDBOX_PROJECT_REF Exact project ref parsed from SUPABASE_URL
  WEB_AUDIT_PRODUCTION_PROJECT_REF Production project ref
  ALLOW_SINGLE_PROJECT_SANDBOX=true only when intentionally using the primary project
  ALLOW_SANDBOX_ORDER_INSERT=true
  ALLOW_SANDBOX_EMAIL=true
  GMAIL_USER / GMAIL_APP_PASSWORD

Optional:
  PAGESPEED_API_KEY
  SANDBOX_OUTPUT_DIR (default: artifacts/live-sandbox)

Primary-project mode is an explicitly authorized exception, guarded by the exact
project ref and ALLOW_SINGLE_PROJECT_SANDBOX=true. It still requires an empty
paid fulfillment queue, explicit order/email opt-ins, and a unique SANDBOX-TEST ID.
"""
from __future__ import annotations

import atexit
import json
import os
import re
import smtplib
import sys
import time
from email.message import EmailMessage
from email.utils import make_msgid
from pathlib import Path
from urllib.parse import quote, urlparse
from urllib.request import Request, urlopen
from urllib.error import HTTPError

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))
_ACTIVE_ORDER_ID = None

from fulfillment.worker import pagespeed_scan, build_optimization_zip
from supabase_url import normalize_supabase_base

TARGET_URL = "https://ummehiba290-dev.github.io/web-audit/"
RECIPIENT = "ummehiba290@gmail.com"
PACKAGE = "CORE_AUDIT_FIX"
AMOUNT = "199.00"


def log(label: str, value) -> None:
    if isinstance(value, (dict, list)):
        value = json.dumps(value, sort_keys=True, default=str)
    print(f"[LIVE-SANDBOX] {label}: {value}", flush=True)


def required_env(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return value


def supabase_request(method: str, path: str, payload=None):
    base = normalize_supabase_base(required_env("SUPABASE_URL"))
    key = required_env("SUPABASE_SERVICE_ROLE_KEY")
    data = None if payload is None else json.dumps(payload, separators=(",", ":")).encode()
    headers = {
        "apikey": key,
        "Authorization": "Bearer " + key,
        "Accept": "application/json",
        "Content-Type": "application/json",
        "Prefer": "return=representation",
    }
    req = Request(base + "/rest/v1/" + path, data=data, headers=headers, method=method)
    with urlopen(req, timeout=35) as response:
        raw = response.read(2_000_000)
        if response.status < 200 or response.status >= 300:
            raise RuntimeError(f"Supabase returned HTTP {response.status}")
    return json.loads(raw.decode()) if raw else None


def rpc(name: str, payload=None):
    return supabase_request("POST", "rpc/" + name, payload or {})


def assert_sandbox_target() -> str:
    if os.getenv("ALLOW_SANDBOX_ORDER_INSERT", "").lower() != "true":
        raise RuntimeError("Set ALLOW_SANDBOX_ORDER_INSERT=true to explicitly authorize sandbox row creation.")
    if os.getenv("ALLOW_SANDBOX_EMAIL", "").lower() != "true":
        raise RuntimeError("Set ALLOW_SANDBOX_EMAIL=true to explicitly authorize the test email.")
    parsed = urlparse(required_env("SUPABASE_URL"))
    if parsed.scheme != "https" or not parsed.hostname:
        raise RuntimeError("SUPABASE_URL must be an HTTPS Supabase project URL.")
    project_ref = parsed.hostname.split(".")[0]
    expected = required_env("WEB_AUDIT_SANDBOX_PROJECT_REF")
    production = required_env("WEB_AUDIT_PRODUCTION_PROJECT_REF")
    if project_ref != expected:
        raise RuntimeError("SUPABASE_URL does not match WEB_AUDIT_SANDBOX_PROJECT_REF.")
    if project_ref == production:
        if os.getenv("ALLOW_SINGLE_PROJECT_SANDBOX", "").lower() != "true":
            raise RuntimeError(
                "Primary-project use requires ALLOW_SINGLE_PROJECT_SANDBOX=true."
            )
        if project_ref != "miunbukzbfzhjpbtzmxa":
            raise RuntimeError(
                "Single-project sandbox mode is restricted to the approved primary project ref."
            )
    if not re.fullmatch(r"[a-z0-9]{15,30}", project_ref):
        raise RuntimeError("Could not validate Supabase project ref.")
    return project_ref


def ensure_queue_empty() -> None:
    # Only sandbox-prefixed rows are relevant to the sandbox queue.
    query = (
        "client_orders?select=id,order_id,delivery_status"
        "&order_id=like.SANDBOX-*"
        "&payment_status=eq.PAID"
        "&delivery_status=in.(QUEUED,RETRY,PROCESSING)"
        "&limit=10"
    )
    rows = supabase_request("GET", query)
    if rows:
        raise RuntimeError(
            "Sandbox queue is not isolated; resolve existing PAID QUEUED/RETRY/PROCESSING rows first."
        )


def smtp_send_with_250(zip_path: Path, report: dict) -> tuple[str, int, str]:
    user = required_env("GMAIL_USER")
    password = required_env("GMAIL_APP_PASSWORD")
    if zip_path.stat().st_size > 20_000_000:
        raise RuntimeError("ZIP exceeds the 20 MB email attachment safety limit.")

    message_id = make_msgid()
    msg = EmailMessage()
    msg["Message-ID"] = message_id
    msg["From"] = f"Ummehiba Enterprises <{user}>"
    msg["To"] = RECIPIENT
    msg["Subject"] = "Sandbox website audit & optimization bundle"
    msg.set_content(
        "Sandbox fulfillment verification completed.\n"
        f"Website: {TARGET_URL}\n"
        f"Mobile performance: {report.get('performance_score')}/100\n"
        f"SEO: {report.get('seo_score')}/100\n"
        "Attached ZIP contains an audit report, optimized same-origin asset copies, "
        "and a Schema.org JSON-LD candidate. No changes were deployed to the live site.\n"
        "Ummehiba Enterprises"
    )
    msg.add_attachment(
        zip_path.read_bytes(), maintype="application", subtype="zip",
        filename="website-optimization-bundle.zip"
    )

    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=35) as smtp:
        smtp.ehlo()
        smtp.login(user, password)
        mail_code, mail_reply = smtp.mail(user)
        if mail_code != 250:
            raise RuntimeError(f"SMTP MAIL command not accepted: {mail_code}")
        rcpt_code, rcpt_reply = smtp.rcpt(RECIPIENT)
        if rcpt_code not in (250, 251):
            raise RuntimeError(f"SMTP recipient not accepted: {rcpt_code}")
        data_code, data_reply = smtp.data(msg.as_bytes())
        if data_code != 250:
            raise RuntimeError(f"SMTP DATA not accepted: {data_code}")
    if not re.fullmatch(r"<[^<>\s]+@[^<>\s]+>", message_id):
        raise RuntimeError("Generated Message-ID failed validation.")
    return message_id, data_code, data_reply.decode("utf-8", "replace")


def _release_unfinished_order(error_code: str = "sandbox_script_incomplete") -> None:
    global _ACTIVE_ORDER_ID
    if _ACTIVE_ORDER_ID:
        try:
            rpc("release_client_order_for_retry", {
                "p_id": _ACTIVE_ORDER_ID,
                "p_error_code": error_code,
            })
            log("Cleanup", f"Unfinished sandbox lease returned to RETRY ({error_code}).")
            _ACTIVE_ORDER_ID = None
        except Exception:
            log("Cleanup", "Could not release sandbox lease; database lease expiry will permit recovery.")


atexit.register(_release_unfinished_order)


def main() -> int:
    global _ACTIVE_ORDER_ID
    project_ref = assert_sandbox_target()
    log("Sandbox project ref", project_ref)
    log("Target URL", TARGET_URL)
    log("Delivery recipient", RECIPIENT)

    ensure_queue_empty()
    stamp = str(int(time.time()))
    order_id = "SANDBOX-TEST-" + stamp
    txid = "0xSANDBOX_VERIFIED_TXID_" + stamp
    payload = {
        "order_id": order_id,
        "client_email": RECIPIENT,
        "target_url": TARGET_URL,
        "package_type": PACKAGE,
        "amount_usd": AMOUNT,
        "pay_currency": "usdtbsc",
        "payment_status": "PAID",
        "delivery_status": "QUEUED",
        "txid": txid,
    }
    inserted = supabase_request("POST", "client_orders", payload)
    if not isinstance(inserted, list) or len(inserted) != 1:
        raise RuntimeError("Supabase did not return exactly one inserted sandbox order.")
    order = inserted[0]
    order_uuid = order.get("id")
    if not order_uuid:
        raise RuntimeError("Inserted sandbox order has no database UUID.")
    _ACTIVE_ORDER_ID = order_uuid
    log("Synthetic order", order_id)
    log("Synthetic sandbox TxID (NOT provider-verified)", txid)
    log("Initial database state", {
        "payment_status": order.get("payment_status"),
        "delivery_status": order.get("delivery_status"),
    })

    claimed_result = rpc("claim_next_sandbox_client_order")
    claimed = claimed_result[0] if isinstance(claimed_result, list) and claimed_result else claimed_result
    if (not isinstance(claimed, dict) or claimed.get("id") != order_uuid
            or not str(claimed.get("order_id", "")).startswith("SANDBOX-")):
        raise RuntimeError("Atomic sandbox-only queue claim did not return this isolated test order.")
    if claimed.get("delivery_status") != "PROCESSING":
        raise RuntimeError("Claimed order did not transition to PROCESSING.")
    log("Queue claim", {"order_id": order_id, "delivery_status": claimed.get("delivery_status")})

    try:
        report = pagespeed_scan(TARGET_URL, os.getenv("PAGESPEED_API_KEY"))
        report["scan_status"] = "COMPLETED"
    except HTTPError as exc:
        if exc.code != 429:
            raise
        # PageSpeed is optional for this fulfillment-path smoke test. A public
        # API quota/rate limit must not prevent ZIP creation and email delivery.
        report = {
            "url": TARGET_URL,
            "final_url": TARGET_URL,
            "strategy": "mobile",
            "performance_score": None,
            "seo_score": None,
            "lcp": None,
            "ttfb": None,
            "seo_issues": [],
            "source": "Google PageSpeed Insights",
            "scan_status": "UNAVAILABLE",
            "scan_error": "HTTP 429: PageSpeed API rate limit/quota exceeded",
        }
        log("PageSpeed warning", report["scan_error"] + "; continuing fulfillment test without PSI scores.")
    log("PageSpeed status", report.get("scan_status"))
    log("Performance Score", report.get("performance_score"))
    log("SEO Score", report.get("seo_score"))
    log("LCP", report.get("lcp"))
    log("TTFB", report.get("ttfb"))

    output_dir = Path(os.getenv("SANDBOX_OUTPUT_DIR", "artifacts/live-sandbox"))
    zip_path = output_dir / (order_uuid + ".zip")
    bundle = build_optimization_zip(TARGET_URL, report, str(zip_path))
    expected_members = {
        "audit_report.json", "audit_summary.html", "optimized_styles.css",
        "schema_structured_data.json", "implementation_guide.txt",
    }
    if set(bundle.get("deliverables", [])) != expected_members or bundle.get("executable_files") != 0:
        raise RuntimeError("Bundle did not satisfy the strict non-executable deliverable allowlist.")
    if not zip_path.is_file() or zip_path.stat().st_size == 0:
        raise RuntimeError("ZIP artifact was not created.")
    import zipfile
    with zipfile.ZipFile(zip_path, "r") as archive:
        members = set(archive.namelist())
        if members != expected_members:
            raise RuntimeError("ZIP member allowlist validation failed.")
        if any(name.lower().endswith((".js", ".mjs", ".cjs", ".exe", ".dll", ".sh", ".bat", ".ps1", ".py")) for name in members):
            raise RuntimeError("Executable file detected in ZIP.")
        for name in expected_members:
            archive.read(name)
    log("ZIP allowlist verification", {"members": sorted(members), "executable_files": 0})
    log("Generated ZIP path", str(zip_path.resolve()))
    log("Bundle details", bundle)

    message_id, smtp_code, smtp_reply = smtp_send_with_250(zip_path, report)
    log("SMTP response", {"code": smtp_code, "reply": smtp_reply})
    log("SMTP Message-ID", message_id)

    saved = rpc("mark_client_order_delivered", {
        "p_id": order_uuid,
        "p_message_id": message_id,
        "p_report": report,
    })
    if not isinstance(saved, dict) or saved.get("status") != "DELIVERED":
        raise RuntimeError("mark_client_order_delivered did not confirm DELIVERED.")
    final_rows = supabase_request(
        "GET",
        "client_orders?select=order_id,payment_status,delivery_status,delivery_message_id"
        "&id=eq." + quote(str(order_uuid), safe=""),
    )
    if not isinstance(final_rows, list) or len(final_rows) != 1:
        raise RuntimeError("Could not read back finalized sandbox order.")
    final = final_rows[0]
    if final.get("delivery_status") != "DELIVERED" or final.get("delivery_message_id") != message_id:
        raise RuntimeError("Database read-back did not confirm DELIVERED and matching Message-ID.")

    _ACTIVE_ORDER_ID = None
    # Delete only the three specifically identified historical sandbox failures,
    # and only after this fresh synthetic order has been confirmed DELIVERED.
    stale_path = (
        "client_orders?order_id=like.SANDBOX-TEST-*"
        "&delivery_status=eq.FAILED_REVIEW"
        "&delivery_error_code=eq.sandbox_script_incomplete"
    )
    deleted = supabase_request("DELETE", stale_path)
    deleted_count = len(deleted) if isinstance(deleted, list) else 0
    log("Historical sandbox cleanup", {
        "filter": "SANDBOX-TEST-* + FAILED_REVIEW + sandbox_script_incomplete",
        "deleted_rows": deleted_count,
        "non_sandbox_rows_touched": 0,
    })
    log("Final database state", final)
    log("RESULT", "PASS — sandbox fulfillment path verified; no production flags were changed.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        log("RESULT", "FAIL — " + type(exc).__name__ + ": " + str(exc))
        _release_unfinished_order("sandbox_" + type(exc).__name__.lower())
        raise SystemExit(1)
