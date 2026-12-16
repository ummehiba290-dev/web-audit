"""Gemini generateContent gateway with strict JSON output and useful failures."""
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

TRANSIENT_HTTP_ERRORS = {500, 502, 504}
RETRY_DELAYS_SECONDS = (1, 2)
DEFAULT_MODEL = "gemini-3.8-flash"
# Keep a short, ordered compatibility chain; operators may override it explicitly.
DEFAULT_FALLBACK_MODELS = ("gemini-3.5-flash-lite", "gemini-3.1-flash-lite")


def _extract_text(data):
    for candidate in data.get("candidates", []):
        if not isinstance(candidate, dict):
            continue
        content = candidate.get("content", {})
        parts = content.get("parts", []) if isinstance(content, dict) else []
        for part in parts:
            if isinstance(part, dict) and isinstance(part.get("text"), str) and part["text"].strip():
                return part["text"].strip()
    return None


def _request_model(api_key, model, system_prompt, prompt, request_timeout):
    model_path = urllib.parse.quote(model, safe="-._")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_path}:generateContent"
    payload = {
        "system_instruction": {"parts": [{"text": system_prompt[:12000]}]},
        "contents": [{"role": "user", "parts": [{"text": prompt[:24000]}]}],
        "generationConfig": {
            "temperature": 0.2,
            "maxOutputTokens": 8192,
            "responseMimeType": "application/json",
            "responseSchema": {
                "type": "OBJECT",
                "properties": {
                    "subject": {"type": "STRING"},
                    "body": {"type": "STRING"},
                    "tier": {"type": "STRING"},
                },
                "required": ["subject", "body", "tier"],
                "propertyOrdering": ["subject", "body", "tier"],
            },
        },
    }
    request = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "x-goog-api-key": api_key,
                 "User-Agent": "Ummehiba-Agency-AI/1.0"}, method="POST",
    )
    with urllib.request.urlopen(request, timeout=request_timeout) as response:
        data = json.loads(response.read().decode("utf-8"))
    result = _extract_text(data)
    if not result:
        raise RuntimeError(f"Gemini model {model} returned HTTP success but no candidate text.")
    return result


def generate_text(prompt, timeout=90, system_prompt=None):
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        if system_prompt:
            raise RuntimeError("GEMINI_API_KEY is missing.")
        return None
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("Gemini user prompt is empty.")
    if not isinstance(system_prompt, str) or not system_prompt.strip():
        raise ValueError("A strict JSON system prompt is required.")

    primary = os.getenv("GEMINI_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL
    configured = os.getenv("GEMINI_FALLBACK_MODELS", "").strip()
    fallbacks = [item.strip() for item in configured.split(",") if item.strip()] if configured else list(DEFAULT_FALLBACK_MODELS)
    models = list(dict.fromkeys([primary] + fallbacks))
    # Bound each provider attempt even if a caller accidentally supplies a very large timeout.
    request_timeout = max(1, min(float(timeout), 20.0))
    failures = []

    for model_index, model in enumerate(models):
        for attempt in range(len(RETRY_DELAYS_SECONDS) + 1):
            try:
                result = _request_model(api_key, model, system_prompt, prompt, request_timeout)
                # Validate the structured contract here so malformed output advances to
                # the next model instead of being rejected only after the gateway returns.
                try:
                    parsed = json.loads(result)
                    if not isinstance(parsed, dict) or any(
                        not isinstance(parsed.get(key), str) or not parsed.get(key, "").strip()
                        for key in ("subject", "body", "tier")
                    ):
                        raise ValueError("JSON must contain non-empty string subject, body, and tier fields")
                except (ValueError, TypeError) as exc:
                    failures.append(f"model {model}: response validation failed: {exc}")
                    print(f"[AI GATEWAY] Model {model} returned invalid structured JSON; trying fallback.")
                    break
                if model_index:
                    print(f"[AI GATEWAY] Backup model succeeded: {model}.")
                return result
            except urllib.error.HTTPError as exc:
                response_body = ""
                try:
                    response_body = exc.read().decode("utf-8", errors="replace")[:1200]
                except Exception:
                    pass
                detail = f"{type(exc).__name__}: HTTP {exc.code} for model {model}"
                if response_body:
                    try:
                        parsed = json.loads(response_body)
                        message = parsed.get("error", {}).get("message")
                        if message:
                            detail += f" — {message}"
                    except (ValueError, AttributeError):
                        detail += f" — {response_body}"
                failures.append(detail)
                # Quota, overload and unknown-model responses should not burn the
                # cycle on retries: move immediately to the next configured model.
                if exc.code in (404, 429, 503) and model_index + 1 < len(models):
                    print(f"[AI GATEWAY] Model {model} unavailable (HTTP {exc.code}); switching immediately to fallback.")
                    break
                if exc.code in TRANSIENT_HTTP_ERRORS and attempt < len(RETRY_DELAYS_SECONDS):
                    delay = RETRY_DELAYS_SECONDS[attempt]
                    print(f"[AI GATEWAY] Temporary HTTP {exc.code}; retry {attempt + 1} in {delay}s.")
                    time.sleep(delay)
                    continue
                if exc.code in (404, 429, 500, 502, 503, 504) and model_index + 1 < len(models):
                    print(f"[AI GATEWAY] Model {model} unavailable (HTTP {exc.code}); trying configured fallback.")
                    break
                raise RuntimeError(detail) from exc
            except (TimeoutError, urllib.error.URLError, OSError) as exc:
                detail = f"{type(exc).__name__}: {exc}"
                failures.append(f"model {model}: {detail}")
                if attempt < len(RETRY_DELAYS_SECONDS):
                    delay = RETRY_DELAYS_SECONDS[attempt]
                    print(f"[AI GATEWAY] Temporary network failure for {model}; retry {attempt + 1} in {delay}s.")
                    time.sleep(delay)
                    continue
                if model_index + 1 < len(models):
                    print(f"[AI GATEWAY] Network failure for {model}; trying configured fallback.")
                    break
                raise RuntimeError(f"All Gemini models failed. {'; '.join(failures)}") from exc
            except (ValueError, TypeError) as exc:
                failures.append(f"model {model}: response parsing failed: {type(exc).__name__}: {exc}")
                if model_index + 1 < len(models):
                    print(f"[AI GATEWAY] Invalid response from {model}; trying configured fallback.")
                    break
                raise RuntimeError(f"Gemini response parsing failed for {model}: {type(exc).__name__}: {exc}") from exc

    raise RuntimeError(f"All configured Gemini models failed. {'; '.join(failures)}")
