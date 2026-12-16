import html
import os
import re
import time
import urllib.parse
import urllib.request
import json
from typing import List, Dict, Any

from safe_http import safe_urlopen
from country_verification import country_hint_from_domain, public_postal_address_from_jsonld, verify_business_country, verify_us_secondary_evidence
from discovery_fallback import duckduckgo_search_payload

FREE_EMAIL_DOMAINS = {
    "gmail.com", "googlemail.com", "yahoo.com", "yahoo.co.uk", "outlook.com",
    "hotmail.com", "live.com", "icloud.com", "me.com", "aol.com", "proton.me",
    "protonmail.com", "gmx.com", "mail.com", "yandex.com", "zoho.com",
}
FIREWALLED_DOMAINS = {
    "dentons.com", "whitecase.com", "cliffordchance.com", "freshfields.com",
    "linklaters.com", "allenandover.com", "lw.com", "skadden.com", "bakerbotts.com"
}
EMAIL_RE = re.compile(r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}", re.I)
MAX_SEARCH_QUERIES = 3
MAX_DOMAIN_CANDIDATES = 12
LAST_DISCOVERY_HOLD_REASONS = {}
LAST_CANDIDATE_FUNNEL = {}

# Permanently exclude directory/review aggregators from lead qualification.
EXCLUDED_DIRECTORY_DOMAINS = {
    "yelp.com", "yelp.ca", "yelp.co.uk", "yelp.com.au",
    "facebook.com", "fb.com", "instagram.com", "linkedin.com", "mapquest.com",
    "yellowpages.com", "yellowpages.ca", "yellowpages.co.uk", "yellowpages.com.au",
    "wikipedia.org", "apple.com", "maps.apple.com", "google.com", "bing.com",
    "clutch.co", "clutch.io", "clearlyrated.com",
    "yellowpages.com", "yellowpages.ca", "yellowpages.co.uk", "yellowpages.com.au",
    "tradeindia.com", "f6s.com", "educba.com", "technologyadvice.com", "123dentist.com",
    "businessinsider.com", "entrepreneur.com", "forbes.com", "fortune.com",
    "bloomberg.com", "reuters.com", "cnbc.com", "bbc.com", "cnn.com",
    "nytimes.com", "theguardian.com", "wsj.com", "usatoday.com",
    "inc.com", "fastcompany.com", "wired.com", "techcrunch.com",
    "mashable.com", "medium.com", "substack.com", "newsweek.com",
    "theverge.com", "huffpost.com", "business.com",
    "merriam-webster.com", "britannica.com", "independent.co.uk", "the-independent.com",
    "usbank.com", "webmd.com", "healthline.com", "mayoclinic.org", "clevelandclinic.org",
    "zocdoc.com", "healthgrades.com", "vitals.com", "npidb.org",
}
EXCLUDED_NONCOMMERCIAL_TLDS = {"org", "gov", "edu", "mil"}
EXCLUDED_NON_US_TLDS = {"uk", "ca", "au", "nz", "de", "fr", "in", "pk", "eu", "cn", "ru"}
_CYCLE_CRAWLED_DOMAINS = set()
EXCLUDED_TRADE_DOMAIN_TOKENS = ("association", "federation", "institute", "council", "alliance", "tradegroup", "trade-association", "contractors.org")
BLOCKED_ROLE_PREFIXES = ("press", "media", "pr", "news", "noreply", "no-reply", "donotreply", "abuse", "postmaster", "webmaster", "privacy", "legal", "dmca", "jobs", "careers", "hr", "billing")

EXCLUDED_RESULT_TERMS = (
    "directory", "directories", "marketplace", "listing", "listings",
    "business portal", "company database", "job board", "jobs portal",
    "review site", "yellow pages", "clutch.co", "clearlyrated", "yelp",
    "news", "magazine", "press release", "editorial", "journalism",
    "media company", "publisher", "newsroom", "breaking news",
)

LOCAL_SMB_TERMS = (
    "dentist", "dental", "orthodont", "medical clinic", "clinic", "doctor",
    "physiotherapy", "accountant", "accounting", "bookkeeping", "tax adviser",
    "contractor", "roofing", "roofer", "plumber", "electrician", "hvac",
    "landscap", "construction", "logistics", "freight", "courier",
    "local agency", "digital agency", "marketing agency", "web agency",
    "it services", "managed services", "consultancy", "small business",
)
NON_SMB_TERMS = (
    "news", "magazine", "newspaper", "media group", "publisher", "broadcast",
    "press", "editorial", "journal", "aggregator", "directory", "marketplace",
    "review platform", "listing platform",
)


def is_local_smb_result(domain: str, title: str = "", snippet: str = "") -> bool:
    """Allow only local service SMB intent; block publishers and aggregators."""
    host = str(domain or "").lower().removeprefix("www.").rstrip(".")
    if not host or _is_excluded_directory_result(host, title, snippet):
        return False
    suffix = host.rsplit(".", 1)[-1]
    if suffix in EXCLUDED_NONCOMMERCIAL_TLDS or suffix in EXCLUDED_NON_US_TLDS:
        return False
    if any(token in host for token in EXCLUDED_TRADE_DOMAIN_TOKENS):
        return False
    combined = f"{host} {title} {snippet}".casefold()
    if any(term in combined for term in NON_SMB_TERMS):
        return False
    return any(term in combined for term in LOCAL_SMB_TERMS)



def _is_excluded_directory_result(domain: str, title: str = "", snippet: str = "") -> bool:
    host = str(domain or "").lower().removeprefix("www.").rstrip(".")
    if any(host == item or host.endswith("." + item) for item in EXCLUDED_DIRECTORY_DOMAINS):
        return True
    if any(token in host for token in ("directory", "directories", "marketplace", "listing", "jobboard")):
        return True
    combined = f"{title} {snippet}".casefold()
    return any(term in combined for term in EXCLUDED_RESULT_TERMS)


def _registrable_domain(host: str) -> str:
    host = str(host or "").strip().lower().removeprefix("www.").rstrip(".")
    parts = host.split(".")
    if len(parts) < 2:
        return host
    multi_part_suffixes = {"co.uk", "org.uk", "ac.uk", "com.au", "net.au", "org.au", "co.nz", "com.br", "co.jp"}
    suffix = ".".join(parts[-2:])
    return ".".join(parts[-3:]) if suffix in multi_part_suffixes and len(parts) >= 3 else suffix


def is_business_email_for_domain(email: str, website_domain: str) -> bool:
    """Accept same-registrable-domain business mailboxes; reject free webmail."""
    if not email or "@" not in email or not website_domain:
        return False
    mailbox_domain = email.rsplit("@", 1)[1].strip().lower().rstrip(".")
    website_domain = website_domain.strip().lower().removeprefix("www.").rstrip(".")
    if mailbox_domain in FREE_EMAIL_DOMAINS:
        return False
    return _registrable_domain(mailbox_domain) == _registrable_domain(website_domain)


SEARCH_ENDPOINT = "https://serpapi.com/search.json"


def unwrap_search_result_url(url_or_redirect: str, _depth: int = 0) -> str:
    """Resolve Bing/DDG/Google tracking links and relative result hrefs safely."""
    if not isinstance(url_or_redirect, str) or not url_or_redirect.strip() or _depth > 5:
        return ""
    raw = html.unescape(url_or_redirect.strip()).replace("\\/", "/")
    try:
        parsed = urllib.parse.urlparse(raw)
        if not parsed.scheme and not parsed.netloc:
            # Search parsers sometimes return protocol-relative or engine-relative hrefs.
            if raw.startswith("//"):
                raw = "https:" + raw
            elif raw.startswith("/l/"):
                raw = "https://duckduckgo.com" + raw
            elif raw.startswith(("/ck/a", "/aclick")):
                raw = "https://www.bing.com" + raw
            elif raw.startswith("/url"):
                raw = "https://www.google.com" + raw
            elif raw.startswith("/"):
                return ""
            else:
                raw = "https://" + raw
            parsed = urllib.parse.urlparse(raw)
        host = (parsed.hostname or "").lower().rstrip(".")
        params = urllib.parse.parse_qs(parsed.query)
        target = ""
        if (not host and parsed.path.startswith("/l/")) or (host.endswith("duckduckgo.com") and parsed.path.startswith("/l/")):
            target = next(iter(params.get("uddg", [])), "")
        elif (not host and (parsed.path.startswith("/ck/a") or parsed.path.startswith("/aclick"))) or (host.endswith("bing.com") and (parsed.path.startswith("/ck/a") or parsed.path.startswith("/aclick"))):
            target = next(iter(params.get("u", []) or params.get("url", [])), "")
            if target.startswith("a1"):
                import base64
                encoded = target[2:]
                encoded += "=" * (-len(encoded) % 4)
                try:
                    target = base64.urlsafe_b64decode(encoded.encode("ascii")).decode("utf-8")
                except Exception:
                    target = ""
        elif host.endswith(("google.com", "google.co.uk")) and parsed.path.startswith("/url"):
            target = next(iter(params.get("q", []) or params.get("url", [])), "")
        elif host.endswith(("duckduckgo.com", "bing.com")):
            target = next(iter(params.get("uddg", []) or params.get("url", []) or params.get("q", [])), "")
        if target:
            return unwrap_search_result_url(urllib.parse.unquote(target), _depth + 1)
        if parsed.scheme.lower() not in {"http", "https"} or not host:
            return ""
        return urllib.parse.urlunparse((parsed.scheme.lower(), parsed.netloc, parsed.path or "/", "", "", ""))
    except (ValueError, TypeError, UnicodeError):
        return ""


def extract_actual_domain(url_or_redirect: str) -> str:
    """Return the canonical host from a direct or search-engine-wrapped URL."""
    unwrapped = unwrap_search_result_url(url_or_redirect)
    if not unwrapped:
        return ""
    try:
        host = (urllib.parse.urlsplit(unwrapped).hostname or "").lower().rstrip(".")
        return host[4:] if host.startswith("www.") else host
    except ValueError:
        return ""


def is_valid_email_and_mx(email: str, check_dns: bool = True) -> bool:
    if not email or not isinstance(email, str):
        return False
    address = email.strip().lower()
    if not EMAIL_RE.fullmatch(address) or ".." in address:
        return False
    domain = address.rsplit("@", 1)[1]
    if domain in FIREWALLED_DOMAINS or domain.startswith("example.") or domain.endswith(".invalid"):
        return False
    if domain.rsplit(".", 1)[-1] in EXCLUDED_NONCOMMERCIAL_TLDS:
        return False
    if not check_dns:
        return True
    try:
        import dns.resolver
        answers = dns.resolver.resolve(domain, "MX", lifetime=4)
        return len(answers) > 0
    except Exception:
        return False


def verify_lead_email(email: str, check_mx: bool = True) -> bool:
    return is_valid_email_and_mx(email, check_dns=check_mx)


def _fetch_text(url: str, timeout: int = 5) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": "UmmehibaLeadResearch/1.0 (+https://ummehiba290-dev.github.io/portfolio/)"})
    with safe_urlopen(request, timeout=timeout) as response:
        if response.status >= 400:
            return ""
        return response.read(500000).decode("utf-8", errors="ignore")


def crawl_domain_contacts(base_url: str) -> list:
    """Crawl a business website and its public contact pages for published email addresses."""
    return _email_sources_from_site(base_url)




def _first_party_us_postal_fields(page: str) -> dict:
    """Extract complete US postal fields from first-party JSON-LD or visible address text."""
    scripts = re.findall(r"<script\b[^>]*type=[\"']application/ld\+json[\"'][^>]*>(.*?)</script\s*>", str(page or ""), flags=re.I | re.S)
    def walk(value):
        if isinstance(value, dict):
            address = value.get("address")
            if isinstance(address, dict):
                country = address.get("addressCountry", "")
                if isinstance(country, dict): country = country.get("name") or country.get("@id") or ""
                state = str(address.get("addressRegion") or "").strip()
                city = str(address.get("addressLocality") or "").strip()
                street = str(address.get("streetAddress") or "").strip()
                postcode = str(address.get("postalCode") or "").strip()
                if str(country).casefold() in {"us", "usa", "united states", "united states of america"} and street and city and state and re.fullmatch(r"\d{5}(?:-\d{4})?", postcode):
                    return {"address": street, "city": city, "state": state, "postcode": postcode, "country_code": "us"}
            for child in value.values():
                found = walk(child)
                if found: return found
        elif isinstance(value, list):
            for child in value:
                found = walk(child)
                if found: return found
        return None
    for script in scripts:
        try:
            found = walk(json.loads(script))
            if found: return found
        except (ValueError, TypeError):
            continue
    # Visible first-party address: street, city, state code/name and ZIP.
    text = re.sub(r"<[^>]+>", " ", str(page or ""))
    state_names = "Alabama|Alaska|Arizona|Arkansas|California|Colorado|Connecticut|Delaware|Florida|Georgia|Hawaii|Idaho|Illinois|Indiana|Iowa|Kansas|Kentucky|Louisiana|Maine|Maryland|Massachusetts|Michigan|Minnesota|Mississippi|Missouri|Montana|Nebraska|Nevada|New Hampshire|New Jersey|New Mexico|New York|North Carolina|North Dakota|Ohio|Oklahoma|Oregon|Pennsylvania|Rhode Island|South Carolina|South Dakota|Tennessee|Texas|Utah|Vermont|Virginia|Washington|West Virginia|Wisconsin|Wyoming"
    state_pattern = r"(?:[A-Z]{2}|" + state_names + r")"
    match = re.search(r"(?P<street>\d{1,6}\s+[A-Za-z0-9.'# -]{2,80}),\s*(?P<city>[A-Za-z .'-]{2,48}),\s*(?P<state>" + state_pattern + r")\s+(?P<zip>\d{5}(?:-\d{4})?)\b", text, re.I)
    if match:
        return {"address": match.group("street"), "city": match.group("city"), "state": match.group("state"), "postcode": match.group("zip"), "country_code": "us"}
    return {}


def _email_sources_from_site(base_url: str) -> list:
    """Return public business emails with the exact page where each was published."""
    found = {}
    candidates = [
        base_url,
        urllib.parse.urljoin(base_url, "/contact"),
        urllib.parse.urljoin(base_url, "/contact-us"),
        urllib.parse.urljoin(base_url, "/about"),
        urllib.parse.urljoin(base_url, "/about-us"),
    ]
    postal_fields = None
    for url in candidates:
        try:
            body = html.unescape(_fetch_text(url, timeout=5))
            postal_fields = postal_fields or _first_party_us_postal_fields(body)
            for address in EMAIL_RE.findall(body):
                address = address.lower().strip(".,;:()[]{}<>")
                if not any(x in address for x in ("example.com", "yourdomain", "sentry", "wixpress", "wordpress")):
                    found.setdefault(address, url)
        except Exception:
            continue
    return [{"email": address, "source_url": url,
             "source_type": "public_contact_page" if "contact" in urllib.parse.urlparse(url).path.casefold() else "public_website",
             **(postal_fields or {})}
            for address, url in sorted(found.items())]


def _is_role_relevant_business_mailbox(address: str) -> bool:
    """Recognise public functional inboxes relevant to technical/business outreach."""
    if not isinstance(address, str) or "@" not in address:
        return False
    local = address.rsplit("@", 1)[0].split("+", 1)[0].casefold()
    compact = re.sub(r"[._-]+", "", local)
    blocked = any(
        compact == re.sub(r"[._-]+", "", prefix)
        or re.match(r"^" + re.escape(prefix) + r"[._-]", local)
        for prefix in BLOCKED_ROLE_PREFIXES if prefix != "pr"
    ) or local == "pr" or bool(re.match(r"^pr[._-]", local))
    if blocked:
        return False
    relevant_mailboxes = {
        "it", "technology", "tech", "digital", "web",
        "security", "cybersecurity", "infosec", "digitalteam", "operations", "business",
        "marketing", "ecommerce", "ecommerce",
    }
    return compact in relevant_mailboxes


def _emails_from_site(base_url: str) -> list:
    """Backward-compatible list of public email addresses."""
    return [item["email"] for item in _email_sources_from_site(base_url)]


def _public_postal_address_from_site(base_url: str) -> str:
    try:
        page = html.unescape(_fetch_text(base_url, timeout=5))
        return public_postal_address_from_jsonld(page)
    except Exception:
        return ""



def _country_and_subscriber_type_from_site(base_url: str) -> tuple[str, str]:
    """Read explicit organization country/type from public Schema.org JSON-LD only."""
    try:
        page = html.unescape(_fetch_text(base_url, timeout=5))
    except Exception:
        return "", ""
    scripts = re.findall(
        r"<script\b[^>]*type=[\"']application/ld\+json[\"'][^>]*>(.*?)</script\s*>",
        page,
        flags=re.I | re.S,
    )
    countries = []
    subscriber_type = ""

    def walk(value):
        nonlocal subscriber_type
        if isinstance(value, dict):
            type_value = value.get("@type", "")
            type_values = type_value if isinstance(type_value, list) else [type_value]
            if any(str(item).casefold() == "corporation" for item in type_values):
                subscriber_type = "corporate"
            for key, child in value.items():
                if key == "addressCountry":
                    if isinstance(child, dict):
                        child = child.get("name") or child.get("@id") or ""
                    if isinstance(child, str) and child.strip():
                        countries.append(child.strip())
                walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)

    for script in scripts:
        try:
            walk(json.loads(script))
        except (ValueError, TypeError):
            continue
    country = countries[0] if countries else ""
    return country, subscriber_type



US_COMMERCIAL_SCHEMA_TYPES = {
    "localbusiness", "dentist", "dentistoffice", "medicalbusiness", "medicalclinic",
    "physician", "physicianoffice", "roofingcontractor", "hvacbusiness",
    "plumber", "electrician", "legalservice", "accountingservice",
    "professionalservice", "automotivebusiness", "homeandconstructionbusiness",
}
US_COMMERCIAL_TERMS = (
    "dental clinic", "dentist", "orthodont", "medical clinic", "medical practice",
    "physician", "roofing contractor", "roofer", "hvac", "heating and cooling",
    "plumbing", "plumber", "electrician", "law firm", "attorney", "accountant",
    "accounting firm", "tax preparation", "local service business",
)


def refresh_us_prospect_evidence(lead: dict) -> dict:
    """Refresh first-party US, custom-domain MX, and commercial-site evidence for a queued lead."""
    if not isinstance(lead, dict):
        return {"country_verified": False, "mx_verified": False, "subscriber_verified": False}
    domain = extract_actual_domain(str(lead.get("domain") or lead.get("source_url") or ""))
    if not domain:
        return {"country_verified": False, "mx_verified": False, "subscriber_verified": False}
    blocked_domains = {"technologyadvice.com", "123dentist.com"}
    if any(domain == blocked or domain.endswith("." + blocked) for blocked in blocked_domains):
        lead.update({
            "country_verified": False, "country_code": "", "country": "",
            "country_source": "blocked_non_smb_or_non_us_domain_policy",
            "subscriber_type": "unknown", "mx_verified": False,
        })
        return {"country_verified": False, "mx_verified": False, "subscriber_verified": False,
                "country_source": "blocked_non_smb_or_non_us_domain_policy"}
    base_url = "https://" + domain
    try:
        page = html.unescape(_fetch_text(base_url, timeout=7))
    except Exception:
        page = ""
    public_address = str(lead.get("public_business_address") or "") or public_postal_address_from_jsonld(page)
    evidence = verify_business_country(domain, public_address) if public_address else {
        "country": "", "country_name": "", "country_verified": False,
        "country_source": "", "country_tld_hint": country_hint_from_domain(domain),
        "country_tld_hint_only": bool(country_hint_from_domain(domain)),
    }
    context = " ".join(str(lead.get(key) or "") for key in (
        "discovery_context", "source_title", "business_name", "city", "state",
        "source_snippet", "source_query",
    ))
    if not evidence.get("country_verified"):
        secondary = verify_us_secondary_evidence(domain, page, public_address, context)
        if secondary.get("country_verified"):
            evidence.update(secondary)
            evidence["country_code"] = "US"
            evidence["country_tld_hint_only"] = False
    us_postal_verified = bool(
        evidence.get("country_verified")
        and str(evidence.get("country", "")).upper() in {"US", "USA", "UNITED STATES"}
        and public_address
    )
    if us_postal_verified:
        lead.update({
            "country": "US", "country_code": "us", "country_name": "United States",
            "country_verified": True, "postal_verified": True,
            "country_source": evidence.get("country_source", ""),
            "country_evidence": {**(lead.get("country_evidence") if isinstance(lead.get("country_evidence"), dict) else {}), **evidence},
            "public_business_address": public_address,
        })
    else:
        lead.update({"country_code": "", "country_verified": False, "postal_verified": False})
    email_addr = str(lead.get("email") or "").strip().lower()
    email_domain = email_addr.rsplit("@", 1)[1] if "@" in email_addr else ""
    own_domain = bool(email_domain and is_business_email_for_domain(email_addr, domain))
    mx_verified = bool(own_domain and is_valid_email_and_mx(email_addr, check_dns=True))
    lead["mx_verified"] = mx_verified
    lead["email_mx_verified"] = mx_verified

    schema_types = set()
    scripts = re.findall(
        r"<script\b[^>]*type=\"application/ld\+json\"[^>]*>(.*?)</script\s*>",
        page, flags=re.I | re.S,
    )
    def walk(value):
        if isinstance(value, dict):
            raw = value.get("@type", [])
            raw = raw if isinstance(raw, list) else [raw]
            schema_types.update(re.sub(r"[^a-z]", "", str(x).split("/")[-1].split("#")[-1].casefold()) for x in raw)
            for child in value.values():
                walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)
    for script in scripts:
        try:
            walk(json.loads(script))
        except (ValueError, TypeError):
            continue
    business_text = " ".join((page, context, str(lead.get("business_name") or ""))).casefold()
    commercial_type = bool(schema_types.intersection(US_COMMERCIAL_SCHEMA_TYPES)) or any(term in business_text for term in US_COMMERCIAL_TERMS)
    source_url = str(lead.get("email_source_url") or lead.get("source_url") or "")
    source_domain = extract_actual_domain(source_url) if source_url else ""
    published_on_site = bool(source_domain and _registrable_domain(source_domain) == _registrable_domain(domain))
    commercial_verified = bool(
        lead.get("country_verified") is True and lead.get("postal_verified") is True
        and str(lead.get("country_code", "")).upper() == "US"
        and commercial_type and own_domain and mx_verified and published_on_site
    )
    if commercial_verified:
        lead["subscriber_type"] = "corporate"
        lead["commercial_subscriber_evidence"] = {
            "verified": True, "country": "US",
            "website_business_type_verified": True,
            "custom_registrable_domain_email": True,
            "dns_mx_verified": True,
            "public_first_party_contact_source": True,
        }
    return {
        "country_verified": lead.get("country_verified") is True,
        "mx_verified": mx_verified,
        "subscriber_verified": commercial_verified,
        "country_source": lead.get("country_source", ""),
    }


def get_serpapi_account_info() -> Dict[str, Any]:
    """Read plan and remaining-search metadata; this account endpoint uses no search credits."""
    api_key = os.getenv("SERPAPI_API_KEY", "").strip()
    if not api_key:
        return {}
    endpoint = "https://serpapi.com/account.json"
    params = urllib.parse.urlencode({"api_key": api_key})
    request = urllib.request.Request(
        f"{endpoint}?{params}",
        headers={"User-Agent": "UmmehibaLeadResearch/1.0"},
    )
    try:
        with safe_urlopen(request, timeout=10) as response:
            payload = json.loads(response.read().decode("utf-8"))
        if not isinstance(payload, dict) or not payload.get("plan_name"):
            print("[SERPAPI ACCOUNT] Account information unavailable; search discovery will pause safely.")
            return {}
        return {
            "plan_name": str(payload.get("plan_name", ""))[:80],
            "searches_per_month": max(0, int(payload.get("searches_per_month", 0) or 0)),
            "this_month_usage": max(0, int(payload.get("this_month_usage", 0) or 0)),
            "plan_searches_left": max(0, int(payload.get("plan_searches_left", 0) or 0)),
            "total_searches_left": max(0, int(payload.get("total_searches_left", 0) or 0)),
        }
    except Exception as exc:
        print(f"[SERPAPI ACCOUNT] Account check failed ({type(exc).__name__}); search discovery will pause safely.")
        return {}

def discover_verified_leads(query: str = "small businesses needing web development", limit: int = 10,
                            use_serpapi: bool | None = None,
                            known_emails: set | None = None,
                            known_domains: set | None = None) -> List[Dict[str, Any]]:
    """Discover real public businesses; rotate to keyless search when SerpApi is absent or unavailable."""
    api_key = os.getenv("SERPAPI_API_KEY", "").strip()
    use_paid_search = bool(api_key) and use_serpapi is not False
    if use_serpapi is True and not api_key:
        print("[LEAD DISCOVERY] Paid search requested but SERPAPI_API_KEY is missing; using keyless fallback.")
    if not use_paid_search:
        print("[LEAD DISCOVERY] Using keyless DDG/Bing provider rotation; normal evidence and compliance checks remain required.")
    try:
        limit = max(1, min(int(limit), 10))
    except (TypeError, ValueError):
        limit = 10
    queries = [q.strip() for q in (query or "").split("||") if q.strip()] or ["small businesses needing web development"]
    queries = queries[:MAX_SEARCH_QUERIES]
    results, seen_domains, seen_emails = [], set(), set()
    known_emails = {str(value).strip().lower() for value in (known_emails or set())}
    known_domains = {str(value).strip().lower() for value in (known_domains or set())}
    funnel = {
        "searched": 0, "domains_crawled": 0, "emails_found": 0,
        "mx_passed": 0, "country_verified": 0, "duplicates": 0,
        "verified_ready": 0,
        "outcomes": {key: 0 for key in (
            "NO_OFFICIAL_EMAIL", "MX_FAIL", "COUNTRY_HELD", "DUPLICATE", "VERIFIED_READY"
        )},
    }
    hold_reason_counts = {"no_official_email": 0, "mx_missing": 0, "country_unverified": 0}
    for search_query in queries:
        provider_name = "serpapi" if use_paid_search else "keyless"
        print(f"[SEARCH QUERY] provider={provider_name} | query={search_query}")
        if len(results) >= limit or len(seen_domains) >= MAX_DOMAIN_CANDIDATES:
            break
        payload = {}
        if use_paid_search:
            params = urllib.parse.urlencode({"engine": "google", "q": search_query, "api_key": api_key, "num": 20})
            request = urllib.request.Request(f"{SEARCH_ENDPOINT}?{params}", headers={"User-Agent": "UmmehibaLeadResearch/1.0"})
            try:
                with safe_urlopen(request, timeout=15) as response:
                    payload = json.loads(response.read().decode("utf-8"))
                if payload.get("error") or not payload.get("organic_results"):
                    print("[LEAD DISCOVERY] SerpApi returned no usable organic results; rotating to keyless providers.")
                    payload = duckduckgo_search_payload(search_query)
            except Exception as exc:
                print(f"[LEAD DISCOVERY ERROR] SerpApi request failed ({type(exc).__name__}); rotating to keyless providers.")
                payload = duckduckgo_search_payload(search_query)
        else:
            payload = duckduckgo_search_payload(search_query)
        for item in payload.get("organic_results", []):
            if len(results) >= limit or len(seen_domains) >= MAX_DOMAIN_CANDIDATES:
                break
            funnel["searched"] += 1
            link = str(item.get("link") or item.get("url") or item.get("redirect_link") or "")
            domain = extract_actual_domain(link)
            title = str(item.get("title", "") or item.get("name", "") or "")
            snippet = str(item.get("snippet", "") or item.get("description", "") or "")
            parsed_log_url = urllib.parse.urlsplit(html.unescape(link))
            safe_raw_link = urllib.parse.urlunsplit((parsed_log_url.scheme, parsed_log_url.netloc, parsed_log_url.path, "", ""))
            safe_raw_link = re.sub(r"(?i)(?:phone|mobile|tel|whatsapp)[^&]*", "[redacted]", safe_raw_link)
            is_smb = bool(domain and is_local_smb_result(domain, title, snippet))
            print(f"[SEARCH RAW] engine={payload.get('provider', 'serpapi' if use_paid_search else 'keyless')} | link={safe_raw_link} | extracted_domain={domain} | is_smb={is_smb}")
            if not domain:
                continue
            if domain in seen_domains or domain in known_domains or domain in _CYCLE_CRAWLED_DOMAINS:
                funnel["duplicates"] += 1
                funnel["outcomes"]["DUPLICATE"] += 1
                print(f"[HUNTER CANDIDATE] {domain} | DUPLICATE")
                continue
            if (not is_smb
                    or any(domain == x or domain.endswith("." + x) for x in
                           ("google.com", "bing.com", "facebook.com", "instagram.com", "linkedin.com", "wikipedia.org"))):
                continue
            seen_domains.add(domain)
            _CYCLE_CRAWLED_DOMAINS.add(domain)
            base_url = "https://" + domain
            public_address = _public_postal_address_from_site(base_url)
            country_evidence = verify_business_country(domain, public_address) if public_address else {
                "country": "", "country_name": "", "country_verified": False,
                "country_source": "", "country_tld_hint": country_hint_from_domain(domain),
                "country_tld_hint_only": bool(country_hint_from_domain(domain)),
            }
            country, subscriber_type = _country_and_subscriber_type_from_site(base_url)
            if not country_evidence.get("country_verified"):
                try:
                    official_page = html.unescape(_fetch_text(base_url, timeout=7))
                    secondary = verify_us_secondary_evidence(
                        domain, official_page, public_address,
                        " ".join((search_query, title, snippet)),
                    )
                    if secondary.get("country_verified"):
                        country_evidence.update(secondary)
                        country_evidence["country_code"] = "US"
                        country_evidence["country_tld_hint_only"] = False
                except Exception as exc:
                    print(f"[COUNTRY VERIFY] Official-site fallback unavailable ({type(exc).__name__}); country remains unverified.")
            if not country_evidence.get("country_verified"):
                hold_reason_counts["country_unverified"] += 1
            email_sources = crawl_domain_contacts(base_url)
            # Prefer first-party postal evidence extracted from any crawled page.
            postal_contact = next((source for source in email_sources if source.get("postcode") and source.get("state") and source.get("address")), None)
            if postal_contact and not country_evidence.get("country_verified"):
                postal_text = f"{postal_contact.get('address', '')}, {postal_contact.get('city', '')}, {postal_contact.get('state', '')} {postal_contact.get('postcode', '')}"
                postal_evidence = verify_us_secondary_evidence(domain, "", postal_text, " ".join((search_query, title, snippet)))
                if postal_evidence.get("country_verified"):
                    country_evidence.update(postal_evidence)
                    country_evidence.update({"country": "US", "country_code": "US", "country_name": "United States", "country_tld_hint_only": False})
                    public_address = postal_text
            funnel["domains_crawled"] += 1
            print(f"[HUNTER CANDIDATE] {domain} | CRAWLED")
            domain_sources = [
                source for source in email_sources
                if is_business_email_for_domain(source.get("email", ""), domain)
            ]
            funnel["emails_found"] += len(domain_sources)
            if not domain_sources:
                hold_reason_counts["no_official_email"] += 1
                funnel["outcomes"]["NO_OFFICIAL_EMAIL"] += 1
                print(f"[HUNTER CANDIDATE] {domain} | NO_OFFICIAL_EMAIL")
                continue
            mx_sources = [
                source for source in domain_sources
                if is_valid_email_and_mx(source.get("email", ""), check_dns=True)
            ]
            if not mx_sources:
                hold_reason_counts["mx_missing"] += 1
                funnel["outcomes"]["MX_FAIL"] += 1
                print(f"[HUNTER CANDIDATE] {domain} | MX_FAIL")
                continue
            funnel["mx_passed"] += len(mx_sources)
            if country_evidence.get("country_verified"):
                funnel["country_verified"] += 1
            selected_source = None
            for email_source in mx_sources:
                address = str(email_source.get("email", "")).strip().lower()
                if address in seen_emails:
                    continue
                selected_source = email_source
                break
            duplicate = (
                domain in known_domains
                or any(str(source.get("email", "")).strip().lower() in known_emails for source in mx_sources)
                or selected_source is None
            )
            if duplicate:
                funnel["duplicates"] += 1
                funnel["outcomes"]["DUPLICATE"] += 1
                print(f"[HUNTER CANDIDATE] {domain} | DUPLICATE")
                continue
            if not country_evidence.get("country_verified") or str(country_evidence.get("country", country_evidence.get("country_code", ""))).upper() not in {"US", "USA", "UNITED STATES"}:
                hold_reason_counts["country_unverified"] += 1
                funnel["outcomes"]["COUNTRY_HELD"] += 1
                print(f"[HUNTER CANDIDATE] {domain} | COUNTRY_HELD")
                continue
            email_source = selected_source
            address = str(email_source["email"]).strip().lower()
            seen_emails.add(address)
            print(f"[HUNTER CANDIDATE] {domain} | MX_PASS | COUNTRY_PASS | AWAITING_CRM_QUALIFICATION")
            results.append({
                    "business_name": item.get("title", domain).split(" - ")[0][:120],
                    "domain": domain,
                    "email": address,
                    "source_url": link,
                    "source_title": item.get("title", domain),
                    "email_source_url": email_source["source_url"],
                    "email_source_type": email_source["source_type"],
                    "public_contact_page_evidence": email_source["source_type"] == "public_contact_page",
                    "contact_role_relevance": bool(
                        email_source["source_type"] == "public_contact_page"
                        and _is_role_relevant_business_mailbox(address)
                    ),
                    "city": "",
                    "country": country_evidence["country"],
                    "country_code": str(country_evidence["country"] or "").lower(),
                    "country_name": country_evidence["country_name"],
                    "country_verified": country_evidence["country_verified"],
                    "postal_verified": bool(country_evidence["country_verified"]),
                    "country_source": country_evidence["country_source"],
                    "country_tld_hint": country_evidence["country_tld_hint"],
                    "country_tld_hint_only": country_evidence["country_tld_hint_only"],
                    "mx_verified": True,
                    "email_mx_verified": True,
                    "status": "VERIFIED_READY",
                    "candidate_outcome": "VERIFIED_READY",
                    "discovery_stage": "US_COUNTRY_MX_NON_DUPLICATE",
                    "public_business_address": public_address,
                    "subscriber_type": subscriber_type,
                    "legitimate_interest_assessed": False,
                    "consent_evidence": "",
                    "contact_source_evidence": "PUBLIC_WEBSITE_CONTACT" if email_source["source_type"] == "public_contact_page" else "PUBLIC_WEBSITE",
                    "is_verified_b2b": bool(
                        subscriber_type == "corporate"
                        and country_evidence["country_verified"]
                        and email_source["source_type"] == "public_contact_page"
                    )
                })
    LAST_DISCOVERY_HOLD_REASONS.update({
        key: LAST_DISCOVERY_HOLD_REASONS.get(key, 0) + value
        for key, value in hold_reason_counts.items()
    })
    for key in ("searched", "domains_crawled", "emails_found", "mx_passed", "country_verified", "duplicates"):
        LAST_CANDIDATE_FUNNEL[key] = int(LAST_CANDIDATE_FUNNEL.get(key, 0) or 0) + int(funnel.get(key, 0) or 0)
    # Keep the legacy key present for consumers, but discovery never increments it.
    LAST_CANDIDATE_FUNNEL.setdefault("verified_ready", 0)
    outcomes = LAST_CANDIDATE_FUNNEL.setdefault("outcomes", {})
    for key, value in funnel["outcomes"].items():
        outcomes[key] = int(outcomes.get(key, 0) or 0) + int(value or 0)
    print("[LEAD HOLD REASONS] " + json.dumps(hold_reason_counts, sort_keys=True))
    return results[:limit]



# Ordered high-availability public mirrors. Allow city-regex queries to finish;
# transient HTTP failures/timeouts immediately advance to the next mirror.
OVERPASS_TIMEOUT_SECONDS = 30
OVERPASS_ENDPOINTS = (
    "https://overpass-api.de/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.openstreetmap.ru/cgi/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
)
_US_CITY_BBOX = {
    "Houston, Texas": (29.55, -95.65, 30.15, -95.05),
    "Seattle, Washington": (47.45, -122.45, 47.75, -122.20),
    "Denver, Colorado": (39.60, -105.10, 39.85, -104.75),
    "Fort Worth, Texas": (32.55, -97.55, 32.95, -97.05),
    "Columbus, Ohio": (39.85, -83.15, 40.15, -82.75),
    "San Diego, California": (32.60, -117.30, 32.95, -116.95),
    "San Jose, California": (37.20, -121.95, 37.45, -121.70),
    "Nashville, Tennessee": (36.00, -87.00, 36.30, -86.60),
    "El Paso, Texas": (31.65, -106.60, 31.95, -106.25),
    "Washington, District of Columbia": (38.80, -77.15, 39.00, -76.90),
    "Boston, Massachusetts": (42.20, -71.20, 42.45, -70.95),
    "Portland, Oregon": (45.40, -122.85, 45.65, -122.50),
    "Las Vegas, Nevada": (36.00, -115.35, 36.30, -114.95),
}

def _overpass_query_for_bbox(bbox):
    south, west, north, east = bbox
    box = f"{south},{west},{north},{east}"
    filters = []
    for key, values in (("amenity", "dentist|doctors|clinic"),
                        ("office", "accountant|lawyer|tax_advisor"),
                        ("craft", "roofer|hvac|plumber|electrician")):
        for element in ("node", "way"):
            for website_key in ("website", "contact:website"):
                filters.append(f'{element}["{key}"~"^({values})$"]["{website_key}"]({box});')
    return "[out:json][timeout:25];(" + "".join(filters) + ");out tags center 40;"

def _overpass_elements(payload):
    if not isinstance(payload, dict) or not isinstance(payload.get("elements"), list):
        return []
    found = []
    for element in payload["elements"]:
        if not isinstance(element, dict):
            continue
        tags = element.get("tags") if isinstance(element.get("tags"), dict) else {}
        website = str(tags.get("website") or tags.get("contact:website") or "").strip()
        name = str(tags.get("name") or "").strip()
        if website and name:
            found.append((element, tags, website, name))
    return found

def _discover_overpass_website_leads(city, category, limit):
    bbox = _US_CITY_BBOX.get(city)
    if not bbox:
        return []
    query = _overpass_query_for_bbox(bbox)
    payload = None
    for endpoint in OVERPASS_ENDPOINTS:
        try:
            request = urllib.request.Request(endpoint, data=urllib.parse.urlencode({"data": query}).encode("utf-8"), method="POST",
                headers={"User-Agent": "UmmehibaLeadResearch/1.0 (+https://ummehiba290-dev.github.io/portfolio/)",
                         "Accept": "application/json", "Content-Type": "application/x-www-form-urlencoded"})
            with safe_urlopen(request, timeout=OVERPASS_TIMEOUT_SECONDS) as response:
                status = getattr(response, "status", 200)
                body = response.read(4_000_000).decode("utf-8", errors="replace")
            if status in (202, 403, 429) or status >= 500:
                continue
            candidate = json.loads(body)
            if isinstance(candidate, dict) and isinstance(candidate.get("elements"), list):
                payload = candidate
                break
        except Exception as exc:
            print(f"[OVERPASS] Mirror failed ({type(exc).__name__}); rotating.")
    if payload is None:
        print("[OVERPASS] All mirrors unavailable; retaining Nominatim fallback.")
        return []
    leads, domains, emails = [], set(), set()
    for element, tags, website, name in _overpass_elements(payload):
        if len(leads) >= limit:
            break
        domain = extract_actual_domain(website)
        if not domain or domain in domains or domain in _CYCLE_CRAWLED_DOMAINS or _is_excluded_directory_result(domain, name, ""):
            continue
        base_url = website if website.startswith(("http://", "https://")) else "https://" + website
        if urllib.parse.urlsplit(base_url).scheme not in ("http", "https"):
            continue
        domains.add(domain)
        _CYCLE_CRAWLED_DOMAINS.add(domain)
        street = " ".join(x for x in (str(tags.get("addr:housenumber") or ""), str(tags.get("addr:street") or "")) if x)
        locality = str(tags.get("addr:city") or tags.get("addr:town") or city.split(",")[0]).strip()
        state = str(tags.get("addr:state") or city.split(",")[-1]).strip()
        postcode = str(tags.get("addr:postcode") or "").strip()
        osm_postal = bool(street and re.fullmatch(r"\d{5}(?:-\d{4})?", postcode))
        osm_address = ", ".join(x for x in (street, locality, state, postcode, "United States") if x)
        try:
            page = html.unescape(_fetch_text(base_url, timeout=7))
        except Exception:
            page = ""
        # Crawl first so postal evidence on /contact and /about pages is available
        # before the qualification gate; city/state hints alone never qualify a lead.
        contacts = crawl_domain_contacts(base_url)
        funnel = LAST_CANDIDATE_FUNNEL
        for key in ("searched", "domains_crawled", "emails_found", "mx_passed",
                    "country_verified", "duplicates", "verified_ready"):
            funnel[key] = int(funnel.get(key, 0) or 0)
        funnel.setdefault("outcomes", {})
        funnel["searched"] += 1
        funnel["domains_crawled"] += 1
        page_fields = _first_party_us_postal_fields(page)
        contact_postal = next((item for item in contacts
                               if item.get("address") and item.get("city")
                               and item.get("state") and item.get("postcode")), {})
        postal_text = ", ".join(x for x in (
            page_fields.get("address") or contact_postal.get("address") or street,
            page_fields.get("city") or contact_postal.get("city") or locality,
            page_fields.get("state") or contact_postal.get("state") or state,
            page_fields.get("postcode") or contact_postal.get("postcode") or postcode
        ) if x)
        page_postal = bool(page_fields.get("address") and page_fields.get("postcode"))
        contact_postal_complete = bool(contact_postal)
        postal = verify_us_secondary_evidence(
            domain, page, postal_text, f"{locality}, {state} {category}"
        ) if (page_postal or contact_postal_complete or osm_postal) else {"country_verified": False}
        if not postal.get("country_verified"):
            print(f"[OVERPASS] Holding {domain}: US postal evidence not verified.")
            funnel["outcomes"]["COUNTRY_HELD"] = int(funnel["outcomes"].get("COUNTRY_HELD", 0) or 0) + 1
            continue
        funnel["country_verified"] += 1
        for source in contacts:
            email = str(source.get("email") or "").strip().lower()
            if not email or email in emails or not is_business_email_for_domain(email, domain):
                continue
            funnel["emails_found"] += 1
            if not is_valid_email_and_mx(email, check_dns=True):
                funnel["outcomes"]["MX_FAIL"] = int(funnel["outcomes"].get("MX_FAIL", 0) or 0) + 1
                continue
            funnel["mx_passed"] += 1
            if not postal.get("country_verified"):
                continue
            emails.add(email)
            leads.append({
                "business_name": name[:120], "domain": domain, "email": email,
                "source_url": base_url, "email_source_url": source.get("source_url", base_url),
                "email_source_type": source.get("source_type", "public_website"),
                "public_contact_page_evidence": source.get("source_type") == "public_contact_page",
                "mx_verified": True, "email_mx_verified": True, "email_verification_method": "syntax_and_dns_mx",
                "mailbox_existence_confirmed": False, "country": "US", "country_code": "us",
                "country_name": "United States", "country_verified": True, "postal_verified": True,
                "country_source": postal.get("country_source", "verified_us_postal_address"),
                "public_business_address": postal_text[:500], "public_business_address_source_url": base_url,
                "subscriber_type": "corporate",
                "contact_source_evidence": "PUBLIC_WEBSITE_CONTACT" if source.get("source_type") == "public_contact_page" else "PUBLIC_WEBSITE",
                "discovery_source": "openstreetmap_overpass_website_tag",
                "is_verified_b2b": source.get("source_type") == "public_contact_page",
                "status": "VERIFIED_READY", "candidate_outcome": "VERIFIED_READY",
            })
            funnel["verified_ready"] += 1
            funnel["outcomes"]["VERIFIED_READY"] = int(
                funnel["outcomes"].get("VERIFIED_READY", 0) or 0
            ) + 1
            print(f"[OVERPASS CANDIDATE] {domain} | MX_PASS | POSTAL_PASS | AWAITING_CRM_QUALIFICATION")
            break
    print(f"[OVERPASS] {city} {category}: {len(leads)} candidates passed DNS MX and US postal gates.")
    return leads[:limit]


def discover_overpass_b2b_leads(limit: int = 10) -> List[Dict[str, Any]]:
    """Harvest official OSM website tags through rotating Overpass mirrors.

    This is discovery only: every candidate still needs first-party US postal
    evidence and a live DNS MX check before it can enter CRM qualification.
    """
    try:
        requested = max(0, min(int(limit), 10))
    except (TypeError, ValueError):
        requested = 0
    if requested == 0:
        return []
    # Las Vegas dentist was the proven live Hunter market in run #49708782680.
    # Keep it first so production/scheduled cycles exercise the same POI path.
    markets = (
        ("Las Vegas, Nevada", "dentist"),
        ("Houston, Texas", "dentist"),
        ("Seattle, Washington", "clinic"),
        ("Denver, Colorado", "roofer"),
        ("Fort Worth, Texas", "electrician"),
        ("Columbus, Ohio", "accountant"),
    )
    collected = []
    seen = set()
    for city, category in markets:
        if len(collected) >= requested:
            break
        for lead in _discover_overpass_website_leads(city, category, requested - len(collected)):
            key = (str(lead.get("email", "")).strip().lower(),
                   str(lead.get("domain", "")).strip().lower())
            if key[0] and key not in seen:
                seen.add(key)
                collected.append(lead)
                if len(collected) >= requested:
                    break
    print(f"[OVERPASS HUNTER] {len(collected)}/{requested} candidates passed DNS MX and first-party US postal verification.")
    return collected[:requested]


def discover_osm_b2b_leads(limit: int = 10) -> List[Dict[str, Any]]:
    """One-request-per-cycle Nominatim POI discovery; contacts and MX remain verified separately."""
    from datetime import datetime, timezone
    # US-first rotation: one Nominatim query per cycle respects public-service rate limits.
    # One Nominatim request per cycle; rotate through 200+ US city/niche pairs.
    # Nominatim free-form search receives the human-readable POI term; the OSM key/value
    # is retained as explicit matrix metadata for auditability (not treated as a filter).
    markets = [
        ("US", "United States", "Houston, Texas", "amenity=dentist", "dentist"),
        ("US", "United States", "Houston, Texas", "amenity=doctors", "doctors"),
        ("US", "United States", "Houston, Texas", "amenity=clinic", "clinic"),
        ("US", "United States", "Houston, Texas", "craft=roofer", "roofer"),
        ("US", "United States", "Houston, Texas", "craft=plumber", "plumber"),
        ("US", "United States", "Houston, Texas", "craft=electrician", "electrician"),
        ("US", "United States", "Houston, Texas", "craft=hvac", "HVAC contractor"),
        ("US", "United States", "Houston, Texas", "office=accountant", "accountant"),
        ("US", "United States", "Houston, Texas", "office=lawyer", "lawyer"),
        ("US", "United States", "Houston, Texas", "office=estate_agent", "real estate agent"),
        ("US", "United States", "Dallas, Texas", "amenity=dentist", "dentist"),
        ("US", "United States", "Dallas, Texas", "amenity=doctors", "doctors"),
        ("US", "United States", "Dallas, Texas", "amenity=clinic", "clinic"),
        ("US", "United States", "Dallas, Texas", "craft=roofer", "roofer"),
        ("US", "United States", "Dallas, Texas", "craft=plumber", "plumber"),
        ("US", "United States", "Dallas, Texas", "craft=electrician", "electrician"),
        ("US", "United States", "Dallas, Texas", "craft=hvac", "HVAC contractor"),
        ("US", "United States", "Dallas, Texas", "office=accountant", "accountant"),
        ("US", "United States", "Dallas, Texas", "office=lawyer", "lawyer"),
        ("US", "United States", "Dallas, Texas", "office=estate_agent", "real estate agent"),
        ("US", "United States", "Phoenix, Arizona", "amenity=dentist", "dentist"),
        ("US", "United States", "Phoenix, Arizona", "amenity=doctors", "doctors"),
        ("US", "United States", "Phoenix, Arizona", "amenity=clinic", "clinic"),
        ("US", "United States", "Phoenix, Arizona", "craft=roofer", "roofer"),
        ("US", "United States", "Phoenix, Arizona", "craft=plumber", "plumber"),
        ("US", "United States", "Phoenix, Arizona", "craft=electrician", "electrician"),
        ("US", "United States", "Phoenix, Arizona", "craft=hvac", "HVAC contractor"),
        ("US", "United States", "Phoenix, Arizona", "office=accountant", "accountant"),
        ("US", "United States", "Phoenix, Arizona", "office=lawyer", "lawyer"),
        ("US", "United States", "Phoenix, Arizona", "office=estate_agent", "real estate agent"),
        ("US", "United States", "San Antonio, Texas", "amenity=dentist", "dentist"),
        ("US", "United States", "San Antonio, Texas", "amenity=doctors", "doctors"),
        ("US", "United States", "San Antonio, Texas", "amenity=clinic", "clinic"),
        ("US", "United States", "San Antonio, Texas", "craft=roofer", "roofer"),
        ("US", "United States", "San Antonio, Texas", "craft=plumber", "plumber"),
        ("US", "United States", "San Antonio, Texas", "craft=electrician", "electrician"),
        ("US", "United States", "San Antonio, Texas", "craft=hvac", "HVAC contractor"),
        ("US", "United States", "San Antonio, Texas", "office=accountant", "accountant"),
        ("US", "United States", "San Antonio, Texas", "office=lawyer", "lawyer"),
        ("US", "United States", "San Antonio, Texas", "office=estate_agent", "real estate agent"),
        ("US", "United States", "Austin, Texas", "amenity=dentist", "dentist"),
        ("US", "United States", "Austin, Texas", "amenity=doctors", "doctors"),
        ("US", "United States", "Austin, Texas", "amenity=clinic", "clinic"),
        ("US", "United States", "Austin, Texas", "craft=roofer", "roofer"),
        ("US", "United States", "Austin, Texas", "craft=plumber", "plumber"),
        ("US", "United States", "Austin, Texas", "craft=electrician", "electrician"),
        ("US", "United States", "Austin, Texas", "craft=hvac", "HVAC contractor"),
        ("US", "United States", "Austin, Texas", "office=accountant", "accountant"),
        ("US", "United States", "Austin, Texas", "office=lawyer", "lawyer"),
        ("US", "United States", "Austin, Texas", "office=estate_agent", "real estate agent"),
        ("US", "United States", "Jacksonville, Florida", "amenity=dentist", "dentist"),
        ("US", "United States", "Jacksonville, Florida", "amenity=doctors", "doctors"),
        ("US", "United States", "Jacksonville, Florida", "amenity=clinic", "clinic"),
        ("US", "United States", "Jacksonville, Florida", "craft=roofer", "roofer"),
        ("US", "United States", "Jacksonville, Florida", "craft=plumber", "plumber"),
        ("US", "United States", "Jacksonville, Florida", "craft=electrician", "electrician"),
        ("US", "United States", "Jacksonville, Florida", "craft=hvac", "HVAC contractor"),
        ("US", "United States", "Jacksonville, Florida", "office=accountant", "accountant"),
        ("US", "United States", "Jacksonville, Florida", "office=lawyer", "lawyer"),
        ("US", "United States", "Jacksonville, Florida", "office=estate_agent", "real estate agent"),
        ("US", "United States", "Charlotte, North Carolina", "amenity=dentist", "dentist"),
        ("US", "United States", "Charlotte, North Carolina", "amenity=doctors", "doctors"),
        ("US", "United States", "Charlotte, North Carolina", "amenity=clinic", "clinic"),
        ("US", "United States", "Charlotte, North Carolina", "craft=roofer", "roofer"),
        ("US", "United States", "Charlotte, North Carolina", "craft=plumber", "plumber"),
        ("US", "United States", "Charlotte, North Carolina", "craft=electrician", "electrician"),
        ("US", "United States", "Charlotte, North Carolina", "craft=hvac", "HVAC contractor"),
        ("US", "United States", "Charlotte, North Carolina", "office=accountant", "accountant"),
        ("US", "United States", "Charlotte, North Carolina", "office=lawyer", "lawyer"),
        ("US", "United States", "Charlotte, North Carolina", "office=estate_agent", "real estate agent"),
        ("US", "United States", "Indianapolis, Indiana", "amenity=dentist", "dentist"),
        ("US", "United States", "Indianapolis, Indiana", "amenity=doctors", "doctors"),
        ("US", "United States", "Indianapolis, Indiana", "amenity=clinic", "clinic"),
        ("US", "United States", "Indianapolis, Indiana", "craft=roofer", "roofer"),
        ("US", "United States", "Indianapolis, Indiana", "craft=plumber", "plumber"),
        ("US", "United States", "Indianapolis, Indiana", "craft=electrician", "electrician"),
        ("US", "United States", "Indianapolis, Indiana", "craft=hvac", "HVAC contractor"),
        ("US", "United States", "Indianapolis, Indiana", "office=accountant", "accountant"),
        ("US", "United States", "Indianapolis, Indiana", "office=lawyer", "lawyer"),
        ("US", "United States", "Indianapolis, Indiana", "office=estate_agent", "real estate agent"),
        ("US", "United States", "Seattle, Washington", "amenity=dentist", "dentist"),
        ("US", "United States", "Seattle, Washington", "amenity=doctors", "doctors"),
        ("US", "United States", "Seattle, Washington", "amenity=clinic", "clinic"),
        ("US", "United States", "Seattle, Washington", "craft=roofer", "roofer"),
        ("US", "United States", "Seattle, Washington", "craft=plumber", "plumber"),
        ("US", "United States", "Seattle, Washington", "craft=electrician", "electrician"),
        ("US", "United States", "Seattle, Washington", "craft=hvac", "HVAC contractor"),
        ("US", "United States", "Seattle, Washington", "office=accountant", "accountant"),
        ("US", "United States", "Seattle, Washington", "office=lawyer", "lawyer"),
        ("US", "United States", "Seattle, Washington", "office=estate_agent", "real estate agent"),
        ("US", "United States", "Denver, Colorado", "amenity=dentist", "dentist"),
        ("US", "United States", "Denver, Colorado", "amenity=doctors", "doctors"),
        ("US", "United States", "Denver, Colorado", "amenity=clinic", "clinic"),
        ("US", "United States", "Denver, Colorado", "craft=roofer", "roofer"),
        ("US", "United States", "Denver, Colorado", "craft=plumber", "plumber"),
        ("US", "United States", "Denver, Colorado", "craft=electrician", "electrician"),
        ("US", "United States", "Denver, Colorado", "craft=hvac", "HVAC contractor"),
        ("US", "United States", "Denver, Colorado", "office=accountant", "accountant"),
        ("US", "United States", "Denver, Colorado", "office=lawyer", "lawyer"),
        ("US", "United States", "Denver, Colorado", "office=estate_agent", "real estate agent"),
        ("US", "United States", "Fort Worth, Texas", "amenity=dentist", "dentist"),
        ("US", "United States", "Fort Worth, Texas", "amenity=doctors", "doctors"),
        ("US", "United States", "Fort Worth, Texas", "amenity=clinic", "clinic"),
        ("US", "United States", "Fort Worth, Texas", "craft=roofer", "roofer"),
        ("US", "United States", "Fort Worth, Texas", "craft=plumber", "plumber"),
        ("US", "United States", "Fort Worth, Texas", "craft=electrician", "electrician"),
        ("US", "United States", "Fort Worth, Texas", "craft=hvac", "HVAC contractor"),
        ("US", "United States", "Fort Worth, Texas", "office=accountant", "accountant"),
        ("US", "United States", "Fort Worth, Texas", "office=lawyer", "lawyer"),
        ("US", "United States", "Fort Worth, Texas", "office=estate_agent", "real estate agent"),
        ("US", "United States", "Columbus, Ohio", "amenity=dentist", "dentist"),
        ("US", "United States", "Columbus, Ohio", "amenity=doctors", "doctors"),
        ("US", "United States", "Columbus, Ohio", "amenity=clinic", "clinic"),
        ("US", "United States", "Columbus, Ohio", "craft=roofer", "roofer"),
        ("US", "United States", "Columbus, Ohio", "craft=plumber", "plumber"),
        ("US", "United States", "Columbus, Ohio", "craft=electrician", "electrician"),
        ("US", "United States", "Columbus, Ohio", "craft=hvac", "HVAC contractor"),
        ("US", "United States", "Columbus, Ohio", "office=accountant", "accountant"),
        ("US", "United States", "Columbus, Ohio", "office=lawyer", "lawyer"),
        ("US", "United States", "Columbus, Ohio", "office=estate_agent", "real estate agent"),
        ("US", "United States", "San Diego, California", "amenity=dentist", "dentist"),
        ("US", "United States", "San Diego, California", "amenity=doctors", "doctors"),
        ("US", "United States", "San Diego, California", "amenity=clinic", "clinic"),
        ("US", "United States", "San Diego, California", "craft=roofer", "roofer"),
        ("US", "United States", "San Diego, California", "craft=plumber", "plumber"),
        ("US", "United States", "San Diego, California", "craft=electrician", "electrician"),
        ("US", "United States", "San Diego, California", "craft=hvac", "HVAC contractor"),
        ("US", "United States", "San Diego, California", "office=accountant", "accountant"),
        ("US", "United States", "San Diego, California", "office=lawyer", "lawyer"),
        ("US", "United States", "San Diego, California", "office=estate_agent", "real estate agent"),
        ("US", "United States", "San Jose, California", "amenity=dentist", "dentist"),
        ("US", "United States", "San Jose, California", "amenity=doctors", "doctors"),
        ("US", "United States", "San Jose, California", "amenity=clinic", "clinic"),
        ("US", "United States", "San Jose, California", "craft=roofer", "roofer"),
        ("US", "United States", "San Jose, California", "craft=plumber", "plumber"),
        ("US", "United States", "San Jose, California", "craft=electrician", "electrician"),
        ("US", "United States", "San Jose, California", "craft=hvac", "HVAC contractor"),
        ("US", "United States", "San Jose, California", "office=accountant", "accountant"),
        ("US", "United States", "San Jose, California", "office=lawyer", "lawyer"),
        ("US", "United States", "San Jose, California", "office=estate_agent", "real estate agent"),
        ("US", "United States", "Nashville, Tennessee", "amenity=dentist", "dentist"),
        ("US", "United States", "Nashville, Tennessee", "amenity=doctors", "doctors"),
        ("US", "United States", "Nashville, Tennessee", "amenity=clinic", "clinic"),
        ("US", "United States", "Nashville, Tennessee", "craft=roofer", "roofer"),
        ("US", "United States", "Nashville, Tennessee", "craft=plumber", "plumber"),
        ("US", "United States", "Nashville, Tennessee", "craft=electrician", "electrician"),
        ("US", "United States", "Nashville, Tennessee", "craft=hvac", "HVAC contractor"),
        ("US", "United States", "Nashville, Tennessee", "office=accountant", "accountant"),
        ("US", "United States", "Nashville, Tennessee", "office=lawyer", "lawyer"),
        ("US", "United States", "Nashville, Tennessee", "office=estate_agent", "real estate agent"),
        ("US", "United States", "El Paso, Texas", "amenity=dentist", "dentist"),
        ("US", "United States", "El Paso, Texas", "amenity=doctors", "doctors"),
        ("US", "United States", "El Paso, Texas", "amenity=clinic", "clinic"),
        ("US", "United States", "El Paso, Texas", "craft=roofer", "roofer"),
        ("US", "United States", "El Paso, Texas", "craft=plumber", "plumber"),
        ("US", "United States", "El Paso, Texas", "craft=electrician", "electrician"),
        ("US", "United States", "El Paso, Texas", "craft=hvac", "HVAC contractor"),
        ("US", "United States", "El Paso, Texas", "office=accountant", "accountant"),
        ("US", "United States", "El Paso, Texas", "office=lawyer", "lawyer"),
        ("US", "United States", "El Paso, Texas", "office=estate_agent", "real estate agent"),
        ("US", "United States", "Washington, District of Columbia", "amenity=dentist", "dentist"),
        ("US", "United States", "Washington, District of Columbia", "amenity=doctors", "doctors"),
        ("US", "United States", "Washington, District of Columbia", "amenity=clinic", "clinic"),
        ("US", "United States", "Washington, District of Columbia", "craft=roofer", "roofer"),
        ("US", "United States", "Washington, District of Columbia", "craft=plumber", "plumber"),
        ("US", "United States", "Washington, District of Columbia", "craft=electrician", "electrician"),
        ("US", "United States", "Washington, District of Columbia", "craft=hvac", "HVAC contractor"),
        ("US", "United States", "Washington, District of Columbia", "office=accountant", "accountant"),
        ("US", "United States", "Washington, District of Columbia", "office=lawyer", "lawyer"),
        ("US", "United States", "Washington, District of Columbia", "office=estate_agent", "real estate agent"),
        ("US", "United States", "Boston, Massachusetts", "amenity=dentist", "dentist"),
        ("US", "United States", "Boston, Massachusetts", "amenity=doctors", "doctors"),
        ("US", "United States", "Boston, Massachusetts", "amenity=clinic", "clinic"),
        ("US", "United States", "Boston, Massachusetts", "craft=roofer", "roofer"),
        ("US", "United States", "Boston, Massachusetts", "craft=plumber", "plumber"),
        ("US", "United States", "Boston, Massachusetts", "craft=electrician", "electrician"),
        ("US", "United States", "Boston, Massachusetts", "craft=hvac", "HVAC contractor"),
        ("US", "United States", "Boston, Massachusetts", "office=accountant", "accountant"),
        ("US", "United States", "Boston, Massachusetts", "office=lawyer", "lawyer"),
        ("US", "United States", "Boston, Massachusetts", "office=estate_agent", "real estate agent"),
        ("US", "United States", "Portland, Oregon", "amenity=dentist", "dentist"),
        ("US", "United States", "Portland, Oregon", "amenity=doctors", "doctors"),
        ("US", "United States", "Portland, Oregon", "amenity=clinic", "clinic"),
        ("US", "United States", "Portland, Oregon", "craft=roofer", "roofer"),
        ("US", "United States", "Portland, Oregon", "craft=plumber", "plumber"),
        ("US", "United States", "Portland, Oregon", "craft=electrician", "electrician"),
        ("US", "United States", "Portland, Oregon", "craft=hvac", "HVAC contractor"),
        ("US", "United States", "Portland, Oregon", "office=accountant", "accountant"),
        ("US", "United States", "Portland, Oregon", "office=lawyer", "lawyer"),
        ("US", "United States", "Portland, Oregon", "office=estate_agent", "real estate agent"),
        ("US", "United States", "Las Vegas, Nevada", "amenity=dentist", "dentist"),
        ("US", "United States", "Las Vegas, Nevada", "amenity=doctors", "doctors"),
        ("US", "United States", "Las Vegas, Nevada", "amenity=clinic", "clinic"),
        ("US", "United States", "Las Vegas, Nevada", "craft=roofer", "roofer"),
        ("US", "United States", "Las Vegas, Nevada", "craft=plumber", "plumber"),
        ("US", "United States", "Las Vegas, Nevada", "craft=electrician", "electrician"),
        ("US", "United States", "Las Vegas, Nevada", "craft=hvac", "HVAC contractor"),
        ("US", "United States", "Las Vegas, Nevada", "office=accountant", "accountant"),
        ("US", "United States", "Las Vegas, Nevada", "office=lawyer", "lawyer"),
        ("US", "United States", "Las Vegas, Nevada", "office=estate_agent", "real estate agent"),
    ]
    try:
        limit = max(1, min(int(limit), 10))
        run_number = max(0, int(os.getenv("GITHUB_RUN_NUMBER", "0") or 0))
    except (TypeError, ValueError):
        limit, run_number = 10, 0
    code, country_name, city, osm_tag, category = markets[run_number % len(markets)]
    query = f"{category}, {city}, {country_name}"
    print(f"[SEARCH QUERY] provider=overpass | query={query}")
    overpass_leads = _discover_overpass_website_leads(city, category, limit)
    if overpass_leads:
        return overpass_leads[:limit]
    print(f"[NOMINATIM] Rotating US POI pair {run_number % len(markets) + 1}/{len(markets)}: {city} | {osm_tag}")
    params = urllib.parse.urlencode({
        "q": query, "countrycodes": code.lower(), "format": "jsonv2",
        "addressdetails": 1, "extratags": 1, "namedetails": 1,
        "limit": min(50, max(10, limit * 5)),
    })
    request = urllib.request.Request(
        "https://nominatim.openstreetmap.org/search?" + params,
        headers={
            "User-Agent": "UmmehibaLeadResearch/1.0 (business discovery; https://ummehiba290-dev.github.io/portfolio/; contact: ummehiba290@gmail.com)",
            "Accept": "application/json", "Accept-Language": "en",
            "From": "ummehiba290@gmail.com",
        },
    )
    def fallback_to_first_party_search(reason: str):
        # Do not hammer Nominatim after a challenge/rate-limit response. Switch to
        # DDG HTML/Lite/Bing; their own bounded backoff and normal first-party,
        # country, custom-domain, and DNS MX gates remain in force.
        delay = 1
        print(f"[NOMINATIM] {reason}; pausing {delay}s then rotating to first-party search providers.")
        time.sleep(delay)
        commercial_terms = {
            "dentist": "family dentist", "doctors": "medical clinic", "clinic": "medical clinic",
            "roofer": "roofing company", "plumber": "plumbing company", "electrician": "electrical contractor",
            "HVAC contractor": "HVAC company", "accountant": "accounting firm", "lawyer": "law firm",
            "real estate agent": "local real estate agency",
        }
        fallback_category = commercial_terms.get(category, category)
        fallback_query = f'"{fallback_category}" "{city}" "{country_name}" official website'
        leads = discover_verified_leads(fallback_query, limit, use_serpapi=False)
        print(f"[NOMINATIM] First-party search fallback qualified {len(leads)} MX-verified contact(s).")
        return leads

    try:
        with safe_urlopen(request, timeout=25) as response:
            status = getattr(response, "status", 200)
            body = response.read(2_000_000).decode("utf-8", errors="replace")
        challenge_markers = ("captcha", "verify you are human", "automated queries",
                             "access denied", "challenge-platform", "rate limit")
        if status in (202, 403) or any(marker in body[:100_000].casefold() for marker in challenge_markers):
            return fallback_to_first_party_search(f"HTTP {status} challenge response")
        payload = json.loads(body)
        if not isinstance(payload, list):
            return fallback_to_first_party_search("non-JSON/list response")
    except Exception as exc:
        print(f"[NOMINATIM] {code} {city} request unavailable ({type(exc).__name__}); rotating safely.")
        return fallback_to_first_party_search(f"{type(exc).__name__} provider failure")

    results, seen_domains, seen_emails = [], set(), set()
    for place in payload:
        if len(results) >= limit or not isinstance(place, dict):
            break
        addr = place.get("address") if isinstance(place.get("address"), dict) else {}
        tags = place.get("extratags") if isinstance(place.get("extratags"), dict) else {}
        object_tags = place.get("tags") if isinstance(place.get("tags"), dict) else {}
        website = str(
            tags.get("website") or tags.get("contact:website") or tags.get("url")
            or object_tags.get("website") or object_tags.get("contact:website")
            or object_tags.get("url") or ""
        ).strip()
        names = place.get("namedetails") if isinstance(place.get("namedetails"), dict) else {}
        name = str(names.get("name") or place.get("name") or "").strip()
        locality = str(addr.get("city") or addr.get("town") or addr.get("village") or addr.get("municipality") or "").strip()
        road = str(addr.get("road") or addr.get("pedestrian") or "").strip()
        if not name or not locality:
            continue
        public_address = ", ".join(x for x in (
            " ".join(x for x in (str(addr.get("house_number") or ""), road) if x),
            locality, str(addr.get("state") or ""), str(addr.get("postcode") or ""), country_name
        ) if x)
        domain = extract_actual_domain(website)
        if (not website or not domain or domain in seen_domains or domain in _CYCLE_CRAWLED_DOMAINS
                or _is_excluded_directory_result(domain, name, "")):
            continue
        base_url = website if website.startswith(("http://", "https://")) else "https://" + website
        if urllib.parse.urlsplit(base_url).scheme not in {"http", "https"}:
            continue
        osm_country_verified = str(addr.get("country_code") or "").casefold() == code.casefold()
        try:
            official_page = html.unescape(_fetch_text(base_url, timeout=7))
        except Exception:
            official_page = ""
        secondary_country = verify_us_secondary_evidence(
            domain, official_page, public_address,
            f"{locality}, {addr.get('state') or ''} {category}",
        ) if official_page else {"country_verified": False}
        if not osm_country_verified and not secondary_country.get("country_verified"):
            print(f"[NOMINATIM] Holding {domain}: neither OSM country_code nor first-party US postal evidence verified.")
            continue
        country_source = (
            "openstreetmap_nominatim_poi_address" if osm_country_verified
            else secondary_country.get("country_source", "official_site_us_postal_address")
        )
        seen_domains.add(domain)
        _CYCLE_CRAWLED_DOMAINS.add(domain)
        print(f"[OSM POI WEBSITE] name={name[:80]} | domain={domain} | country_verified={osm_country_verified} | source=openstreetmap")
        print(f"[HUNTER CANDIDATE] {domain} | CRAWLED")
        _country, subscriber_type = _country_and_subscriber_type_from_site(base_url)
        # A named local-business POI with its own official website is a commercial SMB lead;
        # retain structured Schema.org classification when the site provides it.
        if not subscriber_type and name and website:
            subscriber_type = "corporate"
        for source in crawl_domain_contacts(base_url):
            address = source["email"]
            if (address in seen_emails or not is_business_email_for_domain(address, domain)
                    or not is_valid_email_and_mx(address, check_dns=True)):
                continue
            seen_emails.add(address)
            results.append({
                "business_name": name[:120], "domain": domain, "email": address,
                "source_url": base_url, "email_source_url": source["source_url"],
                "email_source_type": source["source_type"],
                "public_contact_page_evidence": source["source_type"] == "public_contact_page",
                "mx_verified": True, "email_mx_verified": True,
                "email_verification_method": "syntax_and_dns_mx",
                "mailbox_existence_confirmed": False,
                "country": code, "country_code": str(code).lower(), "country_name": country_name,
                "country_verified": True,
                "postal_verified": bool(
                    secondary_country.get("postal_verified") is True
                    or (osm_country_verified and road and re.fullmatch(r"\d{5}(?:-\d{4})?", str(addr.get("postcode") or "").strip()))
                ),
                "country_source": country_source,
                "public_business_address": public_address[:500],
                "public_business_address_source_url": (
                    "https://www.openstreetmap.org/" + str(place.get("osm_type", "node"))
                    + "/" + str(place.get("osm_id", ""))
                ),
                "subscriber_type": subscriber_type,
                "contact_source_evidence": "PUBLIC_WEBSITE_CONTACT" if source["source_type"] == "public_contact_page" else "PUBLIC_WEBSITE",
                "discovery_source": "openstreetmap_nominatim_search_api",
                "is_verified_b2b": bool(subscriber_type == "corporate" and source["source_type"] == "public_contact_page"),
            })
            break
    print(f"[NOMINATIM] {code} {city}: {len(results)} official-site contacts with DNS MX verified.")
    return results[:limit]


class LeadScraper:
    @staticmethod
    def discover_verified_leads(query: str = "small businesses needing web development", limit: int = 10,
                                use_serpapi: bool | None = None):
        return discover_verified_leads(query, limit, use_serpapi=use_serpapi)

    @staticmethod
    def verify_lead_email(email: str, check_mx: bool = True):
        return verify_lead_email(email, check_mx)