import os

from flask import Flask, jsonify, render_template, request
from werkzeug.middleware.proxy_fix import ProxyFix

from config import Config
from models.db import db
from routes.auth import auth_bp
from routes.chatbot import chatbot_bp
from routes.journal import journal_bp
from routes.mood import mood_bp
from utils.csrf import init_csrf


def _validate_runtime_config(app: Flask) -> None:
    if app.config.get("IS_PRODUCTION"):
        if not app.config.get("SECRET_KEY"):
            raise RuntimeError(
                "SECRET_KEY environment variable is required in production."
            )
        if not app.config.get("SQLALCHEMY_DATABASE_URI"):
            raise RuntimeError(
                "DATABASE_URL environment variable is required in production "
                "(SQLite is not permitted on Vercel/production)."
            )


def _register_error_handlers(app: Flask) -> None:
    def _is_api_request() -> bool:
        return request.path.startswith("/api/")

    @app.errorhandler(400)
    def bad_request(_err):
        if _is_api_request():
            return jsonify({"error": "Bad request."}), 400
        return "Bad request.", 400

    @app.errorhandler(403)
    def forbidden(_err):
        if _is_api_request():
            return jsonify({"error": "Forbidden."}), 403
        return "Forbidden.", 403

    @app.errorhandler(404)
    def not_found(_err):
        if _is_api_request():
            return jsonify({"error": "Not found."}), 404
        return "Page not found.", 404

    @app.errorhandler(405)
    def method_not_allowed(_err):
        if _is_api_request():
            return jsonify({"error": "Method not allowed."}), 405
        return "Method not allowed.", 405

    @app.errorhandler(413)
    def payload_too_large(_err):
        if _is_api_request():
            return jsonify({"error": "Request payload is too large."}), 413
        return "Request payload is too large.", 413

    @app.errorhandler(500)
    def internal_server_error(_err):
        db.session.rollback()
        if _is_api_request():
            return jsonify({"error": "Internal server error."}), 500
        return "An unexpected error occurred. Please try again later.", 500


def _register_security_headers(app: Flask) -> None:
    @app.after_request
    def apply_security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault(
            "Referrer-Policy", "strict-origin-when-cross-origin"
        )
        if request.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        return response


def _register_cli_commands(app: Flask) -> None:
    @app.cli.command("init-db")
    def init_db_command():
        """Create database tables on the configured database URI."""
        db.create_all()
        print("Database tables initialized successfully.")


def create_app(config_class=Config) -> Flask:
    app = Flask(__name__)
    app.config.from_object(config_class)

    _validate_runtime_config(app)

    if app.config.get("IS_PRODUCTION"):
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    db.init_app(app)
    init_csrf(app)

    # Register blueprints
    app.register_blueprint(auth_bp)
    app.register_blueprint(mood_bp)
    app.register_blueprint(journal_bp)
    app.register_blueprint(chatbot_bp)

    _register_error_handlers(app)
    _register_security_headers(app)
    _register_cli_commands(app)

    @app.route("/")
    def index():
        return render_template("index.html")

    @app.route("/breathing")
    def breathing():
        return render_template("breathing.html")

    @app.route("/api/health")
    def health_check():
        return jsonify({"status": "ok"}), 200

    # Keep automatic table creation only for local/non-production environments
    # (or when explicitly opted in via AUTO_CREATE_DB=true).
    if app.config.get("AUTO_CREATE_DB", False):
        with app.app_context():
            db.create_all()

    return app


app = create_app()

if __name__ == "__main__":
    debug_enabled = os.environ.get("FLASK_DEBUG", "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    port = int(os.environ.get("PORT", "5000"))
    app.run(debug=debug_enabled, host="127.0.0.1", port=port)
