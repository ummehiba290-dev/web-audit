"""Keyless search-provider rotation. Search results are hints only; scraper.py verifies evidence."""
from html.parser import HTMLParser
import re
import time
import urllib.parse
import urllib.request
from safe_http import safe_urlopen

_BLOCKED = ("duckduckgo.com", "bing.com", "microsoft.com")
_CHALLENGE_MARKERS = (
    "captcha", "unusual traffic", "automated queries", "verify you are human",
    "access denied", "robot check", "consent required", "anomaly-modal",
    "challenge-platform", "security check",
)

class _Parser(HTMLParser):
    """Tolerant anchor extractor for DDG HTML/Lite and Bing result markup."""
    def __init__(self, provider):
        super().__init__(convert_charrefs=True)
        self.provider = provider
        self.results = []
        self._anchors = []
        self._current = None
        self._h2_depth = 0
        self._result_context = 0

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = set((attrs.get("class") or "").split())
        if tag.lower() == "h2":
            self._h2_depth += 1
        if tag.lower() in {"li", "div"} and any(
            token in " ".join(classes).casefold()
            for token in ("result", "b_algo", "web-result")
        ):
            self._result_context += 1
        if tag.lower() == "a":
            href = attrs.get("href", "")
            class_text = " ".join(classes).casefold()
            is_ddg = bool(classes.intersection({"result__a", "result-link", "result-link-a"}))
            is_bing = self.provider == "bing" and self._h2_depth > 0
            is_generic_result = self.provider == "bing" and self._result_context > 0
            if is_ddg or is_bing or is_generic_result:
                self._current = {"href": href, "text": []}

    def handle_data(self, data):
        if self._current is not None and data:
            self._current["text"].append(data)

    def handle_endtag(self, tag):
        if tag.lower() == "a" and self._current is not None:
            href = self._normalise_href(self._current["href"])
            title = " ".join("".join(self._current["text"]).split())
            host = (urllib.parse.urlparse(href).hostname or "").lower()
            if (href.startswith(("http://", "https://")) and title and host
                    and not any(host == blocked or host.endswith("." + blocked) for blocked in _BLOCKED)):
                self.results.append({"link": href, "title": title, "snippet": ""})
            self._current = None
        elif tag.lower() == "h2":
            self._h2_depth = max(0, self._h2_depth - 1)
        elif tag.lower() in {"li", "div"} and self._result_context:
            self._result_context -= 1

    @staticmethod
    def _normalise_href(href):
        href = (href or "").strip()
        parsed = urllib.parse.urlparse(href)
        params = urllib.parse.parse_qs(parsed.query)
        for key in ("uddg", "url", "u"):
            value = params.get(key, [""])[0]
            if not value:
                continue
            if value.startswith("a1"):
                try:
                    import base64
                    value = base64.urlsafe_b64decode(value[2:] + "=" * (-len(value[2:]) % 4)).decode("utf-8", "ignore")
                except Exception:
                    pass
            if value.startswith(("http://", "https://")):
                return value
        if href.startswith("//"):
            return "https:" + href
        return href

def _fetch(provider, url, timeout):
    # Intentionally cookie-less: no Cookie header, browser-like request metadata only.
    # Provider-specific, truthful application identifiers; no browser impersonation.
    # Nominatim uses its own fixed identifying User-Agent and is never rotated.
    user_agents = {
        "ddg-html": "UmmehibaLeadResearch/1.0 (+https://ummehiba290-dev.github.io/portfolio/; contact: ummehiba290@gmail.com)",
        "ddg-lite": "UmmehibaLeadResearch/1.1 (+https://ummehiba290-dev.github.io/portfolio/; contact: ummehiba290@gmail.com)",
        "bing": "UmmehibaLeadResearch/1.2 (+https://ummehiba290-dev.github.io/portfolio/; contact: ummehiba290@gmail.com)",
    }
    request = urllib.request.Request(url, headers={
        "User-Agent": user_agents.get(provider, user_agents["ddg-html"]),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Accept-Encoding": "identity",
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "none",
        "Upgrade-Insecure-Requests": "1",
    })
    with safe_urlopen(request, timeout=timeout) as response:
        status = getattr(response, "status", 200)
        document = response.read(2_000_000).decode("utf-8", errors="replace")
    lower = document[:100_000].casefold()
    if status in (202, 403, 429) or any(marker in lower for marker in _CHALLENGE_MARKERS):
        print(f"[SEARCH FALLBACK] {provider}: likely bot/challenge response (HTTP {status}, {len(document)} bytes); rotating.")
        return []
    parser = _Parser(provider)
    parser.feed(document)
    unique, seen = [], set()
    for item in parser.results:
        link = item["link"]
        if link not in seen:
            seen.add(link)
            unique.append(item)
    print(f"[SEARCH FALLBACK] {provider}: HTTP {status}, {len(document)} bytes, "
          f"{len(unique)} result(s) parsed.")
    return unique

def duckduckgo_search_payload(query, timeout=15):
    """Try DDG HTML, DDG Lite, then Bing; never use snippets as eligibility evidence."""
    endpoints = [
        ("ddg-html", "https://html.duckduckgo.com/html/?" + urllib.parse.urlencode({"q": query})),
        ("ddg-lite", "https://lite.duckduckgo.com/lite/?" + urllib.parse.urlencode({"q": query})),
        ("bing", "https://www.bing.com/search?" + urllib.parse.urlencode({"q": query})),
    ]
    failures = []
    for index, (provider, url) in enumerate(endpoints):
        try:
            results = _fetch(provider, url, timeout)
            if results:
                return {"organic_results": results, "provider": provider}
            # Empty/HTTP 202/challenge pages are not valid zero-result searches.
            # Back off before rotating, while keeping the next provider available.
            if index < len(endpoints) - 1:
                delay = min(2 ** index, 4)
                print(f"[SEARCH FALLBACK] {provider} yielded no usable results; rotating after {delay}s.")
                time.sleep(delay)
        except Exception as exc:
            failures.append(f"{provider}:{type(exc).__name__}")
            print(f"[SEARCH FALLBACK] {provider} unavailable ({type(exc).__name__}); rotating.")
            if index < len(endpoints) - 1:
                time.sleep(min(2 ** index, 4))
    detail = ", ".join(failures) if failures else "all responses were challenge/empty"
    print("[SEARCH FALLBACK] All keyless providers exhausted; " + detail + ".")
    return {"organic_results": [], "provider": "none"}
