#!/usr/bin/env python3
"""Verify a Vercel preview is the expected public website, not an authentication wall."""
import os
import sys
import urllib.error
import urllib.request

BLOCKED_MARKERS = (
    "log in to vercel",
    "vercel authentication",
    "protected deployment",
    "login – vercel",
    "login - vercel",
    "sign in to vercel",
)


def verify(url):
    if not url.startswith("https://"):
        raise RuntimeError("PREVIEW_URL must be an HTTPS URL.")
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "Ummehiba-Preview-Verification/1.0", "Accept": "text/html"},
    )
    try:
        with urllib.request.urlopen(request, timeout=25) as response:
            status = response.status
            content_type = response.headers.get("Content-Type", "")
            body = response.read(2_000_000).decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            raise RuntimeError(
                f"Vercel Deployment Protection blocked the public preview (HTTP {exc.code}). "
                "Disable Deployment Protection for this preview deployment, then rerun verification."
            ) from exc
        raise RuntimeError(f"Preview request failed with HTTP {exc.code}.") from exc
    except Exception as exc:
        raise RuntimeError(f"Could not fetch preview URL: {type(exc).__name__}: {exc}") from exc

    lowered = body.casefold()
    for marker in BLOCKED_MARKERS:
        if marker in lowered:
            raise RuntimeError(
                f"Vercel login/protection page detected ({marker!r}). "
                "Disable Vercel Deployment Protection for this preview deployment, then rerun verification."
            )
    if status != 200:
        raise RuntimeError(f"Preview returned HTTP {status}, expected HTTP 200.")
    if "text/html" not in content_type.casefold() or not body.strip():
        raise RuntimeError(f"Preview did not return a non-empty HTML document (Content-Type: {content_type}).")

    required = {
        "Ummehiba Enterprises agency/client identity": "ummehiba enterprises",
        "<header> semantic element": "<header",
        "<main> semantic element": "<main",
        "<form> inquiry element": "<form",
    }
    missing = [label for label, marker in required.items() if marker not in lowered]
    if missing:
        raise RuntimeError("Preview is not the expected website; missing: " + ", ".join(missing))
    print("PREVIEW VERIFICATION: PASS")
    print(f"HTTP status: {status}")
    print("Verified: Ummehiba Enterprises, <header>, <main>, <form>; no Vercel protection page.")
    return True


if __name__ == "__main__":
    preview_url = os.getenv("PREVIEW_URL", "").strip()
    if not preview_url:
        print("ERROR: PREVIEW_URL is required.", file=sys.stderr)
        sys.exit(1)
    try:
        verify(preview_url)
    except Exception as error:
        print(f"PREVIEW VERIFICATION: FAIL — {type(error).__name__}: {error}", file=sys.stderr)
        sys.exit(1)
