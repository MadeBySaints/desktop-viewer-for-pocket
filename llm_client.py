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


def _gemini_payload(model, prompt, effort, system=SYSTEM_RULES):
    return {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": effort["temperature"],
            "maxOutputTokens": effort["max_tokens"],
        },
    }


def _anthropic_payload(model, prompt, effort, system=SYSTEM_RULES):
    # No temperature: newer Anthropic API versions reject it outright.
    return {
        "model": model,
        "max_tokens": effort["max_tokens"],
        "system": system,
        "messages": [{"role": "user", "content": prompt}],
    }


def _openai_responses_payload(model, prompt, effort, system=SYSTEM_RULES):
    return {
        "model": model,
        "instructions": system,
        "input": prompt,
        "max_output_tokens": effort["max_tokens"],
    }


def _chat_payload(model, prompt, effort, *, temperature=True, token_field="max_tokens", system=SYSTEM_RULES):
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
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


def _empty_answer(provider):
    return LLMError(
        f"{provider} returned an empty answer. Try again, or pick a different model "
        "in Settings -> AI Breakdown.",
        0,
        provider,
    )


def breakdown_summary(config, content, timeout=120, on_delta=None, cancel=None):
    """Ask the configured provider for a breakdown of `content`.

    With `on_delta`, the answer is streamed: each new piece of text is passed
    to the callback as it arrives. Raises LLMError with a message that is safe
    to show the user; never returns an empty string.
    """
    spec = resolve(config)
    effort = EFFORTS[spec["effort"]]
    prompt = build_prompt(content, spec["effort"], include_rules=spec["provider"] == "local")
    text = _complete(
        spec, prompt, SYSTEM_RULES, effort, timeout, on_delta=on_delta, cancel=cancel
    )
    if not text.strip():
        raise _empty_answer(spec["label"])
    return text.strip()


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


# ---------- streaming ----------


class Cancelled(Exception):
    """Raised when the user cancels a stream; not an error worth showing."""


def _extract_text(kind, data):
    if kind == "gemini":
        return _gemini_text(data)
    if kind == "anthropic":
        return _anthropic_text(data)
    if kind == "responses":
        return _responses_text(data)
    return _chat_text(data)


def _stream_delta(kind, data):
    """The text a single server-sent event contributes, if any."""
    if not isinstance(data, dict):
        return ""
    if kind == "gemini":
        return _gemini_text(data)
    if kind == "anthropic":
        if data.get("type") != "content_block_delta":
            return ""
        delta = data.get("delta")
        return delta.get("text") or "" if isinstance(delta, dict) else ""
    if kind == "responses":
        if data.get("type") not in ("response.output_text.delta", "response.text.delta"):
            return ""
        delta = data.get("delta")
        return delta if isinstance(delta, str) else ""
    choices = data.get("choices") or []
    if not choices or not isinstance(choices[0], dict):
        return ""
    delta = choices[0].get("delta")
    content = delta.get("content") if isinstance(delta, dict) else None
    if isinstance(content, list):
        return "".join(part.get("text", "") for part in content if isinstance(part, dict))
    if isinstance(content, str):
        return content
    return choices[0].get("text") or ""


def _stream_request(url, payload, headers, provider, timeout=120, retries=2):
    """Open a streaming POST, retrying only failures that happen before any
    text arrives (once the stream is open a retry would duplicate content)."""
    data = json.dumps(payload).encode("utf-8")
    merged = {"content-type": "application/json", "accept": "text/event-stream"}
    merged.update(headers or {})
    last_error = None
    for attempt in range(retries + 1):
        request = urllib.request.Request(url, data=data, method="POST", headers=merged)
        try:
            return urllib.request.urlopen(request, timeout=timeout)
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            message = _error_message(raw)
            if exc.code in _RETRY_STATUSES and attempt < retries:
                last_error = _friendly_http_error(provider, exc.code, message)
                time.sleep(1.5 * (attempt + 1))
                continue
            raise _friendly_http_error(provider, exc.code, message) from None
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


def _stream_text(response, kind, provider, on_delta, cancel):
    """Read server-sent events, calling `on_delta(piece)` as text arrives.

    Some OpenAI-compatible servers ignore `stream` and answer with one JSON
    document; that shape is accepted too rather than reported as an empty
    answer.
    """
    if cancel is not None and cancel.is_set():
        raise Cancelled()
    content_type = ""
    headers = getattr(response, "headers", None)
    if headers is not None:
        try:
            content_type = headers.get_content_type()
        except AttributeError:
            content_type = ""
    if content_type and "event-stream" not in content_type:
        raw = response.read().decode("utf-8", errors="replace")
        try:
            data = json.loads(raw)
        except ValueError:
            raise LLMError(f"{provider}: the server did not return JSON.", 0, provider) from None
        text = _extract_text(kind, data)
        if text:
            on_delta(text)
        return text

    pieces = []
    for raw in response:
        if cancel is not None and cancel.is_set():
            raise Cancelled()
        line = raw.decode("utf-8", errors="replace").strip()
        if not line.startswith("data:"):
            continue
        body = line[5:].strip()
        if body == "[DONE]":
            break
        try:
            data = json.loads(body)
        except ValueError:
            continue
        if isinstance(data, dict) and data.get("error"):
            raise LLMError(
                f"{provider}: the provider reported an error: {_error_message(body)}",
                0,
                provider,
            )
        piece = _stream_delta(kind, data)
        if piece:
            pieces.append(piece)
            on_delta(piece)
    return "".join(pieces)


# ---------- shared request shapes ----------


def _complete(spec, prompt, system, effort, timeout, on_delta=None, cancel=None):
    """Run one completion on whichever provider `spec` names.

    Without `on_delta` this is a normal request. With it, every provider's
    streaming dialect is used and each text delta is passed through.
    """
    streaming = on_delta is not None
    provider = spec["label"]

    if spec["kind"] == "gemini":
        action = "streamGenerateContent?alt=sse" if streaming else "generateContent"
        url = (
            f"{GEMINI_API_BASE}/models/{urllib.parse.quote(spec['model'])}:{action}"
            f"{'&' if streaming else '?'}key={urllib.parse.quote(spec['api_key'])}"
        )
        payload = _gemini_payload(spec["model"], prompt, effort, system)
        if streaming:
            with _stream_request(url, payload, {}, provider, timeout) as response:
                return _stream_text(response, "gemini", provider, on_delta, cancel)
        return _gemini_text(_request_json(url, payload, timeout=timeout, provider=provider))

    if spec["kind"] == "anthropic":
        headers = {"x-api-key": spec["api_key"], "anthropic-version": ANTHROPIC_VERSION}
        payload = _anthropic_payload(spec["model"], prompt, effort, system)
        if streaming:
            payload["stream"] = True
            with _stream_request(
                f"{ANTHROPIC_API_BASE}/messages", payload, headers, provider, timeout
            ) as response:
                return _stream_text(response, "anthropic", provider, on_delta, cancel)
        return _anthropic_text(
            _request_json(
                f"{ANTHROPIC_API_BASE}/messages",
                payload,
                headers=headers,
                timeout=timeout,
                provider=provider,
            )
        )

    if spec["provider"] == "openai":
        headers = {"authorization": f"Bearer {spec['api_key']}"}
        responses = _openai_responses_payload(spec["model"], prompt, effort, system)
        if streaming:
            responses["stream"] = True
            try:
                response = _stream_request(
                    f"{OPENAI_API_BASE}/responses", responses, headers, provider, timeout, retries=0
                )
            except LLMError as exc:
                if exc.status != 404:
                    raise
            else:
                with response:
                    return _stream_text(response, "responses", provider, on_delta, cancel)
        else:
            try:
                return _responses_text(
                    _request_json(
                        f"{OPENAI_API_BASE}/responses",
                        responses,
                        headers=headers,
                        timeout=timeout,
                        provider=provider,
                        retries=0,
                    )
                )
            except LLMError as exc:
                if exc.status != 404:
                    raise
        chat = _chat_payload(
            spec["model"],
            prompt,
            effort,
            temperature=False,
            token_field="max_completion_tokens",
            system=system,
        )
        if streaming:
            chat["stream"] = True
            with _stream_request(
                f"{OPENAI_API_BASE}/chat/completions", chat, headers, provider, timeout
            ) as response:
                return _stream_text(response, "chat", provider, on_delta, cancel)
        return _chat_text(
            _request_json(
                f"{OPENAI_API_BASE}/chat/completions",
                chat,
                headers=headers,
                timeout=timeout,
                provider=provider,
            )
        )

    base = spec["base_url"] or DEFAULT_LOCAL_BASE
    headers = {}
    if spec["api_key"]:
        headers["authorization"] = f"Bearer {spec['api_key']}"
    payload = _chat_payload(spec["model"], prompt, effort, system=system)
    if streaming:
        payload["stream"] = True
        with _stream_request(
            f"{base}/chat/completions", payload, headers, provider, timeout
        ) as response:
            return _stream_text(response, "chat", provider, on_delta, cancel)
    return _chat_text(
        _request_json(
            f"{base}/chat/completions",
            payload,
            headers=headers,
            timeout=timeout,
            provider=provider,
        )
    )


# ---------- ask your library ----------

# Answering a question is a different job from writing a breakdown: shorter
# budget, lower temperature, and the citation rules from ask.ASK_SYSTEM.
ASK_EFFORT = {"max_tokens": 1200, "temperature": 0.2}


def ask_library(config, question, passages, timeout=120, on_delta=None, cancel=None):
    """Answer a question from ranked passages, citing them by number."""
    import ask

    spec = resolve(config)
    chosen = ask.select_passages(passages)
    if not chosen:
        raise LLMError(
            "Nothing in your library matched that question. Try different words, or open a "
            "recording first so it gets indexed.",
            0,
            spec["label"],
        )
    prompt = ask.build_prompt(question, chosen)
    if spec["provider"] == "local":
        # Some local chat templates drop the system message, so the rules go in
        # the user turn as well (same reason the breakdown prompt does it).
        prompt = f"{ask.ASK_SYSTEM}\n\n{prompt}"
    text = _complete(
        spec, prompt, ask.ASK_SYSTEM, ASK_EFFORT, timeout, on_delta=on_delta, cancel=cancel
    )
    if not text.strip():
        raise _empty_answer(spec["label"])
    return text.strip(), chosen


# ---------- long transcripts ----------

CHUNK_RULES = """You condense one part of a longer recording transcript. These rules are not optional:
1. Reply with plain bullets only - no preamble, no headings, no closing remark.
2. Keep concrete facts: names, numbers, dates, amounts, decisions and action items, exactly as written.
3. At most 8 bullets, at most 150 words. Never invent content that is not in the part.
4. Write in the same language as the transcript."""

CHUNK_TASK = """Condense part {index} of {total} of a recording transcript.

Transcript part:
---
{content}
---
"""

CHUNK_EFFORT = {"max_tokens": 700, "temperature": 0.2}


def summarize_chunk(config, chunk, index=1, total=1, timeout=90):
    """Map step for a long recording: condense one transcript part.

    The result is fed to the normal breakdown prompt together with the other
    parts, so the final answer keeps the three-section shape the app expects.
    """
    spec = resolve(config)
    prompt = CHUNK_TASK.format(index=index, total=total, content=chunk)
    if spec["provider"] == "local":
        prompt = f"{CHUNK_RULES}\n\n{prompt}"
    text = _complete(spec, prompt, CHUNK_RULES, CHUNK_EFFORT, timeout)
    if not text.strip():
        raise _empty_answer(spec["label"])
    return text.strip()
