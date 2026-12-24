import os
import secrets
from datetime import timedelta
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from dotenv import load_dotenv

load_dotenv()

_TRUTHY_VALUES = {"1", "true", "yes", "on"}
_LOCAL_PG_HOSTS = {"localhost", "127.0.0.1", "::1"}
_DEV_EPHEMERAL_SECRET = secrets.token_hex(32)


def _env_flag(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in _TRUTHY_VALUES


def is_vercel_environment() -> bool:
    return bool(os.environ.get("VERCEL")) or _env_flag("VERCEL", False)


def is_production_environment() -> bool:
    if is_vercel_environment():
        return True
    env_name = (
        os.environ.get("APP_ENV")
        or os.environ.get("FLASK_ENV")
        or ""
    ).strip().lower()
    return env_name == "production"


def normalize_database_url(raw_url: str | None) -> str | None:
    """Normalize PostgreSQL URLs for SQLAlchemy 2.x + psycopg v3 and enforce SSL on remote hosts."""
    if not raw_url:
        return None

    url = raw_url.strip()
    if not url:
        return None

    if url.startswith("postgres://"):
        url = "postgresql+psycopg://" + url[len("postgres://"):]
    elif url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url[len("postgresql://"):]

    if url.startswith("postgresql"):
        parts = urlsplit(url)
        query_items = dict(parse_qsl(parts.query, keep_blank_values=True))
        hostname = (parts.hostname or "").lower()
        if hostname and hostname not in _LOCAL_PG_HOSTS and "sslmode" not in query_items:
            query_items["sslmode"] = "require"
            parts = parts._replace(query=urlencode(query_items))
            url = urlunsplit(parts)

    return url


def build_engine_options(database_uri: str | None, *, is_vercel: bool = False) -> dict:
    """Build SQLAlchemy engine options appropriate for SQLite or serverless PostgreSQL."""
    if not database_uri or database_uri.startswith("sqlite"):
        return {}

    options: dict = {
        "pool_pre_ping": True,
        "connect_args": {"connect_timeout": 10},
    }

    use_null_pool = _env_flag("DB_USE_NULL_POOL", default=False)
    if use_null_pool:
        from sqlalchemy.pool import NullPool

        options["poolclass"] = NullPool
    else:
        options["pool_recycle"] = 300
        options["pool_size"] = 2 if is_vercel else 5
        options["max_overflow"] = 2 if is_vercel else 5
        options["pool_timeout"] = 10

    return options


class Config:
    IS_VERCEL = is_vercel_environment()
    IS_PRODUCTION = is_production_environment()

    SECRET_KEY = os.environ.get("SECRET_KEY") or (None if IS_PRODUCTION else _DEV_EPHEMERAL_SECRET)

    _raw_db_url = normalize_database_url(os.environ.get("DATABASE_URL"))
    SQLALCHEMY_DATABASE_URI = _raw_db_url or (None if IS_PRODUCTION else "sqlite:///mindcare.db")
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = build_engine_options(
        SQLALCHEMY_DATABASE_URI, is_vercel=IS_VERCEL
    )

    AUTO_CREATE_DB = _env_flag("AUTO_CREATE_DB", default=not IS_PRODUCTION)

    # Session & request hardening
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = _env_flag("SESSION_COOKIE_SECURE", default=IS_PRODUCTION)
    PERMANENT_SESSION_LIFETIME = timedelta(days=7)
    MAX_CONTENT_LENGTH = 1 * 1024 * 1024  # 1 MB
    CSRF_ENABLED = _env_flag("CSRF_ENABLED", default=True)

    # Groq AI configuration (OpenAI-compatible endpoint)
    GROQ_API_KEY = os.environ.get("GROQ_API_KEY")
    GROQ_BASE_URL = os.environ.get("GROQ_BASE_URL") or "https://api.groq.com/openai/v1"
    GROQ_MODEL = os.environ.get("GROQ_MODEL") or "llama-3.1-8b-instant"
    GROQ_TIMEOUT = float(os.environ.get("GROQ_TIMEOUT") or "25.0")
    GROQ_MAX_RETRIES = int(os.environ.get("GROQ_MAX_RETRIES") or "1")
