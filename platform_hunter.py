"""Discover publicly indexed freelance buying signals without logging into platforms."""
import html
import json
import os
import re
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Dict, List, Tuple

from safe_http import safe_urlopen


SEARCH_ENDPOINT = "https://serpapi.com/search.json"
EMAIL_PATTERN = re.compile(r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}", re.I)
PHONE_PATTERN = re.compile(r"(?<!\w)\+?\d[\d\s().-]{7,}\d(?!\w)")
PLATFORM_QUERIES = [
    ("Upwork", "upwork.com", "upwork_jobs", "website development"),
    ("Freelancer", "freelancer.com", "google", 'inurl:freelancer.com/projects ("website development" OR "web application" OR "AI chatbot")'),
    ("LinkedIn", "linkedin.com", "google", 'inurl:linkedin.com/posts ("looking for" OR "hiring") ("web developer" OR "software agency" OR "AI automation")'),
    ("Reddit", "reddit.com", "google", 'inurl:reddit.com/r/forhire ("web developer" OR "website" OR "automation")'),
    ("PeoplePerHour", "peopleperhour.com", "google", 'inurl:peopleperhour.com/freelance-jobs ("web development" OR "website" OR "automation")'),
    ("Guru", "guru.com", "google", 'inurl:guru.com/d/jobs ("web development" OR "software development" OR "automation")'),
    ("Contra", "contra.com", "google", 'inurl:contra.com ("hiring" OR "looking for") ("web developer" OR "designer" OR "automation")'),
    ("X", "x.com", "google", 'inurl:x.com/status ("looking for" OR "hiring") ("web developer" OR "website" OR "automation")'),
]


def _clean_text(value: str, limit: int) -> str:
    value = html.unescape(re.sub(r"<[^>]*>", " ", str(value or "")))
    value = EMAIL_PATTERN.sub("[email redacted]", value)
    value = PHONE_PATTERN.sub("[phone redacted]", value)
    return " ".join(value.split())[:limit]


def _canonical_platform_url(raw_url: str, allowed_domain: str) -> str:
    try:
        parsed = urllib.parse.urlsplit(raw_url)
        host = (parsed.hostname or "").lower().rstrip(".")
        if parsed.scheme not in ("http", "https"):
            return ""
        if host != allowed_domain and not host.endswith("." + allowed_domain):
            return ""
        if parsed.username or parsed.password:
            return ""
        path = parsed.path.rstrip("/") or "/"
        return urllib.parse.urlunsplit(("https", host, path, "", ""))
    except Exception:
        return ""


def discover_platform_opportunities(cursor: int = 0, limit: int = 5) -> Tuple[List[Dict[str, str]], int]:
    """Return only public search-result signals; never scrape login-only pages or apply to jobs."""
    api_key = os.getenv("SERPAPI_API_KEY", "").strip()
    next_cursor = (int(cursor or 0) + 1) % len(PLATFORM_QUERIES)
    if not api_key:
        print("[PLATFORM HUNTER] SERPAPI_API_KEY missing; platform opportunity search paused.")
        return [], next_cursor

    platform, allowed_domain, engine, query = PLATFORM_QUERIES[int(cursor or 0) % len(PLATFORM_QUERIES)]
    params_dict = {
        "engine": engine,
        "q": query,
        "api_key": api_key,
        "num": 10,
    }
    if engine == "upwork_jobs":
        params_dict["sort_by"] = "newest"
        params_dict["category_id"] = "531770282580668418"
        params_dict["subcategory_id"] = "531770282584862733"
    else:
        params_dict["tbs"] = "qdr:m"
    params = urllib.parse.urlencode(params_dict)
    request = urllib.request.Request(
        f"{SEARCH_ENDPOINT}?{params}",
        headers={"User-Agent": "UmmehibaPublicOpportunityResearch/1.0"},
    )
    try:
        with safe_urlopen(request, timeout=15) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except Exception as exc:
        print(f"[PLATFORM HUNTER ERROR] {platform} search failed ({type(exc).__name__}); credentials and provider details redacted.")
        return [], next_cursor

    results = []
    seen = set()
    for item in payload.get("organic_results", []):
        url = _canonical_platform_url(item.get("link", ""), allowed_domain)
        title = _clean_text(item.get("title", ""), 180)
        snippet = _clean_text(item.get("snippet") or item.get("description", ""), 320)
        posted_at = _clean_text(item.get("posted_at", ""), 60)
        budget = item.get("budget")
        if isinstance(item.get("hourly_budget"), dict):
            hourly = item.get("hourly_budget", {})
            if hourly.get("min") is not None or hourly.get("max") is not None:
                budget = "$" + str(hourly.get("min", "?")) + "–$" + str(hourly.get("max", "?")) + "/hr"
        elif budget is not None:
            budget = str(budget).strip()
            if not budget.startswith("$"):
                budget = "$" + budget
            if "fixed" not in budget.lower():
                budget += " fixed"
        budget_text = _clean_text(budget if budget is not None else "", 60)
        job_type = _clean_text(item.get("job_type", ""), 40)
        if platform == "Upwork" and posted_at:
            try:
                posted_datetime = datetime.fromisoformat(posted_at.replace("Z", "+00:00"))
                if (datetime.now(timezone.utc) - posted_datetime).days > 14:
                    continue
            except (ValueError, TypeError):
                continue
        if not url or url in seen or not title:
            continue
        seen.add(url)
        results.append({
            "platform": platform,
            "title": title,
            "url": url,
            "snippet": snippet,
            "posted_at": posted_at,
            "budget": budget_text,
            "job_type": job_type,
            "discovered_at": datetime.now(timezone.utc).isoformat(),
            "status": "REVIEW_REQUIRED",
        })
        if len(results) >= max(1, min(int(limit), 5)):
            break
    print(f"[PLATFORM HUNTER] {platform}: {len(results)} public opportunity signals found.")
    return results, next_cursor
