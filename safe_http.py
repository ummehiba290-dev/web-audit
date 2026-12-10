"""Restrict crawler HTTP requests to public Internet hosts and safe ports."""
import ipaddress
import socket
import urllib.parse
import urllib.request

ALLOWED_SCHEMES = {"http", "https"}
ALLOWED_PORTS = {80, 443}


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


def safe_urlopen(request, timeout=5):
    url = request.full_url if isinstance(request, urllib.request.Request) else str(request)
    validate_public_http_url(url)
    opener = urllib.request.build_opener(PublicInternetRedirectHandler())
    return opener.open(request, timeout=timeout)
