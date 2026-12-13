"""Real PageSpeed audit, optimization ZIP and SMTP-accepted delivery."""
import json, os, re, smtplib, tempfile, uuid, zipfile
from pathlib import Path
from urllib.parse import urlencode, urljoin, urlsplit, urlunsplit
from urllib.request import Request
from email.message import EmailMessage
from email.utils import make_msgid
from html.parser import HTMLParser
from safe_http import safe_urlopen, validate_public_http_url

PSI="https://www.googleapis.com/pagespeedonline/v5/runPagespeed"
def read_public(url, limit=2_000_000, timeout=25):
    validate_public_http_url(url)
    req=Request(url,headers={"User-Agent":"UmmehibaAuditBot/1.0","Accept":"*/*"})
    with safe_urlopen(req,timeout=timeout) as r:
        data=r.read(limit+1)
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
    html=read_public(url).decode("utf-8","replace"); p=Page(); p.feed(html)
    base=urlsplit(url); assets=[]; seen=set()
    for kind,urls in (("css",p.css),("js",p.js)):
        for raw in urls:
            if len(assets)>=30: break
            u=urljoin(url,raw); q=urlsplit(u)
            if q.scheme not in ("http","https") or q.hostname!=base.hostname: continue
            u=urlunsplit((q.scheme,q.netloc,q.path,q.query,""))
            if u in seen: continue
            seen.add(u)
            try:
                rawdata=read_public(u,5_000_000); source=rawdata.decode("utf-8","replace")
                optimized=minify_css(source) if kind=="css" else minify_js(source)
                name=Path(q.path).name or f"asset-{len(assets)}.{kind}"
                assets.append({"url":u,"type":kind,"name":name,"content":optimized,
                               "before":len(rawdata),"after":len(optimized.encode())})
            except Exception as exc:
                assets.append({"url":u,"type":kind,"error":type(exc).__name__})

    # Many small/static sites use inline CSS and JavaScript instead of same-origin
    # .css/.js files. Include those real page assets in the bundle as well.
    inline_css_index = 0
    for match in re.finditer(r"<style\\b[^>]*>([\\s\\S]*?)</style\\s*>", html, re.IGNORECASE):
        source = match.group(1)
        if source.strip():
            optimized = minify_css(source)
            assets.append({"url":url,"type":"css","name":f"inline-{inline_css_index}.css",
                           "content":optimized,"before":len(source.encode()),
                           "after":len(optimized.encode()),"source_kind":"inline"})
            inline_css_index += 1

    inline_js_index = 0
    for match in re.finditer(r"<script\\b([^>]*)>([\\s\\S]*?)</script\\s*>", html, re.IGNORECASE):
        attrs, source = match.group(1), match.group(2)
        if re.search(r"\\bsrc\\s*=", attrs, re.IGNORECASE) or not source.strip():
            continue
        type_match = re.search(r"""\\btype\\s*=\\s*["']?([^\\s"' >]+)""", attrs, re.IGNORECASE)
        script_type = type_match.group(1).lower() if type_match else "text/javascript"
        if script_type not in ("text/javascript", "application/javascript", "module"):
            continue
        optimized = minify_js(source)
        assets.append({"url":url,"type":"js","name":f"inline-{inline_js_index}.js",
                       "content":optimized,"before":len(source.encode()),
                       "after":len(optimized.encode()),"source_kind":"inline"})
        inline_js_index += 1

    schema={"@context":"https://schema.org","@type":"WebSite",
            "url":p.canonical or url,"name":p.title or p.meta.get("og:site_name") or (base.hostname or "")}
    desc=p.meta.get("description") or p.meta.get("og:description")
    if desc: schema["description"]=desc
    out=Path(output_path); out.parent.mkdir(parents=True,exist_ok=True)
    manifest=[]
    with zipfile.ZipFile(out,"w",zipfile.ZIP_DEFLATED) as z:
        z.writestr("audit/report.json",json.dumps(report,indent=2))
        z.writestr("schema/website.jsonld",json.dumps(schema,indent=2))
        for i,a in enumerate(assets):
            manifest.append({k:v for k,v in a.items() if k!="content"})
            if "content" in a: z.writestr(f"optimized/{a['type']}/{i}-{a['name']}",a["content"])
        z.writestr("audit/assets-manifest.json",json.dumps(manifest,indent=2))
        z.writestr("README.txt","Optimized copies and JSON-LD candidate only. Not deployed to the live website. Integrate in staging and test before production.")
    return {"zip_path":str(out),"assets_found":len(assets),"assets_optimized":sum("content" in a for a in assets),"bytes":out.stat().st_size}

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

def _supabase_rpc(base, key, name, payload=None):
    import urllib.request
    data = json.dumps(payload or {}).encode("utf-8")
    req = urllib.request.Request(
        base + "/rest/v1/rpc/" + name,
        data=data,
        headers={"apikey": key, "Authorization": "Bearer " + key,
                 "Content-Type": "application/json", "Prefer": "return=representation"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=25) as response:
        raw = response.read(2_000_000)
    return json.loads(raw.decode("utf-8")) if raw else None


def execute_fulfillment_queue():
    """Atomically lease only PAID client_orders; deliver and record against the same row."""
    base = os.getenv("SUPABASE_URL", "").rstrip("/")
    key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "")
    if not base or not key:
        raise RuntimeError("Supabase worker credentials missing")
    results = []
    with tempfile.TemporaryDirectory(prefix="ummehiba-delivery-") as work:
        # Bound each run; the database RPC uses SKIP LOCKED and a lease to prevent
        # concurrent scheduled workers from claiming the same order.
        for _ in range(5):
            claimed = _supabase_rpc(base, key, "claim_next_client_order")
            if not claimed:
                break
            order = claimed[0] if isinstance(claimed, list) else claimed
            if not isinstance(order, dict) or not order.get("id"):
                raise RuntimeError("Queue claim returned an invalid order")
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
                # Failed work remains paid but is returned to RETRY by a guarded RPC.
                try:
                    _supabase_rpc(base, key, "release_client_order_for_retry", {
                        "p_id": order["id"], "p_error_code": type(exc).__name__,
                    })
                except Exception:
                    # If Supabase is unavailable, the lease expires and can be reclaimed.
                    pass
                results.append({"id": order["id"], "status": "FAILED_RETRY",
                                "error": type(exc).__name__})
    return results
