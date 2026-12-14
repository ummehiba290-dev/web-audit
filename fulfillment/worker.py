"""Real PageSpeed audit, optimization ZIP and SMTP-accepted delivery."""
import json, os, re, smtplib, tempfile, uuid, zipfile
from pathlib import Path
from urllib.parse import urlencode, urljoin, urlsplit, urlunsplit
from urllib.request import Request
from guardian import notify_red_alert, retry_operation
from email.message import EmailMessage
from email.utils import make_msgid
from html.parser import HTMLParser
from safe_http import safe_urlopen, validate_public_http_url

PSI="https://www.googleapis.com/pagespeedonline/v5/runPagespeed"
def read_public(url, limit=2_000_000, timeout=25):
    validate_public_http_url(url)
    req=Request(url,headers={"User-Agent":"UmmehibaAuditBot/1.0","Accept":"*/*"})
    def _fetch():
        with safe_urlopen(req, timeout=timeout) as response:
            return response.read(limit + 1)
    data = retry_operation(_fetch, component="fulfillment.http_read")
    if len(data)>limit: raise ValueError("Resource exceeds configured size limit")
        return data

class Page(HTMLParser):
    def __init__(self):
        super().__init__(); self.css=[]; self.js=[]; self.title=""; self._title=False; self._parts=[]; self.meta={}; self.canonical=""
    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        if tag=="title": self._title=True
        if tag=="link" and "stylesheet" in a.get("rel","").lower().split() and a.get("href"): self.css.append(a["href"])
        if tag=="script" and a.get("src"): self.js.append(a["src"])
        if tag=="link" and a.get("rel","").lower()=="canonical": self.canonical=a.get("href","")
        if tag=="meta":
            k=(a.get("name") or a.get("property") or "").lower()
            if k and a.get("content"): self.meta[k]=a["content"]
    def handle_endtag(self,tag):
        if tag=="title": self._title=False; self.title=" ".join("".join(self._parts).split())
    def handle_data(self,data):
        if self._title: self._parts.append(data)

def pagespeed_scan(url, api_key=None):
    params={"url":url,"strategy":"mobile","category":["performance","seo"]}
    if api_key: params["key"]=api_key
    data=json.loads(read_public(PSI+"?"+urlencode(params,doseq=True),8_000_000,95))
    lr=data.get("lighthouseResult") or {}; cats=lr.get("categories") or {}; audits=lr.get("audits") or {}
    def score(k):
        v=(cats.get(k) or {}).get("score"); return round(v*100) if isinstance(v,(int,float)) else None
    def metric(k):
        a=audits.get(k) or {}; v=a.get("numericValue")
        return {"value":v,"unit":a.get("numericUnit"),"display":a.get("displayValue")} if isinstance(v,(int,float)) else None
    issues=[{"id":k,"title":v.get("title"),"score":v.get("score"),"display":v.get("displayValue")}
            for k,v in audits.items() if k.startswith("seo-") and v.get("score") is not None and v.get("score")<1]
    return {"url":url,"final_url":lr.get("finalDisplayedUrl") or lr.get("finalUrl") or url,
            "strategy":"mobile","fetch_time":lr.get("fetchTime"),"performance_score":score("performance"),
            "seo_score":score("seo"),"lcp":metric("largest-contentful-paint"),
            "ttfb":metric("server-response-time"),"seo_issues":issues,
            "source":"Google PageSpeed Insights / Lighthouse"}

def minify_css(s):
    s=re.sub(r"/\*[\s\S]*?\*/","",s); s=re.sub(r"\s+"," ",s)
    return re.sub(r"\s*([{}:;,>])\s*",r"\1",s).strip()
def minify_js(s):
    import rjsmin
    return rjsmin.jsmin(s)

def build_optimization_zip(url, report, output_path):
    """Build a strictly non-executable client bundle; JavaScript is never packaged."""
    from html import escape

    html = read_public(url).decode("utf-8", "replace")
    page = Page()
    page.feed(html)
    base = urlsplit(url)

    css_chunks = []
    seen = set()
    css_assets = []
    for raw in page.css:
        if len(css_assets) >= 30:
            break
        asset_url = urljoin(url, raw)
        parsed = urlsplit(asset_url)
        if parsed.scheme not in ("http", "https") or parsed.hostname != base.hostname:
            continue
        asset_url = urlunsplit((parsed.scheme, parsed.netloc, parsed.path, parsed.query, ""))
        if asset_url in seen:
            continue
        seen.add(asset_url)
        try:
            source_bytes = read_public(asset_url, 5_000_000)
            optimized = minify_css(source_bytes.decode("utf-8", "replace"))
            if optimized:
                css_chunks.append(optimized)
                css_assets.append({"url": asset_url, "bytes_before": len(source_bytes),
                                   "bytes_after": len(optimized.encode("utf-8"))})
        except Exception as exc:
            css_assets.append({"url": asset_url, "error": type(exc).__name__})

    # Inline styles are safe CSS deliverables; script elements and .js URLs
    # are deliberately ignored and no JavaScript is downloaded or archived.
    for match in re.finditer(r"<style\b[^>]*>([\s\S]*?)</style\s*>", html, re.IGNORECASE):
        source = match.group(1)
        if source.strip():
            css_chunks.append(minify_css(source))

    schema = {
        "@context": "https://schema.org",
        "@type": "WebSite",
        "url": page.canonical or url,
        "name": page.title or page.meta.get("og:site_name") or (base.hostname or ""),
    }
    description = page.meta.get("description") or page.meta.get("og:description")
    if description:
        schema["description"] = description

    perf = report.get("performance_score")
    seo = report.get("seo_score")
    summary_html = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Website audit summary</title></head><body>
<h1>Website audit summary</h1>
<p><strong>Website:</strong> <a href="{url}">{url}</a></p>
<p><strong>Mobile performance:</strong> {perf}</p>
<p><strong>SEO:</strong> {seo}</p>
<p><strong>Scan status:</strong> {status}</p>
<p>This is an advisory report. No website files were changed or deployed.</p>
</body></html>""".format(
        url=escape(str(url), quote=True), perf=escape(str(perf if perf is not None else "Unavailable")),
        seo=escape(str(seo if seo is not None else "Unavailable")),
        status=escape(str(report.get("scan_status", "UNKNOWN"))),
    )
    guide = """UMMEHIBA ENTERPRISES — IMPLEMENTATION GUIDE

This archive contains non-executable audit and implementation reference files only.

1. Review audit_report.json and audit_summary.html.
2. Review optimized_styles.css before using it. It combines minified same-origin and inline CSS found during the scan.
3. Review schema_structured_data.json. Treat it as a candidate and validate business facts before publishing.
4. Back up your website and test any proposed CSS or structured-data changes in a staging environment.
5. Have your website administrator review compatibility, accessibility, caching, and SEO effects.
6. Deploy changes only after explicit authorization and successful staging tests.

SECURITY NOTE
This ZIP intentionally contains no JavaScript files, scripts, executables, or installable code.
No changes have been deployed to the live website.
"""

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    archive_files = {
        "audit_report.json": json.dumps(report, indent=2, ensure_ascii=False),
        "audit_summary.html": summary_html,
        "optimized_styles.css": "\n\n".join(x for x in css_chunks if x),
        "schema_structured_data.json": json.dumps(schema, indent=2, ensure_ascii=False),
        "implementation_guide.txt": guide,
    }
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in archive_files.items():
            archive.writestr(name, content.encode("utf-8"))

    # Fail closed if any unexpected or executable member enters the archive.
    with zipfile.ZipFile(out, "r") as archive:
        names = set(archive.namelist())
        expected = set(archive_files)
        if names != expected:
            raise RuntimeError("ZIP contents differ from the approved non-executable allowlist.")
        if any(name.lower().endswith((".js", ".mjs", ".cjs", ".exe", ".dll", ".sh", ".bat", ".ps1", ".py")) for name in names):
            raise RuntimeError("Executable content detected in client ZIP.")
        for info in archive.infolist():
            if info.file_size > 10_000_000:
                raise RuntimeError("ZIP member exceeds the per-file safety limit.")

    return {
        "zip_path": str(out),
        "assets_found": len(page.css),
        "assets_optimized": len(css_chunks),
        "css_assets": css_assets,
        "deliverables": sorted(archive_files),
        "executable_files": 0,
        "bytes": out.stat().st_size,
    }

def send_delivery_email(email,url,report,zip_path):
    user=os.getenv("GMAIL_USER","").strip(); password=os.getenv("GMAIL_APP_PASSWORD","").strip()
    if not user or not password: raise RuntimeError("Gmail SMTP credentials missing")
    p=Path(zip_path)
    if not p.is_file() or p.stat().st_size>20_000_000: raise RuntimeError("ZIP missing or too large for safe email attachment")
    mid=make_msgid()
    msg=EmailMessage(); msg["Message-ID"]=mid; msg["From"]=f"Ummehiba Enterprises <{user}>"; msg["To"]=email
    msg["Subject"]=f"Website audit & optimization bundle — {urlsplit(url).hostname}"
    lcp=report.get("lcp") or {}; ttfb=report.get("ttfb") or {}
    msg.set_content("\n".join(["Hello,","Your audit report and tailored ZIP bundle are attached.",
      f"Website: {url}",f"Mobile performance: {report.get('performance_score')}/100",
      f"SEO: {report.get('seo_score')}/100",f"LCP: {lcp.get('display') or 'Unavailable'}",
      f"TTFB: {ttfb.get('display') or 'Unavailable'}",
      "The ZIP contains optimized asset copies and JSON-LD candidate. It has not been deployed.",
      "Production changes require your authorized repository/hosting connection.",
      "Ummehiba Enterprises | ummehiba290@gmail.com"]))
    msg.add_attachment(p.read_bytes(),maintype="application",subtype="zip",filename="website-optimization-bundle.zip")
    with smtplib.SMTP_SSL("smtp.gmail.com",465,timeout=30) as smtp:
        smtp.login(user,password); refused=smtp.send_message(msg)
        if refused: raise RuntimeError("SMTP recipient refused")
    if not re.fullmatch(r"<[^<>\s]+@[^<>\s]+>",mid): raise RuntimeError("Invalid Message-ID")
    return mid

def deliver_order(order, output_dir):
    report=pagespeed_scan(order["target_url"],os.getenv("PAGESPEED_API_KEY"))
    bundle=build_optimization_zip(order["target_url"],report,str(Path(output_dir)/(str(order["id"])+".zip")))
    mid=send_delivery_email(order["client_email"],order["target_url"],report,bundle["zip_path"])
    return {"report":report,"bundle":bundle,"message_id":mid}

def _normalise_supabase_base(value):
    """Accept either a project URL or a project URL ending in /rest/v1."""
    base = str(value or "").strip().rstrip("/")
    suffix = "/rest/v1"
    while base.lower().endswith(suffix):
        base = base[:-len(suffix)].rstrip("/")
    return base


def _supabase_rpc(base, key, name, payload=None):
    """Call a public-schema RPC and preserve actionable PostgREST diagnostics."""
    import urllib.error
    import urllib.request

    base = _normalise_supabase_base(base)
    if not base:
        raise RuntimeError("Supabase URL is missing or invalid.")
    endpoint = base + "/rest/v1/rpc/" + name
    data = json.dumps(payload or {}).encode("utf-8")
    req = urllib.request.Request(
        endpoint,
        data=data,
        headers={
            "apikey": key,
            "Authorization": "Bearer " + key,
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Content-Profile": "public",
            "Accept-Profile": "public",
            "Prefer": "return=representation",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=25) as response:
            raw = response.read(2_000_000)
    except urllib.error.HTTPError as exc:
        # PostgREST returns a structured JSON body (often PGRST202 when the
        # function is missing from the schema cache). Keep it in Actions logs
        # so operators can distinguish a bad URL, missing RPC, and privilege error.
        try:
            detail = exc.read(16_384).decode("utf-8", "replace")
        except Exception:
            detail = ""
        detail = " ".join(detail.split())[:4000]
        raise RuntimeError(
            f"Supabase RPC {name} failed: HTTP {exc.code} {exc.reason}; "
            f"endpoint_host={urlsplit(endpoint).hostname or 'invalid'}; "
            f"PostgREST detail={detail or 'no response body'}"
        ) from exc
    return json.loads(raw.decode("utf-8")) if raw else None


def execute_fulfillment_queue():
    """Atomically lease only verified PAID non-sandbox orders and deliver them."""
    base = _normalise_supabase_base(os.getenv("SUPABASE_URL", ""))
    key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "")
    if not base or not key:
        raise RuntimeError("Supabase worker credentials missing")
    results = []
    with tempfile.TemporaryDirectory(prefix="ummehiba-delivery-") as work:
        for _ in range(2):
            claimed = _supabase_rpc(base, key, "claim_next_client_order")
            if not claimed:
                break
            order = claimed[0] if isinstance(claimed, list) else claimed
            if not isinstance(order, dict) or not order.get("id"):
                raise RuntimeError("Queue claim returned an invalid order")
            if str(order.get("order_id", "")).startswith("SANDBOX-"):
                _supabase_rpc(base, key, "release_client_order_for_retry", {
                    "p_id": order["id"], "p_error_code": "sandbox_order_blocked_by_production_worker",
                })
                raise RuntimeError("Production queue isolation violation: sandbox order was claimed.")
            try:
                if not order.get("target_url") or not order.get("client_email"):
                    raise ValueError("incomplete_paid_order")
                result = deliver_order(order, work)
                saved = _supabase_rpc(base, key, "mark_client_order_delivered", {
                    "p_id": order["id"],
                    "p_message_id": result["message_id"],
                    "p_report": result["report"],
                })
                if not isinstance(saved, dict) or saved.get("status") != "DELIVERED":
                    raise RuntimeError("Database did not confirm delivery state")
                results.append({"id": order["id"], "status": "DELIVERED",
                                "message_id": result["message_id"]})
            except Exception as exc:
                try:
                    _supabase_rpc(base, key, "release_client_order_for_retry", {
                        "p_id": order["id"], "p_error_code": type(exc).__name__,
                    })
                except Exception:
                    pass
                notify_red_alert(
                    "fulfillment.order_delivery",
                    exc,
                    "Inspect the order and delivery logs. The order was released for retry; verify SMTP acceptance and Supabase state before any manual replay.",
                )
                results.append({"id": order["id"], "status": "FAILED_RETRY",
                                "error": type(exc).__name__})
    return results


def execute_fulfillment_queue_guarded():
    """Guarded worker entrypoint: fatal queue/service errors page the operator."""
    try:
        return execute_fulfillment_queue()
    except Exception as exc:
        notify_red_alert(
            "fulfillment.worker",
            exc,
            "Check Supabase URL/service-role permissions and Gmail authentication. Pause fulfillment until service and queue state are verified.",
        )
        raise

