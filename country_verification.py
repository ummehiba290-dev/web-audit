"""Conservative country evidence for public B2B lead research.

A ccTLD is only a hint. Verification requires a public business postal address
successfully geocoded by Nominatim. Transient failures are never cached as facts.
"""
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

from safe_http import safe_urlopen

TLD_COUNTRY_HINTS = {
    ".co.uk": "GB", ".org.uk": "GB", ".ac.uk": "GB", ".uk": "GB",
    ".com.au": "AU", ".net.au": "AU", ".org.au": "AU", ".au": "AU",
    ".ca": "CA", ".ae": "AE", ".de": "DE", ".fr": "FR",
    ".sg": "SG", ".sa": "SA", ".nz": "NZ", ".us": "US",
}
CACHE_FILE = os.getenv("OSM_COUNTRY_CACHE_FILE", "country_cache.json")
_CACHE = {}
_LAST_REQUEST_AT = None
MIN_REQUEST_INTERVAL_SECONDS = 15.1
REQUEST_TIMEOUT_SECONDS = 12
MAX_LOOKUP_ATTEMPTS = 2
_RETRYABLE_HTTP = {429, 500, 502, 503, 504}
_COUNTRY_NAMES = {
    "US": "United States", "GB": "United Kingdom", "AU": "Australia",
    "CA": "Canada", "AE": "United Arab Emirates", "DE": "Germany",
    "FR": "France", "SG": "Singapore", "SA": "Saudi Arabia",
    "NZ": "New Zealand", "PK": "Pakistan",
}


def _load_persistent_cache():
    try:
        with open(CACHE_FILE, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        if isinstance(data, dict):
            for key, value in data.items():
                if not isinstance(key, str):
                    continue
                # Backward compatibility with the former [ISO, country name] cache.
                if isinstance(value, list) and len(value) == 2:
                    code, name = str(value[0]).upper(), str(value[1])
                    if code in _COUNTRY_NAMES and name:
                        _CACHE[key] = {"country": code, "country_name": name,
                                       "source": "openstreetmap_nominatim_business_address",
                                       "verified_at": ""}
                elif isinstance(value, dict):
                    code = str(value.get("country", "")).upper()
                    name = str(value.get("country_name", ""))
                    if code in _COUNTRY_NAMES and name and value.get("source") == "openstreetmap_nominatim_business_address":
                        _CACHE[key] = dict(value)
    except (OSError, ValueError, TypeError):
        pass


def _save_persistent_cache():
    temporary = CACHE_FILE + ".tmp"
    try:
        with open(temporary, "w", encoding="utf-8") as handle:
            json.dump(_CACHE, handle, ensure_ascii=False)
        os.replace(temporary, CACHE_FILE)
    except OSError as exc:
        print(f"[COUNTRY VERIFY] Persistent cache could not be saved ({type(exc).__name__}).")


_load_persistent_cache()


def country_hint_from_domain(domain: str) -> str:
    """Return a ccTLD hint; never treat it as verification."""
    host = str(domain or "").strip().lower().rstrip(".")
    for suffix, code in sorted(TLD_COUNTRY_HINTS.items(), key=lambda item: -len(item[0])):
        if host.endswith(suffix):
            return code
    return ""


def public_postal_address_from_jsonld(page: str) -> str:
    """Extract a public Organization/LocalBusiness PostalAddress from JSON-LD."""
    scripts = re.findall(
        r"<script\b[^>]*type=[\"']application/ld\+json[\"'][^>]*>(.*?)</script\s*>",
        str(page or ""), flags=re.I | re.S,
    )
    found = []

    def walk(value):
        if isinstance(value, dict):
            address = value.get("address")
            if isinstance(address, dict):
                fields = []
                for key in ("streetAddress", "addressLocality", "addressRegion", "postalCode", "addressCountry"):
                    item = address.get(key)
                    if isinstance(item, dict):
                        item = item.get("name") or item.get("@id") or ""
                    if isinstance(item, str) and item.strip():
                        fields.append(item.strip())
                if len(fields) >= 2:
                    found.append(", ".join(fields))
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
    return found[0][:500] if found else ""


def geocode_business_country(address: str) -> tuple[str, str]:
    """Return verified ISO country/name; retry transient errors and cache only facts."""
    global _LAST_REQUEST_AT
    query = " ".join(str(address or "").split())
    if len(query) < 8:
        return "", ""
    cache_key = query.casefold()
    cached = _CACHE.get(cache_key)
    if isinstance(cached, dict):
        return str(cached.get("country", "")), str(cached.get("country_name", ""))

    params = urllib.parse.urlencode({"q": query, "format": "jsonv2", "addressdetails": 1, "limit": 1})
    request = urllib.request.Request(
        "https://nominatim.openstreetmap.org/search?" + params,
        headers={"User-Agent": "UmmehibaLeadResearch/1.0 (+https://ummehiba290-dev.github.io/portfolio/)"},
    )
    for attempt in range(MAX_LOOKUP_ATTEMPTS):
        if _LAST_REQUEST_AT is not None:
            wait = MIN_REQUEST_INTERVAL_SECONDS - (time.monotonic() - _LAST_REQUEST_AT)
            if wait > 0:
                time.sleep(wait)
        _LAST_REQUEST_AT = time.monotonic()
        try:
            with safe_urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
                payload = json.loads(response.read(200000).decode("utf-8", errors="ignore"))
            details = payload[0].get("address") if isinstance(payload, list) and payload and isinstance(payload[0], dict) else {}
            details = details if isinstance(details, dict) else {}
            code = str(details.get("country_code") or "").strip().upper()
            name = str(details.get("country") or "").strip()
            if code in _COUNTRY_NAMES and name:
                evidence = {
                    "country": code,
                    "country_name": name,
                    "source": "openstreetmap_nominatim_business_address",
                    "verified_at": datetime.now(timezone.utc).isoformat(),
                    "address_query": query[:500],
                }
                _CACHE[cache_key] = evidence
                _save_persistent_cache()
                return code, name
            # A valid empty response is not proof; retry next cycle rather than
            # persisting a negative result that could conceal a transient miss.
            print("[COUNTRY VERIFY] Nominatim returned no verifiable country; lead remains pending.")
            return "", ""
        except urllib.error.HTTPError as exc:
            retryable = exc.code in _RETRYABLE_HTTP
            print(f"[COUNTRY VERIFY] Nominatim HTTP {exc.code} (attempt {attempt + 1}/{MAX_LOOKUP_ATTEMPTS}).")
            if not retryable or attempt + 1 >= MAX_LOOKUP_ATTEMPTS:
                return "", ""
        except (TimeoutError, urllib.error.URLError, OSError, ValueError) as exc:
            print(f"[COUNTRY VERIFY] Nominatim transient failure ({type(exc).__name__}, attempt {attempt + 1}/{MAX_LOOKUP_ATTEMPTS}).")
            if attempt + 1 >= MAX_LOOKUP_ATTEMPTS:
                return "", ""
    return "", ""



_US_STATE_NAMES = (
    "Alabama|Alaska|Arizona|Arkansas|California|Colorado|Connecticut|Delaware|Florida|Georgia|Hawaii|Idaho|Illinois|Indiana|Iowa|Kansas|Kentucky|Louisiana|Maine|Maryland|Massachusetts|Michigan|Minnesota|Mississippi|Missouri|Montana|Nebraska|Nevada|New Hampshire|New Jersey|New Mexico|New York|North Carolina|North Dakota|Ohio|Oklahoma|Oregon|Pennsylvania|Rhode Island|South Carolina|South Dakota|Tennessee|Texas|Utah|Vermont|Virginia|Washington|West Virginia|Wisconsin|Wyoming"
).split("|")
_US_STATE_CODES = set("AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY".split())


def verify_us_secondary_evidence(domain: str, official_page: str,
                                 public_address: str = "",
                                 discovery_context: str = "") -> dict:
    """Verify US jurisdiction from first-party postal-address evidence only.

    A ccTLD, search snippet, phone number, or isolated ZIP/state mention is not
    sufficient. Prefer a complete Schema.org PostalAddress; otherwise require a
    contiguous city/state/ZIP address pattern on the fetched official website.
    """
    page = str(official_page or "")
    context = str(discovery_context or "")
    scripts = re.findall(
        r"<script\b[^>]*type=[\"']application/ld\+json[\"'][^>]*>(.*?)</script\s*>",
        page, flags=re.I | re.S,
    )
    us_labels = {"us", "usa", "united states", "united states of america"}
    postal_addresses = []

    def walk(value):
        if isinstance(value, dict):
            address = value.get("address")
            if isinstance(address, dict):
                country = address.get("addressCountry", "")
                if isinstance(country, dict):
                    country = country.get("name") or country.get("@id") or ""
                state = str(address.get("addressRegion") or "").strip()
                postal = str(address.get("postalCode") or "").strip()
                locality = str(address.get("addressLocality") or "").strip()
                street = str(address.get("streetAddress") or "").strip()
                if (str(country).strip().casefold() in us_labels and state and locality
                        and re.search(r"^\d{5}(?:-\d{4})?$", postal) and street):
                    postal_addresses.append({
                        "street": street, "locality": locality, "state": state,
                        "postal": postal,
                    })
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
    if postal_addresses:
        return {"country": "US", "country_code": "us", "country_name": "United States",
                "country_verified": True, "postal_verified": True,
                "country_source": "official_site_schema_postal_address"}

    # First-party visible address fallback: city, full state or valid USPS code,
    # followed by a 5-digit ZIP (optionally ZIP+4). No phone or TLD inference.
    states = {
        "ALABAMA":"AL","ALASKA":"AK","ARIZONA":"AZ","ARKANSAS":"AR","CALIFORNIA":"CA",
        "COLORADO":"CO","CONNECTICUT":"CT","DELAWARE":"DE","FLORIDA":"FL","GEORGIA":"GA",
        "HAWAII":"HI","IDAHO":"ID","ILLINOIS":"IL","INDIANA":"IN","IOWA":"IA","KANSAS":"KS",
        "KENTUCKY":"KY","LOUISIANA":"LA","MAINE":"ME","MARYLAND":"MD","MASSACHUSETTS":"MA",
        "MICHIGAN":"MI","MINNESOTA":"MN","MISSISSIPPI":"MS","MISSOURI":"MO","MONTANA":"MT",
        "NEBRASKA":"NE","NEVADA":"NV","NEW HAMPSHIRE":"NH","NEW JERSEY":"NJ","NEW MEXICO":"NM",
        "NEW YORK":"NY","NORTH CAROLINA":"NC","NORTH DAKOTA":"ND","OHIO":"OH","OKLAHOMA":"OK",
        "OREGON":"OR","PENNSYLVANIA":"PA","RHODE ISLAND":"RI","SOUTH CAROLINA":"SC",
        "SOUTH DAKOTA":"SD","TENNESSEE":"TN","TEXAS":"TX","UTAH":"UT","VERMONT":"VT",
        "VIRGINIA":"VA","WASHINGTON":"WA","WEST VIRGINIA":"WV","WISCONSIN":"WI","WYOMING":"WY",
    }
    state_names = "|".join(sorted((re.escape(x) for x in states), key=len, reverse=True))
    state_codes = "|".join(sorted(states.values()))
    address_text = " ".join((page, str(public_address or "")))
    city_state_zip = re.compile(
        rf"\b\d{{1,6}}\s+[A-Za-z0-9.'# -]{{2,80}},\s*[A-Za-z .'-]{{2,48}},\s*(?:{state_names}|{state_codes})\s+\d{{5}}(?:-\d{{4}})?\b",
        re.I,
    )
    if city_state_zip.search(address_text):
        return {"country": "US", "country_code": "us", "country_name": "United States",
                "country_verified": True, "postal_verified": True,
                "country_source": "official_site_city_state_zip"}

    # Context is only corroborative; the exact target city/state must also appear
    # as a contiguous postal address on the official first-party page.
    pair = re.search(rf"\b([A-Z][A-Za-z .'-]{2,40}),\s*({state_names})\b", context, re.I)
    if pair:
        city, state = pair.group(1).strip(), pair.group(2).strip()
        if re.search(rf"\b{re.escape(city)}\s*,\s*{re.escape(state)}\s+\d{5}(?:-\d{4})?\b", address_text, re.I):
            return {"country": "US", "country_code": "us", "country_name": "United States",
                    "country_verified": True, "postal_verified": True,
                    "country_source": "official_site_city_state_zip_target"}
    return {"country": "", "country_code": "", "country_name": "",
            "country_verified": False, "postal_verified": False, "country_source": ""}

def verify_business_country(domain: str, public_address: str) -> dict:
    """Return separate TLD hint and auditable structured address evidence."""
    hint = country_hint_from_domain(domain)
    code, name = geocode_business_country(public_address)
    evidence = _CACHE.get(" ".join(str(public_address or "").split()).casefold(), {})
    return {
        "country": code,
        "country_name": name,
        "country_verified": bool(code),
        "country_source": "openstreetmap_nominatim_business_address" if code else "",
        "country_tld_hint": hint,
        "country_tld_hint_only": bool(hint and not code),
        "country_evidence": dict(evidence) if code and isinstance(evidence, dict) else {},
    }
