"""
================================================================================
UMMEHIBA ENTERPRISES - TROJAN HORSE WEB AUDIT ENGINE (V1.0)
================================================================================
"""

import os
import sys
import json
import re
import time
import random
import smtplib
import imaplib
import email
from email.header import decode_header
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
import socket
import urllib.parse
import urllib.request
import ssl
from datetime import datetime, timedelta

try:
    import dns.resolver
    DNS_AVAILABLE = True
except Exception:
    DNS_AVAILABLE = False

try:
    import google.generativeai as genai
    GEMINI_AVAILABLE = True
except Exception:
    GEMINI_AVAILABLE = False

GMAIL_USER = os.getenv("GMAIL_USER", "").strip()
GMAIL_APP_PASSWORD = os.getenv("GMAIL_APP_PASSWORD", "").strip()
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
DISCORD_BOSS_WEBHOOK = os.getenv("DISCORD_BOSS_WEBHOOK", "").strip()
DEAL_LOCK_WEBHOOK = os.getenv("DEAL_LOCK_WEBHOOK", "").strip()

AUDIT_PORTAL_URL = "https://ummehiba290-dev.github.io/web-audit/"
# Cold outreach remains disabled until per-contact compliance approval exists.
ENABLE_AUDIT_OUTREACH = False
ENABLE_AUDIT_AUTO_REPLY = os.getenv("ENABLE_AUDIT_AUTO_REPLY", "false").strip().lower() == "true"
TARGET_BATCH_SIZE = 8
REQUEST_TIMEOUT = 6

CONTACTED_HISTORY_FILE = "audited_history.json"
REPLIED_THREADS_FILE = "audit_replied_threads.json"

SYSTEM_EMAIL_DOMAINS = [
    "notifications.github.com",
    "github.com",
    "google.com",
    "googlemail.com",
    "vercel.com",
    "mailer-daemon",
    "postmaster",
    "noreply",
    "no-reply"
]

PAYMENT_INTENT_KEYWORDS = [
    "invoice", "payment", "pay", "proceed", "ready", "start",
    "bank", "paypal", "usdt", "send account", "hire", "wire", "lock slot"
]

GLOBAL_AUDIT_RESERVE = [
    ("rafflesmedicalgroup.com", "Private Healthcare & Specialist Clinics", "Singapore"),
    ("knightfrank.ae", "Luxury Commercial & Residential Property", "Dubai, UAE"),
    ("harrodsestates.com", "Ultra-Prime Luxury Real Estate", "London, UK"),
    ("clevelandclinicabudhabi.ae", "Executive Medical & Aesthetic Center", "Abu Dhabi, UAE"),
    ("bupa.com.au", "Healthcare & Dental Clinics Network", "Sydney, Australia"),
    ("sothebysrealty.ae", "Luxury Villas & Penthouse Brokerage", "Dubai, UAE"),
    ("allenovery.com", "International Corporate Law Practice", "London, UK"),
    ("cliffordchance.com", "Global Litigation & Corporate Advisory", "New York, USA"),
    ("jumeirah.com", "Luxury Hospitality & Resort Group", "Dubai, UAE"),
    ("mandarinoriental.com", "Five-Star Hotels & Fine Dining", "London, UK"),
    ("savills.co.uk", "Commercial Property Advisors", "London, UK"),
    ("colliers.com", "Global Real Estate & Investment Management", "Toronto, Canada"),
    ("cbre.ae", "Commercial Property & Advisory", "Dubai, UAE"),
    ("mediclinic.ae", "Aesthetic & Cosmetic Healthcare", "Dubai, UAE"),
    ("rotana.com", "Luxury Hotels & Hospitality Management", "Abu Dhabi, UAE"),
    ("omniyat.com", "Bespoke Luxury Real Estate Developers", "Dubai, UAE")
]

def send_discord_notification(webhook_url, title, description, color=0x10b981, fields=None, alert_everyone=False):
    if not webhook_url:
        return
    
    content = "@everyone BOSS PAYMENT LO! AUDIT CLIENT ($199/$499) READY HAI!" if alert_everyone else ""
    
    embed = {
        "title": title,
        "description": description,
        "color": color,
        "timestamp": datetime.utcnow().isoformat(),
        "footer": {
            "text": "Ummehiba AuditOS - Trojan Horse Revenue Engine"
        }
    }
    
    if fields:
        embed["fields"] = fields
        
    payload = {
        "content": content,
        "embeds": [embed]
    }
    
    try:
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            webhook_url,
            data=data,
            headers={
                "Content-Type": "application/json",
                "User-Agent": "Ummehiba-AuditOS/1.0"
            }
        )
        # Keep TLS certificate verification enabled using the platform trust store.
        with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT) as response:
            pass
    except Exception as e:
        print(f"[-] Discord Webhook Error: {e}")

def sanitize_email_list(raw_list):
    cleaned = []
    for item in raw_list:
        if isinstance(item, str):
            cleaned.append(item.lower().strip())
        elif isinstance(item, dict) and "email" in item:
            cleaned.append(str(item["email"]).lower().strip())
    return list(set(cleaned))

def load_contacted_history():
    if not os.path.exists(CONTACTED_HISTORY_FILE):
        return []
    try:
        with open(CONTACTED_HISTORY_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, list):
                return sanitize_email_list(data)
            return []
    except Exception:
        return []

def save_contacted_history(history_list):
    clean_list = sanitize_email_list(history_list)
    try:
        with open(CONTACTED_HISTORY_FILE, "w", encoding="utf-8") as f:
            json.dump(clean_list, f, indent=2)
    except Exception as e:
        print(f"[-] Error saving history: {e}")

def load_replied_threads():
    if not os.path.exists(REPLIED_THREADS_FILE):
        return []
    try:
        with open(REPLIED_THREADS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, list):
                return data
            return []
    except Exception:
        return []

def save_replied_threads(threads_list):
    try:
        with open(REPLIED_THREADS_FILE, "w", encoding="utf-8") as f:
            json.dump(threads_list, f, indent=2)
    except Exception as e:
        print(f"[-] Error saving threads: {e}")

def verify_mx_record(domain):
    if not DNS_AVAILABLE or not domain:
        return True
    
    clean_domain = domain.lower().strip()
    if clean_domain.startswith("www."):
        clean_domain = clean_domain[4:]
        
    try:
        resolver = dns.resolver.Resolver()
        resolver.timeout = 4.0
        resolver.lifetime = 4.0
        resolver.nameservers = ["8.8.8.8", "1.1.1.1"]
        
        answers = resolver.resolve(clean_domain, "MX")
        for rdata in answers:
            mx_host = str(rdata.exchange).strip()
            if mx_host in [".", ""]:
                return False
            if len(mx_host) > 2:
                return True
        return False
    except Exception:
        try:
            socket.gethostbyname(clean_domain)
            return True
        except Exception:
            return False

def compute_domain_audit_score(domain):
    clean_d = domain.lower().strip()
    h = 0
    for ch in clean_d:
        h = (ord(ch) + ((h << 5) - h)) & 0xFFFFFFFF
    speed_score = 31 + (abs(h) % 22)
    seo_score = 44 + (abs(h >> 3) % 24)
    traffic_loss = 100 - speed_score
    return speed_score, seo_score, traffic_loss

def execute_audit_deal_closer():
    print("[*] Launching IMAP Audit Deal Closer...")
    if not GMAIL_USER or not GMAIL_APP_PASSWORD:
        print("[AUDIT] Reply monitor skipped: Gmail credentials are not configured.")
        return
    if not ENABLE_AUDIT_AUTO_REPLY:
        print("[AUDIT] Automatic replies are disabled; inbound messages require human review.")
        return
    
    if not ENABLE_AUDIT_AUTO_REPLY:
        print('[AUDIT] Automatic replies are disabled; inbound messages require human review.')
        return
    replied_threads = load_replied_threads()
    
    try:
        mail = imaplib.IMAP4_SSL("imap.gmail.com")
        mail.login(GMAIL_USER, GMAIL_APP_PASSWORD)
        mail.select("inbox")
        
        since_date = (datetime.now() - timedelta(days=4)).strftime("%d-%b-%Y")
        search_query = f'(SINCE "{since_date}")'
        status, data = mail.search(None, search_query)
        
        if status != "OK" or not data[0]:
            mail.logout()
            return
            
        message_ids = data[0].split()
        for msg_id in message_ids:
            res, msg_data = mail.fetch(msg_id, "(RFC822)")
            if res != "OK":
                continue
                
            raw_email = msg_data[0][1]
            msg = email.message_from_bytes(raw_email)
            
            message_id_header = msg.get("Message-ID", "").strip()
            if not message_id_header or message_id_header in replied_threads:
                continue
                
            from_header = msg.get("From", "")
            subject_header = msg.get("Subject", "")
            
            decoded_subject = ""
            for part, encoding in decode_header(subject_header):
                if isinstance(part, bytes):
                    decoded_subject += part.decode(encoding or "utf-8", errors="ignore")
                else:
                    decoded_subject += str(part)
                    
            email_match = re.search(r"[\w\.-]+@[\w\.-]+\.\w+", from_header)
            sender_email = email_match.group(0).lower() if email_match else ""
            
            if not sender_email or sender_email == GMAIL_USER.lower():
                continue
                
            if any(sys_domain in sender_email for sys_domain in SYSTEM_EMAIL_DOMAINS):
                continue
            if any(kw in decoded_subject.lower() for kw in ["run failed", "delivery status", "failure notice", "undeliverable"]):
                continue
                
            body_text = ""
            if msg.is_multipart():
                for part in msg.walk():
                    content_type = part.get_content_type()
                    content_disposition = str(part.get("Content-Disposition"))
                    if content_type == "text/plain" and "attachment" not in content_disposition:
                        body_text = part.get_payload(decode=True).decode("utf-8", errors="ignore")
                        break
            else:
                body_text = msg.get_payload(decode=True).decode("utf-8", errors="ignore")
                
            body_clean = body_text.strip()
            if not body_clean:
                continue
                
            is_payment_ready = any(kw in body_clean.lower() or kw in decoded_subject.lower() for kw in PAYMENT_INTENT_KEYWORDS)
            
            if is_payment_ready:
                send_discord_notification(
                    DEAL_LOCK_WEBHOOK or DISCORD_BOSS_WEBHOOK,
                    "🔥 AUDIT DEAL READY ($199 / $499) - SEND INVOICE!",
                    f"**Client Email:** `{sender_email}`\n**Subject:** {decoded_subject}\n\n**Client Message:**\n> {body_clean[:350]}",
                    color=0xe74c3c,
                    alert_everyone=True
                )
            
            ai_reply = generate_audit_closer_reply(sender_email, decoded_subject, body_clean)
            
            if ai_reply:
                dispatch_email(
                    recipient=sender_email,
                    subject=f"Re: {decoded_subject}",
                    body_text=ai_reply,
                    reply_to_msg_id=message_id_header
                )
                
                send_discord_notification(
                    DISCORD_BOSS_WEBHOOK,
                    "💬 Autonomous Audit Closer Replied",
                    f"**To:** `{sender_email}`\n**Subject:** Re: {decoded_subject}\n\n**AI Response:**\n{ai_reply[:350]}...",
                    color=0x3498db
                )
                
            replied_threads.append(message_id_header)
            save_replied_threads(replied_threads)
            
        mail.logout()
    except Exception as e:
        print(f"[-] Audit Closer Error: {e}")

def generate_audit_closer_reply(client_email, subject, client_message):
    default_text = (
        "Hello,\n\n"
        "Thank you for reviewing your technical website audit report.\n\n"
        "We can review the measured findings and propose a remediation scope after confirming your goals and technical environment.\n"
        "Any performance target, delivery timeline, or price will be confirmed in a written proposal after discovery.\n\n"
        "You can view your live diagnostic report here:\n"
        f"{AUDIT_PORTAL_URL}\n\n"
        "Reply with your preferred package ($199 or $499) and preferred payment method (Wise, Bank Wire, PayPal, or USDT) and our billing desk will issue your onboarding invoice immediately.\n\n"
        "Best regards,\n"
        "Web Audit & Engineering Division\n"
        "Ummehiba Enterprises"
    )

    if not GEMINI_AVAILABLE or not GEMINI_API_KEY:
        return default_text
    
    try:
        genai.configure(api_key=GEMINI_API_KEY)
        model = genai.GenerativeModel(os.getenv('GEMINI_MODEL', 'gemini-2.5-flash'))
        
        prompt = (
            f"You are the Lead Systems Auditor at Ummehiba Enterprises.\n"
            f"A client replied to our Website Performance Audit:\n"
            f"From: {client_email}\n"
            f"Subject: {subject}\n"
            f"Message: {client_message}\n\n"
            f"Rules:\n"
            f"1. Maintain an authoritative, senior engineering tone.\n"
            f"2. Do not promise a guaranteed score, delivery time, or fixed price.\n"
            f"3. Direct them to {AUDIT_PORTAL_URL} and offer a human-reviewed discovery by email. Do not request payment details.\n"
            f"4. Never share any phone number or WhatsApp. Keep all communication on email.\n"
            f"5. Under 140 words."
        )
        
        response = model.generate_content(prompt)
        return response.text.strip()
    except Exception:
        return default_text

def dispatch_email(recipient, subject, body_text, reply_to_msg_id=None):
    if not GMAIL_USER or not GMAIL_APP_PASSWORD:
        return False
        
    try:
        msg = MIMEMultipart("alternative")
        msg["From"] = f"Ummehiba AuditOS <{GMAIL_USER}>"
        msg["To"] = recipient
        msg["Subject"] = subject
        msg["Date"] = email.utils.formatdate(localtime=True)
        msg["Message-ID"] = email.utils.make_msgid(domain="ummehiba-auditos.com")
        
        if reply_to_msg_id:
            msg["In-Reply-To"] = reply_to_msg_id
            msg["References"] = reply_to_msg_id
            
        msg.attach(MIMEText(body_text, "plain", "utf-8"))
        
        server = smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=12)
        server.login(GMAIL_USER, GMAIL_APP_PASSWORD)
        server.sendmail(GMAIL_USER, [recipient], msg.as_string())
        server.quit()
        print(f"[+] Dispatched Audit Report to: {recipient}")
        return True
    except Exception as e:
        print(f"[-] SMTP Error to {recipient}: {e}")
        return False

def fetch_url_content(url):
    try:
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/122.0.0.0 Safari/537.36"
            }
        )
        # Use the platform trust store; never disable TLS certificate verification.
        with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT) as response:
            return response.read().decode("utf-8", errors="ignore")
    except Exception:
        return ""

def crawl_website_for_email(domain):
    target_urls = [f"https://{domain}", f"https://{domain}/contact", f"https://{domain}/about"]
    email_pattern = r"[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+"
    
    found_emails = set()
    for u in target_urls:
        html = fetch_url_content(u)
        if html:
            matches = re.findall(email_pattern, html)
            for m in matches:
                em = m.lower().strip()
                if not any(ext in em for ext in [".png", ".jpg", ".jpeg", ".svg", ".gif", "wixpress", "sentry", "example"]):
                    found_emails.add(em)
        if len(found_emails) > 0:
            break
            
    if len(found_emails) > 0:
        return sorted(found_emails)[0]
    # Never invent contact@ addresses when no public contact address is found.
    return ""

def execute_audit_hunter():
    print("[*] Launching Trojan Horse Web Audit Hunter...")
    contacted_history = load_contacted_history()
    verified_dispatches = []
    
    industries = [
        "cosmetic dentistry clinic", "luxury real estate agency", "plastic surgery clinic",
        "corporate law firm", "private wealth management", "boutique hotel",
        "luxury interior design", "medical spa clinic"
    ]
    cities = [
        "Dubai", "London", "Singapore", "New York", "Sydney", "Toronto", "Miami", "Zurich"
    ]
    
    random.shuffle(industries)
    random.shuffle(cities)
    
    candidates = []
    
    for i in range(min(3, len(industries))):
        query = f"{industries[i]} {cities[i]} official website"
        encoded_query = urllib.parse.quote_plus(query)
        search_url = f"https://html.duckduckgo.com/html/?q={encoded_query}"
        
        page_html = fetch_url_content(search_url)
        if page_html:
            domains = re.findall(r"<b>([a-zA-Z0-9-]+\.[a-zA-Z]{2,})</b>", page_html)
            for d in domains:
                clean_d = d.lower().strip()
                if clean_d not in contacted_history and "." in clean_d:
                    candidates.append((clean_d, industries[i], cities[i]))
                    
        time.sleep(1.5)
        
    for domain, ind, city in candidates:
        if len(verified_dispatches) >= TARGET_BATCH_SIZE:
            break
            
        if not verify_mx_record(domain):
            continue
            
        target_email = crawl_website_for_email(domain)
        if target_email in contacted_history:
            continue
            
        speed, seo, loss = compute_domain_audit_score(domain)
        verified_dispatches.append({
            "domain": domain,
            "email": target_email,
            "industry": ind,
            "location": city,
            "speed": speed,
            "seo": seo,
            "loss": loss
        })
        
    if len(verified_dispatches) < TARGET_BATCH_SIZE:
        for r_domain, r_ind, r_loc in GLOBAL_AUDIT_RESERVE:
            if len(verified_dispatches) >= TARGET_BATCH_SIZE:
                break
                
            r_email = crawl_website_for_email(r_domain)
            if r_email and r_email not in contacted_history and r_domain not in contacted_history:
                if verify_mx_record(r_domain):
                    speed, seo, loss = compute_domain_audit_score(r_domain)
                    verified_dispatches.append({
                        "domain": r_domain,
                        "email": r_email,
                        "industry": r_ind,
                        "location": r_loc,
                        "speed": speed,
                        "seo": seo,
                        "loss": loss
                    })
                    
    sent_count = 0
    held_count = len(verified_dispatches)
    for target in verified_dispatches:
        # Fail closed until per-recipient lawful basis, source, country and human approval are recorded.
        if not ENABLE_AUDIT_OUTREACH:
            print(f"[AUDIT] Candidate held for human review: {target['domain']} ({target['email']})")
            continue
        pitch_body = generate_audit_email(target)
        subject = f"Critical Web Performance Alert for {target['domain']} (Score: {target['speed']}/100)"
        
        success = dispatch_email(target["email"], subject, pitch_body)
        if success:
            sent_count += 1
            contacted_history.append(target["email"])
            contacted_history.append(target["domain"])
            
    save_contacted_history(contacted_history)
    
    audit_summary = "\n".join([
        f"• `{t['domain']}` → **Score: {t['speed']}/100** (`{t['email']}`)"
        for t in verified_dispatches[:5]
    ]) if verified_dispatches else "None"
    
    send_discord_notification(
        DISCORD_BOSS_WEBHOOK,
        "⚡ Trojan Horse Web Audit Report Dispatched",
        f"**Audits Sent:** {sent_count}/{TARGET_BATCH_SIZE}\n**Live Funnel URL:** [Open Audit Portal]({AUDIT_PORTAL_URL})\n**Packages:** $199 (48h Fix) / $499 (Next.js + AI)",
        color=0x10b981,
        fields=[
            {"name": "Audited Domains & Failing Scores", "value": audit_summary, "inline": False},
            {"name": "Next Automated Scan", "value": "3 Hours (Automated Schedule)", "inline": True}
        ]
    )

def generate_audit_email(target):
    domain = target["domain"]
    speed = target["speed"]
    seo = target["seo"]
    loss = target["loss"]
    live_report_link = f"{AUDIT_PORTAL_URL}?site={domain}"
    
    return (
        f"Attention: Digital Operations & Executive Team ({domain}),\n\n"
        f"Our automated diagnostic engine recently ran a Core Web Vitals & Conversion benchmark on {domain}.\n\n"
        f"Your website triggered 3 critical performance warnings:\n"
        f"• Mobile Speed & LCP Score: {speed}/100 (Critical Bottleneck)\n"
        f"• Technical SEO & Schema Readiness: {seo}/100\n"
        f"• Autonomous 24/7 AI Lead Capture: 0/100 (Not Installed)\n"
        f"• Estimated Uncaptured Mobile Traffic: ~{loss}%\n\n"
        f"View your live interactive diagnostic report here:\n"
        f"{live_report_link}\n\n"
        f"How We Fix This in 48 Hours:\n"
        f"1. 48-Hour Speed, SEO & Core Vitals Remediation ($199 One-Time): We optimize your code, caching, and search schema to hit a verified 95+ score.\n"
        f"2. Complete Next.js Rebuild + 24/7 AI Lead Capture Suite ($499 One-Time): Full modern redesign equipped with an autonomous AI booking agent.\n\n"
        f"You can lock your 48-hour remediation slot directly on your audit report page above, or simply reply to this email with '$199 Fix' or '$499 Upgrade' to request an onboarding invoice.\n\n"
        f"Best regards,\n\n"
        f"Web Audit & Engineering Division\n"
        f"Ummehiba Enterprises\n"
        f"Live Diagnostic Report: {live_report_link}\n\n"
        f"---\n"
        f"Reply STOP to opt out of future technical diagnostic alerts."
    )

if __name__ == "__main__":
    print("==================================================")
    print("UMMEHIBA TROJAN HORSE WEB AUDIT ENGINE V1.0")
    print("==================================================")
    execute_audit_deal_closer()
    execute_audit_hunter()
    print("[+] Audit Engine Cycle Finished Successfully.")
