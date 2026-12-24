import hmac
import secrets

from flask import current_app, jsonify, request, session

CSRF_SESSION_KEY = "_csrf_token"
CSRF_FORM_FIELD = "csrf_token"
CSRF_HEADER_NAME = "X-CSRFToken"
_SAFE_METHODS = {"GET", "HEAD", "OPTIONS", "TRACE"}


def get_csrf_token() -> str:
    """Return the session-bound CSRF token, generating one if absent."""
    token = session.get(CSRF_SESSION_KEY)
    if not token or not isinstance(token, str):
        token = secrets.token_urlsafe(32)
        session[CSRF_SESSION_KEY] = token
    return token


def _extract_submitted_token() -> str | None:
    header_token = request.headers.get(CSRF_HEADER_NAME)
    if header_token:
        return header_token

    if request.form:
        form_token = request.form.get(CSRF_FORM_FIELD)
        if form_token:
            return form_token

    return None


def validate_csrf() -> None:
    """Flask before_request hook enforcing CSRF validation on state-changing requests."""
    if not current_app.config.get("CSRF_ENABLED", True):
        return None
    if request.method in _SAFE_METHODS:
        return None

    expected = session.get(CSRF_SESSION_KEY)
    submitted = _extract_submitted_token()

    if (
        not expected
        or not submitted
        or not isinstance(expected, str)
        or not isinstance(submitted, str)
        or not hmac.compare_digest(expected, submitted)
    ):
        if request.path.startswith("/api/"):
            return jsonify({"error": "Invalid or missing CSRF token."}), 403
        return "Invalid or missing CSRF token. Please refresh the page and try again.", 403

    return None


def init_csrf(app) -> None:
    """Register CSRF template global and request validation hook on the Flask app."""
    app.jinja_env.globals["csrf_token"] = get_csrf_token
    app.before_request(validate_csrf)
