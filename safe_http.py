"""Restrict crawler HTTP requests to public Internet hosts and retry transient throttling safely."""
import ipaddress
import socket
import time
import urllib.error
import urllib.parse
import urllib.request

ALLOWED_SCHEMES = {"http", "https"}
ALLOWED_PORTS = {80, 443}
RETRYABLE_HTTP = {429, 500, 502, 503, 504}
MAX_RETRIES = 4
MAX_RETRY_AFTER = 30


def validate_public_http_url(url: str) -> str:
    parsed = urllib.parse.urlsplit(url)
    scheme = parsed.scheme.lower()
    if scheme not in ALLOWED_SCHEMES:
        raise ValueError("Unsupported URL scheme")
    if parsed.username or parsed.password:
        raise ValueError("Credentials in URLs are not allowed")
    host = (parsed.hostname or "").rstrip(".").lower()
    if not host or host == "localhost" or host.endswith(".localhost") or host.endswith(".local"):
        raise ValueError("Local hostnames are not allowed")
    try:
        port = parsed.port or (443 if scheme == "https" else 80)
    except ValueError as exc:
        raise ValueError("Invalid URL port") from exc
    if port not in ALLOWED_PORTS:
        raise ValueError("Non-standard ports are not allowed")
    try:
        addresses = [ipaddress.ip_address(host)]
    except ValueError:
        try:
            infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise ValueError("Host DNS lookup failed") from exc
        addresses = []
        for info in infos:
            try:
                addresses.append(ipaddress.ip_address(info[4][0]))
            except ValueError:
                continue
    if not addresses or any(not address.is_global for address in addresses):
        raise ValueError("Host does not resolve exclusively to public IP addresses")
    return url


class PublicInternetRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        validate_public_http_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _retry_delay(error: urllib.error.HTTPError, attempt: int) -> float:
    retry_after = error.headers.get("Retry-After") if error.headers else None
    if retry_after:
        try:
            return min(MAX_RETRY_AFTER, max(0.0, float(retry_after)))
        except (TypeError, ValueError):
            pass
    return min(MAX_RETRY_AFTER, 2 ** attempt)


def safe_urlopen(request, timeout=5):
    """Open public HTTP(S) URLs; honor 429 Retry-After and back off on transient 5xx."""
    url = request.full_url if isinstance(request, urllib.request.Request) else str(request)
    validate_public_http_url(url)
    for attempt in range(MAX_RETRIES + 1):
        opener = urllib.request.build_opener(PublicInternetRedirectHandler())
        try:
            return opener.open(request, timeout=timeout)
        except urllib.error.HTTPError as exc:
            if exc.code not in RETRYABLE_HTTP or attempt >= MAX_RETRIES:
                raise
            delay = _retry_delay(exc, attempt)
            exc.close()
            print(f"[HTTP RETRY] HTTP {exc.code}; retry {attempt + 1}/{MAX_RETRIES} in {delay:.1f}s.")
            time.sleep(delay)
    raise RuntimeError("HTTP retry loop exhausted unexpectedly")
