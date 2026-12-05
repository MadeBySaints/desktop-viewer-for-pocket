"""Thin wrapper around the Google Gemini (Generative Language) API, used for
the "break down this summary" feature. Stdlib-only (urllib), no SDK.
"""
import json
import urllib.request
import urllib.error
import urllib.parse

API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"

BREAKDOWN_PROMPT = """You are helping someone quickly digest a long meeting/conversation summary.

Read the following transcript summary and produce a tight breakdown with these sections:
1. **Key Points** - the most important information, in a few bullets
2. **Decisions / Outcomes** - anything that was decided or concluded, if any
3. **Action Items** - anything that needs follow-up, if any

If a section has nothing relevant, say "None noted" rather than forcing content. Be concise - bullets, not paragraphs.

Summary to break down:
{content}
"""


class GeminiAPIError(RuntimeError):
    def __init__(self, status, message):
        super().__init__(f"HTTP {status}: {message}")
        self.status = status


def check_key(api_key, timeout=15):
    """Cheap validation for Settings: list models rather than spend a
    generation. Returns the number of models the key can see."""
    url = f"{API_BASE}?key={urllib.parse.quote(api_key)}"
    try:
        with urllib.request.urlopen(urllib.request.Request(url), timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        try:
            message = json.loads(raw).get("error", {}).get("message", raw)
        except json.JSONDecodeError:
            message = raw
        raise GeminiAPIError(e.code, message.strip()[:200]) from None
    except urllib.error.URLError as e:
        raise GeminiAPIError(0, str(e.reason)) from None
    models = data.get("models") if isinstance(data, dict) else None
    if not models:
        raise GeminiAPIError(0, "the key is valid but no models are available")
    return len(models)


def breakdown_summary(api_key, model, content, timeout=60):
    prompt = BREAKDOWN_PROMPT.format(content=content)
    url = f"{API_BASE}/{model}:generateContent?key={urllib.parse.quote(api_key)}"
    body = json.dumps({"contents": [{"parts": [{"text": prompt}]}]}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={"content-type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        try:
            msg = json.loads(raw).get("error", {}).get("message", raw)
        except json.JSONDecodeError:
            msg = raw
        raise GeminiAPIError(e.code, msg) from None
    except urllib.error.URLError as e:
        raise GeminiAPIError(0, str(e.reason)) from None

    candidates = data.get("candidates", [])
    if not candidates:
        block_reason = data.get("promptFeedback", {}).get("blockReason")
        if block_reason:
            return f"(response blocked: {block_reason})"
        return "(empty response)"
    parts = candidates[0].get("content", {}).get("parts", [])
    text = "".join(p.get("text", "") for p in parts)
    return text or "(empty response)"
