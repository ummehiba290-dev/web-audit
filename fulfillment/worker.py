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
from supabase_url import normalize_supabase_base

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

def build_optimization_zip(url, report, output_path, package_code=None):
    """Build the exact five-file Option B archive in memory before writing it."""
    from html import escape
    from io import BytesIO
    html = read_public(url).decode("utf-8", "replace")
    page = Page(); page.feed(html); base = urlsplit(url)
    css_chunks=[]; seen=set()
    for raw in page.css[:30]:
        asset_url=urljoin(url,raw); parsed=urlsplit(asset_url)
        if parsed.scheme not in ("http","https") or parsed.hostname != base.hostname: continue
        asset_url=urlunsplit((parsed.scheme,parsed.netloc,parsed.path,parsed.query,""))
        if asset_url in seen: continue
        seen.add(asset_url)
        try:
            source=read_public(asset_url,5_000_000)
            css=minify_css(source.decode("utf-8","replace"))
            if css: css_chunks.append(css)
        except Exception: continue
    for match in re.finditer(r"<style\b[^>]*>([\s\S]*?)</style\s*>",html,re.I):
        if match.group(1).strip(): css_chunks.append(minify_css(match.group(1)))
    perf=report.get("performance_score"); seo=report.get("seo_score")
    lcp=(report.get("lcp") or {}).get("display") or "Unavailable"
    ttfb=(report.get("ttfb") or {}).get("display") or "Unavailable"
    report_html="""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Interactive website audit report</title><style>body{font:16px/1.6 system-ui;max-width:850px;margin:3rem auto;padding:0 1rem;color:#172033}article{border:1px solid #ccd3df;border-radius:12px;padding:1rem;margin:1rem 0}summary{cursor:pointer;font-weight:700}button{padding:.65rem 1rem;cursor:pointer}</style></head><body><h1>Website performance audit</h1><p><strong>Website:</strong> <a href="{url}">{url}</a></p><article><h2>Measured results</h2><p>Mobile performance: {perf}/100</p><p>Technical SEO: {seo}/100</p><p>LCP: {lcp}</p><p>TTFB: {ttfb}</p></article><article><details open><summary>Findings and next steps</summary><p>Review the attached CSS against your theme and accessibility requirements. Test changes on staging before production.</p><p>Scores are measurements from this audit run, not ranking or revenue guarantees.</p></details></article><button type="button" id="copy-summary">Copy audit summary</button><p id="copy-status" aria-live="polite"></p><script>document.getElementById('copy-summary').addEventListener('click',async()=>{const t=document.querySelector('article').innerText;try{await navigator.clipboard.writeText(t);document.getElementById('copy-status').textContent='Summary copied.'}catch(_){document.getElementById('copy-status').textContent='Copy unavailable; select the report text manually.'}});</script></body></html>"""
    for placeholder, value in {
        "{url}": escape(str(url), quote=True),
        "{perf}": escape(str(perf if perf is not None else "Unavailable")),
        "{seo}": escape(str(seo if seo is not None else "Unavailable")),
        "{lcp}": escape(str(lcp)),
        "{ttfb}": escape(str(ttfb)),
    }.items():
        report_html = report_html.replace(placeholder, value)
    critical_css="\n\n".join(x for x in css_chunks if x) or "/* No same-origin critical CSS could be safely extracted. */"
    defer_loader="""/* Optional source helper. It loads only assets explicitly marked data-defer-src. */
(function () {
  "use strict";
  function loadDeferredAssets() {
    document.querySelectorAll("script[data-defer-src]").forEach(function (node) {
      var src = node.getAttribute("data-defer-src");
      if (!src || node.dataset.deferLoaded === "true") return;
      var script = document.createElement("script");
      script.src = src; script.async = true; script.dataset.optionBLoaded = "true";
      node.dataset.deferLoaded = "true"; node.parentNode.insertBefore(script, node.nextSibling);
    });
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", loadDeferredAssets, { once: true });
  else loadDeferredAssets();
})();"""
    image_guide="""# Image optimization guide

1. Keep an original backup. Export photographs as WebP; use AVIF where your pipeline and target browsers support it.
2. Generate responsive widths (for example 480w, 800w, 1200w) and use srcset/sizes that match the layout.
3. Retain a sensible fallback src, intrinsic width and height, and descriptive alt text.
4. Lazy-load below-the-fold images; do not lazy-load the likely Largest Contentful Paint image.
5. Compare visual quality, transparency, crop and mobile rendering before publishing.
6. Measure again with PageSpeed Insights after staging deployment. Results vary by device, network, cache and content.
"""
    readme="""UMMEHIBA ENTERPRISES — OPTION B TURNKEY FILE BUNDLE

Exactly five reviewable files are included. No account access or client credentials are required.
Nothing has been installed, uploaded, or deployed to your website.

FILES
1. audit-report.html — interactive report with measured audit results.
2. critical-speed.css — extracted/minified CSS candidate; review before use.
3. defer-loader.js — optional JavaScript source helper; it loads only scripts you explicitly mark.
4. image-optimization-guide.md — WebP/AVIF and responsive image guidance.
5. README.txt — these installation notes.

SAFE INSTALLATION
1. Back up your website and retain the current theme/assets.
2. Open audit-report.html locally and review findings.
3. Ask your existing website maintainer to review CSS and JavaScript source.
4. Test changes in staging; do not paste unreviewed code into production.
5. Convert and test images using the accompanying guide.
6. Deploy only after your approval and successful staging tests.

This is a file-only, non-invasive handoff. It does not require GitHub, Vercel, cPanel, FTP, SSH, or hosting credentials.
"""
    if str(package_code or "").upper() == "ENTERPRISE_MODERNIZATION":
        readme += "\n\nENTERPRISE ARCHITECTURE MODERNIZATION BLUEPRINT\n1. Establish a baseline: map page templates, critical journeys, dependencies, Core Web Vitals and deployment constraints.\n2. Prioritize reversible changes first: image delivery, font loading, cache headers, unused CSS/JS and render-blocking resources.\n3. Define target architecture: component boundaries, asset pipeline, CDN/cache strategy, observability and rollback plan.\n4. Stage modernization in reversible milestones; preserve URLs, analytics, accessibility and structured data.\n5. Validate each milestone with before/after field and lab measurements. Do not promise ranking or conversion outcomes.\n6. Obtain owner approval and have the current maintainer implement and test production changes.\n"
    files={"audit-report.html":report_html,"critical-speed.css":critical_css,"defer-loader.js":defer_loader,"image-optimization-guide.md":image_guide,"README.txt":readme}
    phone_re=re.compile(r"(?<!\w)(?:\+\d{8,15}|0\d{9,14}|\d{3,4}[- .]\d{3,4}[- .]\d{3,4})(?!\w)")
    for name,content in files.items():
        if phone_re.search(content) or re.search(r"(?:wa\.me|api\.whatsapp\.com)",content,re.I):
            raise ValueError("Contact-policy violation in Option B deliverable: "+name)
    buffer=BytesIO()
    with zipfile.ZipFile(buffer,"w",zipfile.ZIP_DEFLATED) as archive:
        for name,content in files.items(): archive.writestr(name,content.encode("utf-8"))
    payload=buffer.getvalue()
    out=Path(output_path); out.parent.mkdir(parents=True,exist_ok=True); out.write_bytes(payload)
    with zipfile.ZipFile(BytesIO(payload),"r") as archive:
        names=set(archive.namelist())
        if names != set(files): raise RuntimeError("Option B archive must contain the exact five approved files.")
        forbidden=(".exe",".dll",".sh",".bat",".ps1",".bin",".py",".com")
        if any(n.lower().endswith(forbidden) for n in names): raise RuntimeError("Forbidden binary or OS executable found.")
    return {"zip_path":str(out),"assets_found":len(page.css),"assets_optimized":len(css_chunks),"deliverables":sorted(files),"os_executable_files":0,"javascript_source_included":True,"bytes":len(payload)}

def send_delivery_email(email,url,report,zip_path):
    user=os.getenv("GMAIL_SMTP_USER","").strip() or os.getenv("GMAIL_USER","").strip()
    password=os.getenv("GMAIL_SMTP_APP_PASSWORD","").strip() or os.getenv("GMAIL_APP_PASSWORD","").strip()
    if not user or not password: raise RuntimeError("Gmail SMTP credentials missing")
    p=Path(zip_path)
    if not p.is_file() or p.stat().st_size>20_000_000: raise RuntimeError("ZIP missing or too large for safe email attachment")
    mid=make_msgid(); msg=EmailMessage()
    msg["Message-ID"]=mid; msg["From"]=f"Ummehiba Enterprises <{user}>"; msg["To"]=email
    msg["Subject"]=f"Website audit & Option B turnkey bundle — {urlsplit(url).hostname}"
    lcp=report.get("lcp") or {}; ttfb=report.get("ttfb") or {}
    footer="\n".join(["Best regards,","Ummehiba Enterprises","71-75 Shelton Street","Covent Garden","London, WC2H 9JQ","United Kingdom","This is an advertisement from Ummehiba Enterprises.","Reply STOP to opt out of future performance insights."])
    body="\n".join(["Hello,","Your audit report and five-file Option B turnkey bundle are attached.",f"Website: {url}",f"Mobile performance: {report.get('performance_score')}/100",f"SEO: {report.get('seo_score')}/100",f"LCP: {lcp.get('display') or 'Unavailable'}",f"TTFB: {ttfb.get('display') or 'Unavailable'}","No account access or client credentials are required. Nothing has been installed or deployed.","",footer])
    phone_re=re.compile(r"(?<!\w)(?:\+\d{8,15}|0\d{9,14}|\d{3,4}[- .]\d{3,4}[- .]\d{3,4})(?!\w)")
    if phone_re.search(body) or re.search(r"(?:wa\.me|api\.whatsapp\.com)",body,re.I): raise ValueError("Contact-policy violation in delivery email.")
    msg.set_content(body)
    msg.add_attachment(p.read_bytes(),maintype="application",subtype="zip",filename="option-b-turnkey-bundle.zip")
    with smtplib.SMTP_SSL("smtp.gmail.com",465,timeout=30) as smtp:
        smtp.login(user,password); refused=smtp.send_message(msg)
        if refused: raise RuntimeError("SMTP recipient refused")
    if not re.fullmatch(r"<[^<>\s]+@[^<>\s]+>",mid): raise RuntimeError("Invalid Message-ID")
    return mid

def deliver_order(order, output_dir):
    report=pagespeed_scan(order["target_url"],os.getenv("PAGESPEED_API_KEY"))
    bundle=build_optimization_zip(order["target_url"],report,str(Path(output_dir)/(str(order["id"])+".zip")),order.get("package_type"))
    mid=send_delivery_email(order["client_email"],order["target_url"],report,bundle["zip_path"])
    return {"report":report,"bundle":bundle,"message_id":mid}

def _normalise_supabase_base(value):
    return normalize_supabase_base(value)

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

