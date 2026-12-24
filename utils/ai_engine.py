import logging
import os
import threading

from flask import current_app, has_app_context
from openai import APIConnectionError, APIStatusError, APITimeoutError, OpenAI

logger = logging.getLogger(__name__)

DEFAULT_GROQ_BASE_URL = "https://api.groq.com/openai/v1"
DEFAULT_GROQ_MODEL = "llama-3.1-8b-instant"
DEFAULT_GROQ_TIMEOUT = 25.0
DEFAULT_GROQ_MAX_RETRIES = 1

SYSTEM_MESSAGE = (
    "You are a calm, empathetic mental health support assistant. "
    "You are non-judgmental, supportive, and avoid giving medical diagnoses. "
    "Your tone should be light, soft, calming, and premium. Help the user feel better or just listen."
)

_client_lock = threading.Lock()
_cached_client_key: tuple[str, str, float, int] | None = None
_cached_client: OpenAI | None = None


def _get_setting(name: str, default):
    if has_app_context():
        value = current_app.config.get(name)
        if value not in (None, ""):
            return value
    env_value = os.environ.get(name)
    if env_value not in (None, ""):
        return env_value
    return default


def _get_client(api_key: str, base_url: str, timeout: float, max_retries: int) -> OpenAI:
    global _cached_client_key, _cached_client

    client_key = (api_key, base_url, timeout, max_retries)
    with _client_lock:
        if _cached_client is None or _cached_client_key != client_key:
            _cached_client = OpenAI(
                api_key=api_key,
                base_url=base_url,
                timeout=timeout,
                max_retries=max_retries,
            )
            _cached_client_key = client_key
        return _cached_client


def reset_client_cache() -> None:
    """Reset the cached OpenAI/Groq client (useful in automated tests)."""
    global _cached_client_key, _cached_client
    with _client_lock:
        _cached_client_key = None
        _cached_client = None


def generate_chat_reply(prompt: str) -> tuple[str, int]:
    """Call Groq's OpenAI-compatible chat completions API.

    Returns a tuple of (message_text, http_status_code).
    """
    api_key = _get_setting("GROQ_API_KEY", None)
    if not api_key:
        logger.warning("GROQ_API_KEY is not configured.")
        return (
            "The AI assistant is temporarily unavailable because it is not configured.",
            503,
        )

    base_url = str(_get_setting("GROQ_BASE_URL", DEFAULT_GROQ_BASE_URL))
    model = str(_get_setting("GROQ_MODEL", DEFAULT_GROQ_MODEL))
    timeout = float(_get_setting("GROQ_TIMEOUT", DEFAULT_GROQ_TIMEOUT))
    max_retries = int(_get_setting("GROQ_MAX_RETRIES", DEFAULT_GROQ_MAX_RETRIES))

    try:
        client = _get_client(api_key, base_url, timeout, max_retries)
        response = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": SYSTEM_MESSAGE},
                {"role": "user", "content": prompt},
            ],
        )
        content = response.choices[0].message.content if response.choices else None
        if not content:
            logger.error("Groq API returned an empty completion.")
            return ("I couldn't generate a response right now. Please try again.", 502)
        return (content, 200)
    except APITimeoutError:
        logger.warning("Groq API request timed out after %.1fs.", timeout)
        return (
            "The AI assistant took too long to respond. Please try again in a moment.",
            504,
        )
    except (APIConnectionError, APIStatusError) as exc:
        status = getattr(exc, "status_code", None)
        logger.error("Groq API error (%s, status=%s).", type(exc).__name__, status)
        return (
            "I'm having trouble reaching the AI service right now. Please try again shortly.",
            502,
        )
    except Exception as exc:
        logger.exception("Unexpected error during Groq API call (%s).", type(exc).__name__)
        return (
            "Sorry, something went wrong while generating a response. Please try again.",
            502,
        )


def get_openai_response(prompt: str) -> str:
    """Backward-compatible wrapper returning only the reply text."""
    reply, _status = generate_chat_reply(prompt)
    return reply
