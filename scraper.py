import html
import os
import re
import urllib.parse
import urllib.request
import json
from typing import List, Dict, Any

from safe_http import safe_urlopen
from country_verification import country_hint_from_domain, public_postal_address_from_jsonld, verify_business_country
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

# Permanently exclude directory/review aggregators from lead qualification.
EXCLUDED_DIRECTORY_DOMAINS = {
    "yelp.com", "yelp.ca", "yelp.co.uk", "yelp.com.au",
    "clutch.co", "clutch.io", "clearlyrated.com",
    "yellowpages.com", "yellowpages.ca", "yellowpages.co.uk", "yellowpages.com.au",
    "tradeindia.com", "f6s.com", "educba.com",
    "businessinsider.com", "entrepreneur.com", "forbes.com", "fortune.com",
    "bloomberg.com", "reuters.com", "cnbc.com", "bbc.com", "cnn.com",
    "nytimes.com", "theguardian.com", "wsj.com", "usatoday.com",
    "inc.com", "fastcompany.com", "wired.com", "techcrunch.com",
    "mashable.com", "medium.com", "substack.com", "newsweek.com",
    "theverge.com", "huffpost.com", "business.com",
}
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


def is_business_email_for_domain(email: str, website_domain: str) -> bool:
    """Accept company-domain mailboxes; reject free webmail and unrelated domains."""
    if not email or "@" not in email or not website_domain:
        return False
    mailbox_domain = email.rsplit("@", 1)[1].strip().lower().rstrip(".")
    website_domain = website_domain.strip().lower().removeprefix("www.").rstrip(".")
    if mailbox_domain in FREE_EMAIL_DOMAINS:
        return False
    return mailbox_domain == website_domain or mailbox_domain.endswith("." + website_domain)


SEARCH_ENDPOINT = "https://serpapi.com/search.json"


def extract_actual_domain(url_or_redirect: str) -> str:
    if not url_or_redirect or not isinstance(url_or_redirect, str):
        return ""
    text = url_or_redirect.strip()
    try:
        parsed = urllib.parse.urlparse(text if "://" in text else "https://" + text)
        params = urllib.parse.parse_qs(parsed.query)
        for key in ("uddg", "q", "url"):
            if params.get(key):
                return extract_actual_domain(params[key][0])
        if parsed.netloc.endswith(("google.com", "bing.com")) and parsed.path.startswith("/url"):
            for key in ("q", "url"):
                if params.get(key):
                    return extract_actual_domain(params[key][0])
        host = (parsed.hostname or "").lower()
        return host[4:] if host.startswith("www.") else host
    except Exception:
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
    for url in candidates:
        try:
            body = html.unescape(_fetch_text(url, timeout=5))
            for address in EMAIL_RE.findall(body):
                address = address.lower().strip(".,;:()[]{}<>")
                if not any(x in address for x in ("example.com", "yourdomain", "sentry", "wixpress", "wordpress")):
                    found.setdefault(address, url)
        except Exception:
            continue
    return [{"email": address, "source_url": url,
             "source_type": "public_contact_page" if "contact" in urllib.parse.urlparse(url).path.casefold() else "public_website"}
            for address, url in sorted(found.items())]


def _is_role_relevant_business_mailbox(address: str) -> bool:
    """Recognise public functional inboxes relevant to technical/business outreach."""
    if not isinstance(address, str) or "@" not in address:
        return False
    local = address.rsplit("@", 1)[0].split("+", 1)[0].casefold()
    local = re.sub(r"[._-]+", "", local)
    relevant_mailboxes = {
        "it", "technology", "tech", "digital", "web", "webmaster",
        "security", "cybersecurity", "infosec", "digitalteam", "operations", "business",
        "marketing", "ecommerce", "ecommerce",
    }
    return local in relevant_mailboxes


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
                            use_serpapi: bool | None = None) -> List[Dict[str, Any]]:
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
    for search_query in queries:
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
            link = item.get("link", "")
            domain = extract_actual_domain(link)
            title = str(item.get("title", "") or "")
            snippet = str(item.get("snippet", "") or "")
            if (not domain or domain in seen_domains
                    or not is_local_smb_result(domain, title, snippet)
                    or any(domain == x or domain.endswith("." + x) for x in
                           ("google.com", "bing.com", "facebook.com", "instagram.com", "linkedin.com", "wikipedia.org"))):
                continue
            seen_domains.add(domain)
            base_url = "https://" + domain
            public_address = _public_postal_address_from_site(base_url)
            country_evidence = verify_business_country(domain, public_address) if public_address else {
                "country": "", "country_name": "", "country_verified": False,
                "country_source": "", "country_tld_hint": country_hint_from_domain(domain),
                "country_tld_hint_only": bool(country_hint_from_domain(domain)),
            }
            country, subscriber_type = _country_and_subscriber_type_from_site(base_url)
            for email_source in _email_sources_from_site(base_url):
                address = email_source["email"]
                if (address in seen_emails
                        or not is_business_email_for_domain(address, domain)
                        or not is_valid_email_and_mx(address, check_dns=True)):
                    continue
                seen_emails.add(address)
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
                    "country_code": country_evidence["country"],
                    "country_name": country_evidence["country_name"],
                    "country_verified": country_evidence["country_verified"],
                    "country_source": country_evidence["country_source"],
                    "country_tld_hint": country_evidence["country_tld_hint"],
                    "country_tld_hint_only": country_evidence["country_tld_hint_only"],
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
                break
    return results[:limit]


def discover_osm_b2b_leads(limit: int = 10) -> List[Dict[str, Any]]:
    """One-request-per-cycle Nominatim POI discovery; contacts and MX remain verified separately."""
    from datetime import datetime, timezone
    # US-first rotation: one Nominatim query per cycle respects public-service rate limits.
    markets = [
        ("US", "United States", "Dallas, Texas", "roofing contractors"),
        ("US", "United States", "Houston, Texas", "dentists"),
        ("US", "United States", "Phoenix, Arizona", "medical clinics"),
        ("US", "United States", "Miami, Florida", "accountants"),
        ("US", "United States", "Atlanta, Georgia", "roofing contractors"),
        ("US", "United States", "Chicago, Illinois", "dentists"),
        ("US", "United States", "Los Angeles, California", "medical clinics"),
        ("US", "United States", "New York, New York", "accounting firms"),
        ("US", "United States", "Seattle, Washington", "local agencies"),
        ("US", "United States", "Denver, Colorado", "roofing contractors"),
        ("US", "United States", "Charlotte, North Carolina", "dentists"),
        ("US", "United States", "Tampa, Florida", "medical clinics"),
    ]
    try:
        limit = max(1, min(int(limit), 10))
        run_number = max(0, int(os.getenv("GITHUB_RUN_NUMBER", "0") or 0))
    except (TypeError, ValueError):
        limit, run_number = 10, 0
    code, country_name, city, category = markets[run_number % len(markets)]
    query = f"{category}, {city}, {country_name}"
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
    try:
        with safe_urlopen(request, timeout=25) as response:
            payload = json.loads(response.read(2_000_000).decode("utf-8", errors="replace"))
        if not isinstance(payload, list):
            return []
    except Exception as exc:
        print(f"[NOMINATIM] {code} {city} request unavailable ({type(exc).__name__}); no candidates accepted.")
        return []

    results, seen_domains, seen_emails = [], set(), set()
    for place in payload:
        if len(results) >= limit or not isinstance(place, dict):
            break
        addr = place.get("address") if isinstance(place.get("address"), dict) else {}
        tags = place.get("extratags") if isinstance(place.get("extratags"), dict) else {}
        names = place.get("namedetails") if isinstance(place.get("namedetails"), dict) else {}
        name = str(names.get("name") or place.get("name") or "").strip()
        locality = str(addr.get("city") or addr.get("town") or addr.get("village") or addr.get("municipality") or "").strip()
        road = str(addr.get("road") or addr.get("pedestrian") or "").strip()
        if str(addr.get("country_code") or "").upper() != code or not name or not locality:
            continue
        public_address = ", ".join(x for x in (
            " ".join(x for x in (str(addr.get("house_number") or ""), road) if x),
            locality, str(addr.get("state") or ""), str(addr.get("postcode") or ""), country_name
        ) if x)
        website = str(tags.get("website") or tags.get("contact:website") or "").strip()
        domain = extract_actual_domain(website)
        if (not website or not domain or domain in seen_domains
                or _is_excluded_directory_result(domain, name, "")):
            continue
        base_url = website if website.startswith(("http://", "https://")) else "https://" + website
        if urllib.parse.urlsplit(base_url).scheme not in {"http", "https"}:
            continue
        seen_domains.add(domain)
        _country, subscriber_type = _country_and_subscriber_type_from_site(base_url)
        # A named local-business POI with its own official website is a commercial SMB lead;
        # retain structured Schema.org classification when the site provides it.
        if not subscriber_type and name and website:
            subscriber_type = "corporate"
        for source in _email_sources_from_site(base_url):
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
                "email_mx_verified": True, "email_verification_method": "syntax_and_dns_mx",
                "mailbox_existence_confirmed": False,
                "country": code, "country_code": code, "country_name": country_name,
                "country_verified": True, "country_source": "openstreetmap_nominatim_poi_address",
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
