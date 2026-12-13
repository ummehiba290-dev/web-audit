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
    mid=make_msgid(domain="ummehiba.com")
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

def execute_fulfillment_queue():
    """Poll verified-paid orders; mark DELIVERED only after SMTP acceptance and Message-ID."""
    import urllib.parse, urllib.request
    base=os.getenv("SUPABASE_URL","").rstrip("/"); key=os.getenv("SUPABASE_SERVICE_ROLE_KEY","")
    if not base or not key: raise RuntimeError("Supabase worker credentials missing")
    headers={"apikey":key,"Authorization":"Bearer "+key,"Content-Type":"application/json","Prefer":"return=representation"}
    query=urllib.parse.urlencode({"status":"eq.DELIVERY_QUEUED","select":"id,target_url,client_email,package_code","limit":"5"})
    req=urllib.request.Request(base+"/rest/v1/crypto_orders?"+query,headers=headers)
    with urllib.request.urlopen(req,timeout=20) as r: orders=json.loads(r.read().decode())
    results=[]
    with tempfile.TemporaryDirectory(prefix="ummehiba-delivery-") as work:
        for order in orders:
            if not order.get("target_url") or not order.get("client_email"):
                results.append({"id":order["id"],"status":"SKIPPED_INCOMPLETE"}); continue
            try:
                result=deliver_order(order,work)
                patch=urllib.request.Request(base+"/rest/v1/crypto_orders?id=eq."+urllib.parse.quote(order["id"]),
                    data=json.dumps({"status":"DELIVERED","delivery_message_id":result["message_id"],
                                     "delivered_at":__import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat()}).encode(),
                    headers=headers,method="PATCH")
                with urllib.request.urlopen(patch,timeout=20) as r:
                    updated=json.loads(r.read().decode())
                if not updated or updated[0].get("status")!="DELIVERED" or updated[0].get("delivery_message_id")!=result["message_id"]:
                    raise RuntimeError("Database delivery confirmation was not returned")
                results.append({"id":order["id"],"status":"DELIVERED","message_id":result["message_id"]})
            except Exception as exc:
                results.append({"id":order["id"],"status":"FAILED_RETRY","error":type(exc).__name__})
    return results
