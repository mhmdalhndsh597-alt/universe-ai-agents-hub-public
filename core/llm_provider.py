"""Small, fail-closed text-generation adapters for optional LLM providers.

Provider SDKs are deliberately imported only when a generation call is made. No
credentials, prompts, or provider exceptions are logged or included in results.
"""

from __future__ import annotations

import json
import math
import os
from typing import Any
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

PROMPT_MAX_CHARS = 20_000
OUTPUT_MAX_TOKENS = 4_096
OUTPUT_MAX_CHARS = 32_000
REQUEST_TIMEOUT_SECONDS = 20
OLLAMA_TIMEOUT_SECONDS = 30

_PROVIDER_CONFIG: dict[str, dict[str, str]] = {
    "openai": {"model": "gpt-4o-mini", "env": "OPENAI_API_KEY"},
    "gemini": {"model": "gemini-2.0-flash", "env": "GOOGLE_API_KEY"},
    "anthropic": {"model": "claude-3-5-haiku-latest", "env": "ANTHROPIC_API_KEY"},
    "ollama": {"model": "llama3.2"},
    "demo": {"model": "demo"},
}
_PROVIDER_ALIASES = {"google": "gemini", "claude": "anthropic"}


def _credential(provider: str) -> str | None:
    """Return a configured secret without ever exposing it to callers."""
    if provider == "gemini":
        for name in ("GOOGLE_API_KEY", "GEMINI_API_KEY"):
            value = os.environ.get(name, "").strip()
            if value:
                return value
        return None
    env_name = _PROVIDER_CONFIG[provider].get("env")
    if env_name is None:
        return None
    return os.environ.get(env_name, "").strip() or None


def _ollama_host() -> str:
    return os.environ.get("OLLAMA_HOST", "http://localhost:11434").strip().rstrip("/")


def get_provider_statuses() -> list[dict[str, Any]]:
    """Report local configuration only; this function never probes the network."""
    statuses: list[dict[str, Any]] = []
    for provider, config in _PROVIDER_CONFIG.items():
        model = config["model"]
        if provider == "demo":
            available, demo, reason = True, True, "Demo mode is always available."
        elif provider == "ollama":
            available, demo = True, False
            reason = "Local endpoint is configurable; reachability is not checked."
        else:
            configured = _credential(provider) is not None
            available, demo = configured, False
            reason = (
                "Credentials configured; SDK availability is checked only when called."
                if configured
                else f"Missing {config['env']} credential."
            )
            if provider == "gemini" and not configured:
                reason = "Missing GOOGLE_API_KEY or GEMINI_API_KEY credential."
        statuses.append(
            {
                "provider": provider,
                "id": provider,
                "available": available,
                "demo": demo,
                "reason": reason,
                "model": model,
            }
        )
    return statuses


def _normalize_provider(provider: str) -> str:
    if not isinstance(provider, str):
        raise ValueError("provider must be a supported provider name")
    normalized = provider.strip().lower()
    normalized = _PROVIDER_ALIASES.get(normalized, normalized)
    if normalized != "auto" and normalized not in _PROVIDER_CONFIG:
        raise ValueError("provider must be auto, openai, gemini, anthropic, ollama, or demo")
    return normalized


def _demo_result(reason: str) -> dict[str, Any]:
    # Keep fallback copy free of caller prompt data and provider exception contents.
    return {
        "provider": "demo",
        "model": _PROVIDER_CONFIG["demo"]["model"],
        "text": f"Demo mode: {reason}",
        "demo": True,
    }


def _validate_request(prompt: str, temperature: float, max_tokens: int) -> tuple[float, int]:
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("prompt must be a non-empty string")
    if len(prompt) > PROMPT_MAX_CHARS:
        raise ValueError(f"prompt must be at most {PROMPT_MAX_CHARS} characters")
    if isinstance(temperature, bool) or not isinstance(temperature, (int, float)):
        raise ValueError("temperature must be a number between 0 and 2")
    temperature_value = float(temperature)
    if not math.isfinite(temperature_value) or not 0 <= temperature_value <= 2:
        raise ValueError("temperature must be a number between 0 and 2")
    if isinstance(max_tokens, bool) or not isinstance(max_tokens, int) or max_tokens < 1:
        raise ValueError("max_tokens must be a positive integer")
    return temperature_value, min(max_tokens, OUTPUT_MAX_TOKENS)


def _bounded_text(value: Any, max_tokens: int) -> str:
    if not isinstance(value, str):
        value = "" if value is None else str(value)
    # Token counts vary by provider; this conservative character bound limits
    # unexpectedly large payloads even when an SDK ignores its token parameter.
    return value[: min(OUTPUT_MAX_CHARS, max_tokens * 16)]


def _generate_openai(prompt: str, model: str, temperature: float, max_tokens: int, key: str) -> str:
    from openai import OpenAI  # type: ignore[import-not-found]

    client = OpenAI(api_key=key, timeout=REQUEST_TIMEOUT_SECONDS)
    response = client.chat.completions.create(
        model=model,
        messages=[{"role": "user", "content": prompt}],
        temperature=temperature,
        max_tokens=max_tokens,
        timeout=REQUEST_TIMEOUT_SECONDS,
    )
    return response.choices[0].message.content or ""


def _generate_gemini(prompt: str, model: str, temperature: float, max_tokens: int, key: str) -> str:
    from google import genai  # type: ignore[import-not-found]

    client = genai.Client(api_key=key, http_options={"timeout": REQUEST_TIMEOUT_SECONDS * 1000})
    response = client.models.generate_content(
        model=model,
        contents=prompt,
        config={"temperature": temperature, "max_output_tokens": max_tokens},
    )
    return response.text or ""


def _generate_anthropic(prompt: str, model: str, temperature: float, max_tokens: int, key: str) -> str:
    from anthropic import Anthropic  # type: ignore[import-not-found]

    client = Anthropic(api_key=key, timeout=REQUEST_TIMEOUT_SECONDS)
    response = client.messages.create(
        model=model,
        max_tokens=max_tokens,
        temperature=temperature,
        messages=[{"role": "user", "content": prompt}],
        timeout=REQUEST_TIMEOUT_SECONDS,
    )
    return "".join(
        block.text for block in response.content if getattr(block, "type", None) == "text"
    )


def _generate_ollama(prompt: str, model: str, temperature: float, max_tokens: int) -> str:
    host = _ollama_host()
    parsed = urlsplit(host)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc or parsed.username or parsed.password:
        raise ValueError("OLLAMA_HOST must be an http(s) URL without embedded credentials")
    endpoint = f"{host}/api/chat"
    payload = json.dumps(
        {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "stream": False,
            "options": {"temperature": temperature, "num_predict": max_tokens},
        }
    ).encode("utf-8")
    request = Request(endpoint, data=payload, headers={"Content-Type": "application/json"}, method="POST")
    with urlopen(request, timeout=OLLAMA_TIMEOUT_SECONDS) as response:
        result = json.loads(response.read(OUTPUT_MAX_CHARS * 4).decode("utf-8"))
    return result.get("message", {}).get("content", "")


def generate_text(
    prompt: str,
    provider: str = "auto",
    model: str | None = None,
    temperature: float = 0.3,
    max_tokens: int = 512,
) -> dict[str, Any]:
    """Generate text or return an explicitly marked demo result.

    In auto mode only credential-configured cloud providers are candidates. An
    unconfigured/local Ollama endpoint is never contacted implicitly.
    """
    temperature_value, token_limit = _validate_request(prompt, temperature, max_tokens)
    selected = _normalize_provider(provider)
    if selected == "auto":
        selected = next(
            (candidate for candidate in ("openai", "gemini", "anthropic") if _credential(candidate)),
            "demo",
        )
        if selected == "demo":
            return _demo_result("no configured cloud provider credentials were found; no request was sent.")

    if selected == "demo":
        return _demo_result("no model provider was called.")

    key: str | None = None
    if selected != "ollama":
        key = _credential(selected)
        if key is None:
            env_name = _PROVIDER_CONFIG[selected].get("env", "GOOGLE_API_KEY or GEMINI_API_KEY")
            return _demo_result(f"{selected} is not configured (missing {env_name}); no request was sent.")

    selected_model = model.strip() if isinstance(model, str) and model.strip() else _PROVIDER_CONFIG[selected]["model"]
    try:
        if selected == "openai":
            text = _generate_openai(prompt, selected_model, temperature_value, token_limit, key or "")
        elif selected == "gemini":
            text = _generate_gemini(prompt, selected_model, temperature_value, token_limit, key or "")
        elif selected == "anthropic":
            text = _generate_anthropic(prompt, selected_model, temperature_value, token_limit, key or "")
        else:
            text = _generate_ollama(prompt, selected_model, temperature_value, token_limit)
    except (ImportError, ModuleNotFoundError):
        return _demo_result(f"{selected} SDK is unavailable; no model output was returned.")
    except Exception:
        # Avoid forwarding exception text: SDK errors can contain request details.
        return _demo_result(f"{selected} generation failed; no model output was returned.")

    return {
        "provider": selected,
        "model": selected_model,
        "text": _bounded_text(text, token_limit),
        "demo": False,
    }
