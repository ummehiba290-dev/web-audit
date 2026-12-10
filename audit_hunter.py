"""Global, diagnostics-only website auditor. No email, replies, or messaging."""
from __future__ import annotations
import argparse, ipaddress, json, re, socket, time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import Request
from safe_http import safe_urlopen
from urllib.error import URLError, HTTPError

try:
    import dns.resolver
except ImportError:
    dns = None
else:
    dns = dns.resolver

OFFICIAL_EMAIL = "ummehiba290@gmail.com"
AUDIT_PORTAL_URL = "https://ummehiba290-dev.github.io/web-audit/"
MAILING_ADDRESS = "71-75 Shelton Street, Covent Garden, London, WC2H 9JQ, UK"
PACKAGES = {"Core Audit Fix": "$199", "Comprehensive Growth Suite": "$499"}
OPT_OUT_TEXT = "Reply STOP to opt out"
OUTREACH_ENABLED = False
AUTO_REPLY_ENABLED = False
TARGETS_FILE, HISTORY_FILE, REPLIED_FILE = Path("audit_targets.txt"), Path("audited_history.json"), Path("audit_replied_threads.json")
TIMEOUT_SECONDS = 10
USER_AGENT = "Ummehiba-Global-Web-Audit/2.0 (+https://ummehiba290-dev.github.io/web-audit/)"
PHONE_OR_WHATSAPP = re.compile(r"(?:\+\s?92|\b0092\b|wa\.me/|api\.whatsapp\.com|whatsapp)", re.I)

def brand_lock_ok():
    return (OFFICIAL_EMAIL == "ummehiba290@gmail.com"
        and AUDIT_PORTAL_URL == "https://ummehiba290-dev.github.io/web-audit/"
        and MAILING_ADDRESS == "71-75 Shelton Street, Covent Garden, London, WC2H 9JQ, UK"
        and PACKAGES == {"Core Audit Fix": "$199", "Comprehensive Growth Suite": "$499"}
        and OPT_OUT_TEXT == "Reply STOP to opt out"
        and not OUTREACH_ENABLED and not AUTO_REPLY_ENABLED)

def assert_no_phone_or_whatsapp(text):
    if PHONE_OR_WHATSAPP.search(text or ""):
        raise ValueError("Phone number / WhatsApp content is blocked by policy")

def normalize_domain(value):
    raw = (value or "").strip()
    if not raw or raw.startswith("#"): return ""
    parsed = urlparse(raw if "://" in raw else "https://" + raw)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError(f"Invalid website target: {value!r}")
    host = parsed.hostname.encode("idna").decode("ascii").lower().rstrip(".")
    if host.startswith("www."): host = host[4:]
    labels = host.split(".")
    label_pattern = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
    if (len(host) > 253 or len(labels) < 2
            or any(not label_pattern.fullmatch(label) for label in labels)):
        raise ValueError(f"Invalid public domain: {value!r}")
    return host

def _assert_public_host(domain):
    try: addresses = {item[4][0] for item in socket.getaddrinfo(domain, 443, type=socket.SOCK_STREAM)}
    except OSError as exc: raise ValueError(f"DNS resolution failed for {domain}: {exc}") from exc
    if not addresses: raise ValueError(f"No address records for {domain}")
    for address in addresses:
        if not ipaddress.ip_address(address).is_global:
            raise ValueError(f"Non-public address blocked for {domain}: {address}")

def _fetch_headers_and_html(domain):
    _assert_public_host(domain)
    request = Request(f"https://{domain}/", headers={"User-Agent": USER_AGENT, "Accept": "text/html,*/*;q=0.8"})
    started = time.perf_counter()
    try:
        with safe_urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            ttfb = round((time.perf_counter() - started) * 1000, 2)
            headers = {k.lower(): v for k, v in response.headers.items()}
            body = response.read(512_000).decode("utf-8", errors="replace")
            return ttfb, headers, body, None
    except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
        return None, {}, "", f"{type(exc).__name__}: {exc}"

def check_mx(domain):
    if dns is None: return {"status": "unavailable", "records": []}
    try:
        resolver = dns.Resolver(); resolver.timeout = 3; resolver.lifetime = 5
        records = sorted(str(item.exchange).rstrip(".") for item in resolver.resolve(domain, "MX"))
        null_mx = records == [""] or any(item == "." for item in records)
        return {"status": "null_mx" if null_mx else ("present" if records else "missing"), "records": records}
    except dns.NXDOMAIN: return {"status": "nxdomain", "records": []}
    except dns.NoAnswer: return {"status": "missing", "records": []}
    except Exception as exc: return {"status": "error", "records": [], "error": type(exc).__name__}

def detect_schema(html):
    checks = {
        "JSON-LD": bool(re.search(r'<script[^>]+type=[\'"]application/ld\+json[\'"]', html, re.I)),
        "Microdata": bool(re.search(r'\bitemscope\b', html, re.I) and re.search(r'\bitemtype\s*=', html, re.I)),
        "RDFa": bool(re.search(r'\btypeof\s*=', html, re.I) or re.search(r'\bvocab\s*=', html, re.I)),
    }
    types = [name for name, present in checks.items() if present]
    return {"detected": bool(types), "types": types}

def audit_domain(value):
    domain = normalize_domain(value)
    if not domain: raise ValueError("Empty target")
    ttfb, headers, html, error = _fetch_headers_and_html(domain)
    return {"domain": domain, "audited_at": datetime.now(timezone.utc).isoformat(),
        "ttfb_ms": ttfb, "hsts": "present" if "strict-transport-security" in headers else ("missing" if not error else "unknown"),
        "schema": detect_schema(html) if html else {"detected": False, "types": []},
        "mx": check_mx(domain), "http_error": error, "measurement": "live_http_response_headers"}

def load_json_list(path):
    if not path.exists(): return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"State file is unreadable: {path}") from exc

def save_json(path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

def load_targets(path=TARGETS_FILE):
    if not path.exists(): return []
    targets = [normalize_domain(line) for line in path.read_text(encoding="utf-8").splitlines()]
    return list(dict.fromkeys(item for item in targets if item))

def run(targets):
    if not brand_lock_ok(): raise RuntimeError("Canonical brand lock failed")
    history = load_json_list(HISTORY_FILE)
    audited = {str(item.get("domain", "")).lower() if isinstance(item, dict) else str(item).lower() for item in history}
    results = []
    for domain in targets:
        if domain in audited:
            print(f"[SKIP] Already audited: {domain}"); continue
        try:
            result = audit_domain(domain); results.append(result); history.append(result)
            print(f"[AUDIT] {domain}: TTFB={result['ttfb_ms']}ms HSTS={result['hsts']} Schema={result['schema']['detected']}")
        except Exception as exc: print(f"[SKIP] {domain}: {type(exc).__name__}: {exc}")
    save_json(HISTORY_FILE, history)
    if not REPLIED_FILE.exists(): save_json(REPLIED_FILE, [])
    return results

def main():
    parser = argparse.ArgumentParser(description="Global diagnostics-only website auditor")
    parser.add_argument("--targets", default=str(TARGETS_FILE))
    args = parser.parse_args()
    targets = load_targets(Path(args.targets))
    print(f"Global audit mode: {len(targets)} unique public-domain targets loaded.")
    print("Outbound email: OFF | Automatic replies: OFF | Discord messaging: OFF")
    results = run(targets)
    print(f"Completed {len(results)} new website diagnostics.")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
