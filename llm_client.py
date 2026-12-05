"""Provider-agnostic LLM access for the "break down further" feature.

The app used to talk to Google Gemini only, which meant a Gemini outage (an
HTTP 503 for "high demand") disabled the feature entirely. This module speaks
to whichever provider the user picked in Settings - Google Gemini, OpenAI,
Anthropic Claude, DeepSeek, any OpenAI-compatible server running on this
machine (Ollama, LM Studio, llama.cpp, vLLM), or any other OpenAI-compatible
provider the user brings their own base URL, model and key for - and it is
stdlib only, like the rest of the app.

Every request sends the same strict output rules (`SYSTEM_RULES`) so the
breakdown lands in the Summary tab in the shape the renderer and the stored
records already expect, plus an "effort" instruction that trades length for
detail.
"""
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta"
OPENAI_API_BASE = "https://api.openai.com/v1"
ANTHROPIC_API_BASE = "https://api.anthropic.com/v1"
DEEPSEEK_API_BASE = "https://api.deepseek.com/v1"
DEFAULT_LOCAL_BASE = "http://127.0.0.1:11434/v1"  # Ollama's OpenAI-compatible endpoint

ANTHROPIC_VERSION = "2023-06-01"

# Ordered: the first entry is the default for a fresh install.
PROVIDERS = {
    "gemini": {
        "label": "Google Gemini",
        "kind": "gemini",
        "key_label": "Google Gemini API key",
        "key_hint": "From aistudio.google.com/apikey. Gemini 503s mean the model is overloaded - pick another model below.",
        "models": [
            "gemini-flash-latest",
            "gemini-3.8-flash",
            "gemini-4-neon",
            "gemini-4-argon",
            "gemini-2.5-flash",
            "gemini-2.5-pro",
        ],
        "default_model": "gemini-flash-latest",
        "editable_base": False,
    },
    "openai": {
        "label": "OpenAI (ChatGPT)",
        "kind": "openai",
        "key_label": "OpenAI API key",
        "key_hint": "From platform.openai.com/api-keys.",
        "models": [
            "gpt-6-luna",
            "gpt-6-sol",
            "gpt-6-astra",
            "gpt-6.1-sol",
            "gpt-5.6-luna",
            "gpt-5.5",
        ],
        "default_model": "gpt-6-sol",
        "editable_base": False,
    },
    "anthropic": {
        "label": "Anthropic (Claude)",
        "kind": "anthropic",
        "key_label": "Anthropic API key",
        "key_hint": "From console.anthropic.com -> API keys.",
        "models": [
            "claude-haiku-5-5",
            "claude-sonnet-5-5",
            "claude-opus-5-5",
            "claude-fable-5-1",
            "claude-fable-5-2",
        ],
        "default_model": "claude-sonnet-5-5",
        "editable_base": False,
    },
    "deepseek": {
        "label": "DeepSeek",
        "kind": "openai",
        "key_label": "DeepSeek API key",
        "key_hint": "From platform.deepseek.com -> API keys.",
        "models": ["deepseek-flash", "deepseek-v4-pro", "deepseek-chat", "deepseek-reasoner"],
        "default_model": "deepseek-flash",
        "editable_base": False,
    },
    "local": {
        "label": "Local / own server",
        "kind": "openai",
        "key_label": "API key (only if your server wants one)",
        "key_hint": "Any OpenAI-compatible endpoint: Ollama, LM Studio, llama.cpp, vLLM, or a gateway you run.",
        "models": [],
        "default_model": "",
        "editable_base": True,
        "base_field": "llm_base_url",
        "base_required": False,
        "default_base": DEFAULT_LOCAL_BASE,
        "base_label": "Server address (OpenAI-compatible, usually ending in /v1)",
        "base_hint": (
            "Ollama http://127.0.0.1:11434/v1  -  LM Studio http://127.0.0.1:1234/v1  -  "
            "llama.cpp http://127.0.0.1:8080/v1"
        ),
    },
    "custom": {
        # Bring your own: any hosted (or self-run) OpenAI-compatible API. Some
        # providers only differ by base URL, model name and key, so this covers
        # OpenRouter, Groq, Together, Mistral, xAI, Fireworks, gateways, etc.
        "label": "Other provider (bring your own)",
        "kind": "openai",
        "key_label": "API key (only if that provider needs one)",
        "key_hint": (
            "Any OpenAI-compatible API: OpenRouter, Groq, Together, Mistral, xAI, Fireworks, "
            "a gateway you run, and so on. Enter its base URL below and the model name it expects."
        ),
        "models": [],
        "default_model": "",
        "editable_base": True,
        "base_field": "llm_custom_base_url",
        "base_required": True,
        "default_base": "",
        "base_label": "Provider base URL (usually ending in /v1)",
        "base_hint": (
            "e.g. https://openrouter.ai/api/v1  -  https://api.groq.com/openai/v1  -  "
            "https://api.together.xyz/v1. /chat/completions is appended to this address."
        ),
    },
}

# A base URL whose last path segment already names an API version needs no /v1.
_VERSION_SEGMENT = re.compile(r"v\d+[a-z]*", re.IGNORECASE)

EFFORTS = {
    "quick": {
        "label": "Quick",
        "max_tokens": 800,
        "temperature": 0.2,
        "instruction": "Keep the whole breakdown under 120 words.",
    },
    "balanced": {
        "label": "Balanced",
        "max_tokens": 1500,
        "temperature": 0.3,
        "instruction": "Aim for roughly 200-300 words.",
    },
    "thorough": {
        "label": "Thorough",
        "max_tokens": 3000,
        "temperature": 0.3,
        "instruction": (
            "Aim for roughly 400-600 words; include concrete detail and short quotes "
            "where they make a point clearer."
        ),
    },
}
DEFAULT_EFFORT = "balanced"

# The contract the Summary tab, the markdown renderer and existing stored
# breakdowns all rely on. Sent as the system message on every provider.
SYSTEM_RULES = """You write breakdowns inside a desktop app. These rules are not optional:
1. Reply with the breakdown only - no greeting, no preamble, no closing offer, no code fences.
2. Use exactly these three sections, in this order, each label on its own line in bold:
   **Key Points**
   **Decisions / Outcomes**
   **Action Items**
3. Under each label write "- " bullets, one idea per bullet, at most 7 bullets per section.
4. If a section has nothing real in it, write "None noted" on its own line. Never invent content.
5. Keep names, numbers, dates, amounts and product names exactly as written in the source.
6. Plain language, short sentences. No emoji, no tables, no nested lists, no headings.
7. Write in the same language as the source material."""

TASK = """Break the recording below into the three sections described.

{extra}
Source material:
---
{content}
---
"""

# Statuses that are worth a second try: overloaded, rate limited, gateway.
_RETRY_STATUSES = (429, 500, 502, 503, 504)


class LLMError(RuntimeError):
    """A failure worth showing to the user as-is."""

    def __init__(self, message, status=0, provider=""):
        super().__init__(message)
        self.status = status
        self.provider = provider


# ---------- configuration ----------


def key_field(provider):
    """The config field holding that provider's key."""
    return f"{provider}_api_key"


def provider_spec(provider):
    spec = PROVIDERS.get((provider or "").strip().lower())
    if spec is None:
        raise LLMError(
            f"Unknown AI provider '{provider}'. Pick one in Settings -> AI Breakdown."
        )
    return spec


def normalize_base_url(url, fallback=DEFAULT_LOCAL_BASE):
    """Accept http://localhost:11434, .../v1, .../v4/ or a pasted .../chat/completions
    and return something the OpenAI-compatible endpoints can be appended to."""
    base = (url or "").strip().rstrip("/")
    if not base:
        return fallback
    if base.endswith("/chat/completions"):
        base = base[: -len("/chat/completions")].rstrip("/")
    if not _VERSION_SEGMENT.fullmatch(base.rsplit("/", 1)[-1]):
        base += "/v1"
    return base


def resolve(config):
    """Turn a config dict into everything a request needs, with friendlier
    errors than a raw KeyError. `local` does not require a key."""
    config = config or {}
    provider = (config.get("llm_provider") or "gemini").strip().lower()
    spec = provider_spec(provider)

    model = (config.get("llm_model") or "").strip()
    if not model and provider == "gemini":
        # Older installs stored the Gemini model in its own field.
        model = (config.get("gemini_model") or "").strip()
    model = model or spec["default_model"]

    effort = (config.get("llm_effort") or DEFAULT_EFFORT).strip().lower()
    if effort not in EFFORTS:
        effort = DEFAULT_EFFORT

    api_key = str(config.get(key_field(provider)) or "").strip()
    base_url = ""
    if provider == "deepseek":
        base_url = DEEPSEEK_API_BASE
    elif provider == "openai":
        base_url = OPENAI_API_BASE
    if spec.get("editable_base"):
        base_url = normalize_base_url(
            config.get(spec["base_field"]), fallback=spec.get("default_base", "")
        )
        if spec.get("base_required") and not base_url:
            raise LLMError(
                f"{spec['label']} needs a base URL. Add your provider's API address in "
                "Settings -> AI Breakdown, for example https://openrouter.ai/api/v1."
            )
    if provider in ("local", "custom"):
        if not model:
            raise LLMError(
                f"{spec['label']} needs a model name. Enter the exact one your provider "
                "expects in Settings -> AI Breakdown (Test AI connection lists them)."
            )
    elif not api_key:
        raise LLMError(
            f"{spec['label']} needs an API key. Add one in Settings -> AI Breakdown, "
            "or switch to a provider you have a key for."
        )
    if not model:
        raise LLMError("Choose a model in Settings -> AI Breakdown.")

    return {
        "provider": provider,
        "label": spec["label"],
        "kind": spec["kind"],
        "model": model,
        "api_key": api_key,
        "base_url": base_url,
        "effort": effort,
        "effort_label": EFFORTS[effort]["label"],
    }


def describe(config):
    """Short label for the status bar / dialogs, e.g. 'OpenAI (ChatGPT) - gpt-6-sol'."""
    spec = resolve(config)
    return f"{spec['label']} - {spec['model']}"


# ---------- prompts ----------


def build_prompt(content, effort_key, include_rules=False):
    effort = EFFORTS.get(effort_key) or EFFORTS[DEFAULT_EFFORT]
    extra = effort["instruction"]
    if include_rules:
        # Some local chat templates drop the system message; repeating the
        # contract in the user turn keeps the output shaped the same way.
        extra = f"{SYSTEM_RULES}\n\n{extra}"
    return TASK.format(extra=extra, content=content)


def system_rules():
    return SYSTEM_RULES


# ---------- transport ----------


def _error_message(raw):
    text = (raw or "").strip()
    if not text:
        return "no details from the provider"
    try:
        payload = json.loads(text)
    except ValueError:
        return text[:300]
    if isinstance(payload, dict):
        error = payload.get("error")
        if isinstance(error, dict) and error.get("message"):
            return str(error["message"])[:300]
        if isinstance(error, str):
            return error[:300]
        for field in ("message", "detail"):
            if isinstance(payload.get(field), str):
                return payload[field][:300]
    return text[:300]


def _request_json(url, payload=None, headers=None, timeout=60, provider="", retries=2):
    """GET (payload=None) or POST JSON, retrying transient failures.

    A 503 from a loaded provider is the single most common failure here, so
    retry twice with a short backoff before surfacing it.
    """
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    method = "GET" if data is None else "POST"
    merged_headers = {"content-type": "application/json"}
    merged_headers.update(headers or {})
    last_error = None

    for attempt in range(retries + 1):
        request = urllib.request.Request(url, data=data, method=method, headers=merged_headers)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                raw = response.read().decode("utf-8", errors="replace")
            try:
                return json.loads(raw)
            except ValueError:
                raise LLMError(f"{provider}: the server did not return JSON.", 0, provider) from None
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            message = _error_message(raw)
            status = exc.code
            if status in _RETRY_STATUSES and attempt < retries:
                last_error = LLMError(f"{provider}: {message}", status, provider)
                time.sleep(1.5 * (attempt + 1))
                continue
            raise _friendly_http_error(provider, status, message) from None
        except urllib.error.URLError as exc:
            reason = getattr(exc, "reason", exc)
            raise LLMError(
                f"{provider}: could not reach the server ({reason}). Check your connection "
                "and the address in Settings -> AI Breakdown.",
                0,
                provider,
            ) from None
        except TimeoutError:
            raise LLMError(f"{provider}: the request timed out.", 0, provider) from None

    raise last_error or LLMError(f"{provider}: the request failed.", 0, provider)


def _friendly_http_error(provider, status, message):
    if status in (401, 403):
        return LLMError(
            f"{provider}: the API key was rejected ({status}). {message}", status, provider
        )
    if status == 404:
        return LLMError(
            f"{provider}: model or endpoint not found (404). {message}", status, provider
        )
    if status == 429:
        return LLMError(
            f"{provider}: rate limited or out of quota (429). {message}", status, provider
        )
    if status in (500, 502, 503, 504):
        return LLMError(
            f"{provider} is overloaded right now ({status}). Try again in a moment, or pick a "
            f"different model in Settings -> AI Breakdown. {message}",
            status,
            provider,
        )
    return LLMError(f"{provider}: HTTP {status}: {message}", status, provider)


# ---------- request shapes ----------


def _gemini_payload(model, prompt, effort):
    return {
        "systemInstruction": {"parts": [{"text": SYSTEM_RULES}]},
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": effort["temperature"],
            "maxOutputTokens": effort["max_tokens"],
        },
    }


def _anthropic_payload(model, prompt, effort):
    # No temperature: newer Anthropic API versions reject it outright.
    return {
        "model": model,
        "max_tokens": effort["max_tokens"],
        "system": SYSTEM_RULES,
        "messages": [{"role": "user", "content": prompt}],
    }


def _openai_responses_payload(model, prompt, effort):
    return {
        "model": model,
        "instructions": SYSTEM_RULES,
        "input": prompt,
        "max_output_tokens": effort["max_tokens"],
    }


def _chat_payload(model, prompt, effort, *, temperature=True, token_field="max_tokens"):
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM_RULES},
            {"role": "user", "content": prompt},
        ],
        token_field: effort["max_tokens"],
    }
    if temperature:
        payload["temperature"] = effort["temperature"]
    return payload


def _gemini_text(data):
    candidates = data.get("candidates") or []
    if not candidates:
        blocked = (data.get("promptFeedback") or {}).get("blockReason")
        if blocked:
            raise LLMError(f"Google Gemini blocked the request ({blocked}).")
        return ""
    parts = (candidates[0].get("content") or {}).get("parts") or []
    return "".join(
        part.get("text", "") for part in parts if isinstance(part, dict)
    ).strip()


def _anthropic_text(data):
    blocks = data.get("content") or []
    return "".join(
        block.get("text", "")
        for block in blocks
        if isinstance(block, dict) and block.get("type", "text") == "text"
    ).strip()


def _chat_text(data):
    choices = data.get("choices") or []
    if not choices:
        return ""
    content = (choices[0].get("message") or {}).get("content")
    if isinstance(content, list):
        return "".join(
            part.get("text", "") for part in content if isinstance(part, dict)
        ).strip()
    return (content or "").strip()


def _responses_text(data):
    direct = data.get("output_text")
    if isinstance(direct, str) and direct.strip():
        return direct.strip()
    chunks = []
    for item in data.get("output") or []:
        if not isinstance(item, dict) or item.get("type") != "message":
            continue
        for part in item.get("content") or []:
            if isinstance(part, dict) and isinstance(part.get("text"), str):
                chunks.append(part["text"])
    return "".join(chunks).strip()


# ---------- public entry points ----------


def breakdown_summary(config, content, timeout=120):
    """Ask the configured provider for a breakdown of `content`.

    Raises LLMError with a message that is safe to show the user; never
    returns an empty string.
    """
    spec = resolve(config)
    effort = EFFORTS[spec["effort"]]
    provider = spec["label"]
    prompt = build_prompt(content, spec["effort"], include_rules=spec["provider"] == "local")

    if spec["kind"] == "gemini":
        url = (
            f"{GEMINI_API_BASE}/models/{urllib.parse.quote(spec['model'])}:generateContent"
            f"?key={urllib.parse.quote(spec['api_key'])}"
        )
        data = _request_json(
            url,
            _gemini_payload(spec["model"], prompt, effort),
            timeout=timeout,
            provider=provider,
        )
        text = _gemini_text(data)
    elif spec["kind"] == "anthropic":
        data = _request_json(
            f"{ANTHROPIC_API_BASE}/messages",
            _anthropic_payload(spec["model"], prompt, effort),
            headers={
                "x-api-key": spec["api_key"],
                "anthropic-version": ANTHROPIC_VERSION,
            },
            timeout=timeout,
            provider=provider,
        )
        text = _anthropic_text(data)
    elif spec["provider"] == "openai":
        data = _openai_completion(spec, prompt, effort, timeout)
        text = data
    else:
        base = spec["base_url"] or DEFAULT_LOCAL_BASE
        headers = {}
        if spec["api_key"]:
            headers["authorization"] = f"Bearer {spec['api_key']}"
        data = _request_json(
            f"{base}/chat/completions",
            _chat_payload(spec["model"], prompt, effort),
            headers=headers,
            timeout=timeout,
            provider=provider,
        )
        text = _chat_text(data)

    if not text.strip():
        raise LLMError(
            f"{provider} returned an empty answer. Try again, or pick a different model "
            "in Settings -> AI Breakdown.",
            0,
            provider,
        )
    return text.strip()


def _openai_completion(spec, prompt, effort, timeout):
    """OpenAI gets the Responses API first (what current models are built for),
    falling back to Chat Completions for older keys/models."""
    headers = {"authorization": f"Bearer {spec['api_key']}"}
    try:
        data = _request_json(
            f"{OPENAI_API_BASE}/responses",
            _openai_responses_payload(spec["model"], prompt, effort),
            headers=headers,
            timeout=timeout,
            provider=spec["label"],
            retries=0,
        )
        return _responses_text(data)
    except LLMError as exc:
        if exc.status != 404:
            raise
    data = _request_json(
        f"{OPENAI_API_BASE}/chat/completions",
        _chat_payload(
            spec["model"], prompt, effort, temperature=False, token_field="max_completion_tokens"
        ),
        headers=headers,
        timeout=timeout,
        provider=spec["label"],
    )
    return _chat_text(data)


def list_models(config, timeout=20):
    """Ask the provider which models this key can actually use.

    Returns a list of model ids. Raises LLMError with a readable message.
    """
    spec = resolve(config)
    provider = spec["label"]

    if spec["kind"] == "gemini":
        data = _request_json(
            f"{GEMINI_API_BASE}/models?pageSize=1000&key={urllib.parse.quote(spec['api_key'])}",
            timeout=timeout,
            provider=provider,
            retries=0,
        )
        found = []
        for item in data.get("models") or []:
            if not isinstance(item, dict):
                continue
            methods = item.get("supportedGenerationMethods")
            if isinstance(methods, list) and methods and "generateContent" not in methods:
                continue
            name = str(item.get("name") or "").split("/")[-1]
            if name:
                found.append(name)
        return found

    if spec["kind"] == "anthropic":
        data = _request_json(
            f"{ANTHROPIC_API_BASE}/models?limit=100",
            headers={"x-api-key": spec["api_key"], "anthropic-version": ANTHROPIC_VERSION},
            timeout=timeout,
            provider=provider,
            retries=0,
        )
        return [
            str(item.get("id"))
            for item in data.get("data") or []
            if isinstance(item, dict) and item.get("id")
        ]

    base = spec["base_url"] or DEFAULT_LOCAL_BASE
    headers = {}
    if spec["api_key"]:
        headers["authorization"] = f"Bearer {spec['api_key']}"
    data = _request_json(
        f"{base}/models", headers=headers, timeout=timeout, provider=provider, retries=0
    )
    found = []
    for item in data.get("data") or []:
        if isinstance(item, dict):
            name = item.get("id") or item.get("name")
            if isinstance(name, str) and name:
                found.append(name)
    return found


def check(config, timeout=20):
    """Cheap validation for Settings: list models rather than spend a
    generation. Returns (message, model ids)."""
    spec = resolve(config)
    models = list_models(config, timeout=timeout)
    if not models:
        return f"{spec['label']}: the key works, but no models were listed.", models
    return f"{spec['label']}: connected, {len(models)} model(s) available.", models
