import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

# Ensure importing app.py never opens instance/mindcare.db
os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
os.environ.setdefault("SECRET_KEY", "test-secret-key-for-unit-tests")
os.environ.setdefault("AUTO_CREATE_DB", "false")

import httpx2
from openai import APIConnectionError, APIStatusError, APITimeoutError
from sqlalchemy.pool import NullPool

from app import create_app
from config import Config, build_engine_options, normalize_database_url
from models.db import Journal, Mood, User, db
from utils.ai_engine import (
    DEFAULT_GROQ_BASE_URL,
    DEFAULT_GROQ_MODEL,
    generate_chat_reply,
    get_openai_response,
    reset_client_cache,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestConfig(Config):
    TESTING = True
    IS_PRODUCTION = False
    IS_VERCEL = False
    SECRET_KEY = "unit-test-secret-key"
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    SQLALCHEMY_ENGINE_OPTIONS = {}
    AUTO_CREATE_DB = True
    SESSION_COOKIE_SECURE = False
    CSRF_ENABLED = True
    GROQ_API_KEY = "mock-groq-key-do-not-use"
    GROQ_BASE_URL = "https://api.groq.com/openai/v1"
    GROQ_MODEL = "openai/gpt-oss-20b"
    GROQ_TIMEOUT = 25.0
    GROQ_MAX_RETRIES = 1


class ConfigAndRuntimeTests(unittest.TestCase):
    def test_normalize_database_url_postgres_scheme(self):
        url = normalize_database_url("postgres://user:pass@ep-demo.neon.tech/mindcare")
        self.assertEqual(
            url,
            "postgresql+psycopg://user:pass@ep-demo.neon.tech/mindcare?sslmode=require",
        )

    def test_normalize_database_url_postgresql_scheme_preserves_query(self):
        url = normalize_database_url(
            "postgresql://user:pass@db.example.com:5432/app?application_name=mindcare"
        )
        self.assertTrue(url.startswith("postgresql+psycopg://"))
        self.assertIn("application_name=mindcare", url)
        self.assertIn("sslmode=require", url)

    def test_normalize_database_url_respects_existing_sslmode(self):
        url = normalize_database_url(
            "postgresql://user:pass@db.example.com/app?sslmode=verify-full"
        )
        self.assertIn("sslmode=verify-full", url)
        self.assertNotIn("sslmode=require", url)

    def test_normalize_database_url_localhost_no_forced_ssl(self):
        url = normalize_database_url("postgresql://user:pass@localhost:5432/app")
        self.assertEqual(url, "postgresql+psycopg://user:pass@localhost:5432/app")

    def test_normalize_database_url_sqlite_and_empty(self):
        self.assertEqual(
            normalize_database_url("sqlite:///test.db"), "sqlite:///test.db"
        )
        self.assertIsNone(normalize_database_url(""))
        self.assertIsNone(normalize_database_url(None))

    def test_build_engine_options_sqlite_vs_postgres(self):
        self.assertEqual(build_engine_options("sqlite:///:memory:"), {})
        pg_opts = build_engine_options(
            "postgresql+psycopg://user:pass@host/db", is_vercel=True
        )
        self.assertTrue(pg_opts["pool_pre_ping"])
        self.assertEqual(pg_opts["pool_size"], 2)
        self.assertEqual(pg_opts["connect_args"], {"connect_timeout": 10})

    def test_build_engine_options_null_pool(self):
        with patch.dict(os.environ, {"DB_USE_NULL_POOL": "true"}):
            opts = build_engine_options(
                "postgresql+psycopg://user:pass@host/db", is_vercel=True
            )
            self.assertIs(opts["poolclass"], NullPool)

    def test_vercel_entrypoint_and_production_env_guards(self):
        base_env = os.environ.copy()
        base_env.pop("DATABASE_URL", None)
        base_env.pop("SECRET_KEY", None)
        base_env["VERCEL"] = "1"
        base_env["AUTO_CREATE_DB"] = "false"

        # Missing SECRET_KEY fails fast
        proc_no_secret = subprocess.run(
            [sys.executable, "-c", "import api.index"],
            cwd=str(REPO_ROOT),
            env=base_env,
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(proc_no_secret.returncode, 0)
        self.assertIn("SECRET_KEY", proc_no_secret.stderr)

        # Missing DATABASE_URL fails fast (never silently falls back to SQLite)
        env_no_db = base_env.copy()
        env_no_db["SECRET_KEY"] = "prod-test-secret"
        proc_no_db = subprocess.run(
            [sys.executable, "-c", "import api.index"],
            cwd=str(REPO_ROOT),
            env=env_no_db,
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(proc_no_db.returncode, 0)
        self.assertIn("DATABASE_URL", proc_no_db.stderr)

        # Valid simulated Vercel env imports api.index.app cleanly
        env_ok = base_env.copy()
        env_ok["SECRET_KEY"] = "prod-test-secret"
        env_ok["DATABASE_URL"] = "sqlite:///:memory:"
        proc_ok = subprocess.run(
            [
                sys.executable,
                "-c",
                "from api.index import app; assert app.config['IS_VERCEL'] is True; "
                "assert app.config['SESSION_COOKIE_SECURE'] is True; "
                "assert app.config['AUTO_CREATE_DB'] is False; "
                "print('OK')",
            ],
            cwd=str(REPO_ROOT),
            env=env_ok,
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc_ok.returncode, 0, msg=proc_ok.stderr)
        self.assertIn("OK", proc_ok.stdout)

    def test_init_db_cli_command_on_temp_sqlite(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            temp_db = Path(tmpdir) / "fresh_test.db"

            class TempCliConfig(TestConfig):
                SQLALCHEMY_DATABASE_URI = f"sqlite:///{temp_db}"
                AUTO_CREATE_DB = False

            temp_app = create_app(TempCliConfig)
            runner = temp_app.test_cli_runner()
            result = runner.invoke(args=["init-db"])
            self.assertEqual(result.exit_code, 0, msg=result.output)
            self.assertIn("Database tables initialized successfully.", result.output)
            self.assertTrue(temp_db.exists())
            with temp_app.app_context():
                db.engine.dispose()


class MindCarePlusAppTests(unittest.TestCase):
    def setUp(self):
        reset_client_cache()
        self.app = create_app(TestConfig)
        self.client = self.app.test_client()

    def tearDown(self):
        reset_client_cache()
        with self.app.app_context():
            db.session.remove()
            db.drop_all()
            db.engine.dispose()

    def _get_csrf(self, path="/login") -> str:
        resp = self.client.get(path)
        self.assertEqual(resp.status_code, 200)
        match = re.search(
            rb'<meta name="csrf-token" content="([^"]+)"', resp.data
        )
        self.assertIsNotNone(match, msg=f"CSRF meta tag missing on {path}")
        return match.group(1).decode("utf-8")

    def _signup(self, username: str, password: str, csrf: str | None = None):
        token = csrf if csrf is not None else self._get_csrf("/signup")
        return self.client.post(
            "/signup",
            data={"username": username, "password": password, "csrf_token": token},
            follow_redirects=False,
        )

    def _login(self, username: str, password: str, csrf: str | None = None):
        token = csrf if csrf is not None else self._get_csrf("/login")
        return self.client.post(
            "/login",
            data={"username": username, "password": password, "csrf_token": token},
            follow_redirects=False,
        )

    def test_public_routes_static_assets_and_headers(self):
        for path in ("/", "/breathing"):
            resp = self.client.get(path)
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.headers.get("X-Content-Type-Options"), "nosniff")
            self.assertEqual(resp.headers.get("X-Frame-Options"), "DENY")
            self.assertEqual(
                resp.headers.get("Referrer-Policy"),
                "strict-origin-when-cross-origin",
            )

        health = self.client.get("/api/health")
        self.assertEqual(health.status_code, 200)
        self.assertEqual(health.get_json(), {"status": "ok"})
        self.assertEqual(health.headers.get("Cache-Control"), "no-store")

        for asset in (
            "/static/css/style.css",
            "/static/js/main.js",
            "/static/js/chart.js",
        ):
            resp = self.client.get(asset)
            self.assertEqual(resp.status_code, 200, msg=f"Missing static asset {asset}")
            resp.close()

    def test_auth_flow_and_validation(self):
        # Short password rejected
        resp_short = self._signup("alice", "123")
        self.assertEqual(resp_short.status_code, 302)
        with self.app.app_context():
            self.assertEqual(User.query.count(), 0)

        # Valid signup
        resp_ok = self._signup("alice", "StrongPass123!")
        self.assertEqual(resp_ok.status_code, 302)
        self.assertIn("/login", resp_ok.headers["Location"])

        # Duplicate signup rejected
        resp_dup = self._signup("alice", "AnotherPass123!")
        self.assertEqual(resp_dup.status_code, 302)
        with self.app.app_context():
            self.assertEqual(User.query.count(), 1)

        # Invalid login stays on /login with flash message
        resp_bad = self._login("alice", "WrongPass!")
        self.assertEqual(resp_bad.status_code, 200)
        self.assertIn(b"Login failed", resp_bad.data)

        # Valid login rotates session & redirects to /dashboard
        old_csrf = self._get_csrf("/login")
        resp_login = self._login("alice", "StrongPass123!", csrf=old_csrf)
        self.assertEqual(resp_login.status_code, 302)
        self.assertIn("/dashboard", resp_login.headers["Location"])
        new_csrf = self._get_csrf("/dashboard")
        self.assertNotEqual(old_csrf, new_csrf)

        # GET /logout rejected (POST only)
        self.assertEqual(self.client.get("/logout").status_code, 405)

        # POST /logout without CSRF rejected
        self.assertEqual(self.client.post("/logout").status_code, 403)

        # POST /logout with CSRF clears session
        resp_logout = self.client.post("/logout", data={"csrf_token": new_csrf})
        self.assertEqual(resp_logout.status_code, 302)
        self.assertEqual(self.client.get("/dashboard").status_code, 302)

    def test_auth_required_html_vs_api(self):
        self.assertEqual(self.client.get("/dashboard").status_code, 302)
        self.assertEqual(self.client.get("/journal").status_code, 302)
        self.assertEqual(self.client.get("/chat").status_code, 302)

        api_chart = self.client.get("/api/mood/chart")
        self.assertEqual(api_chart.status_code, 401)
        self.assertIn("error", api_chart.get_json())

        csrf = self._get_csrf("/")
        api_mood = self.client.post(
            "/api/mood", json={"value": 3}, headers={"X-CSRFToken": csrf}
        )
        self.assertEqual(api_mood.status_code, 401)

        api_chat = self.client.post(
            "/api/chat", json={"message": "hi"}, headers={"X-CSRFToken": csrf}
        )
        self.assertEqual(api_chat.status_code, 401)

    def test_csrf_rejected_without_token(self):
        self.assertEqual(
            self.client.post(
                "/signup", data={"username": "bob", "password": "Password123!"}
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                "/login", data={"username": "bob", "password": "Password123!"}
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post("/api/mood", json={"value": 4}).status_code, 403
        )
        self.assertEqual(
            self.client.post("/api/chat", json={"message": "hello"}).status_code, 403
        )

    def test_csrf_rejected_with_invalid_token(self):
        # Prime a valid session CSRF token so validation exercises the mismatch path.
        valid_csrf = self._get_csrf("/login")
        wrong_token = f"{valid_csrf}-wrong"

        login_resp = self.client.post(
            "/login",
            data={
                "username": "bob",
                "password": "Password123!",
                "csrf_token": wrong_token,
            },
        )
        self.assertEqual(login_resp.status_code, 403)

        # Authenticate so /api/mood reaches CSRF validation with an active session token.
        self._signup("csrf_user", "Password123!", csrf=valid_csrf)
        self._login("csrf_user", "Password123!", csrf=valid_csrf)
        session_csrf = self._get_csrf("/dashboard")
        wrong_header_token = f"{session_csrf}-wrong"

        mood_resp = self.client.post(
            "/api/mood",
            json={"value": 4},
            headers={"X-CSRFToken": wrong_header_token},
        )
        self.assertEqual(mood_resp.status_code, 403)
        self.assertIn("error", mood_resp.get_json())

    def test_mood_journal_and_user_isolation(self):
        # User A creates mood & journal
        self._signup("user_a", "PasswordA123!")
        self._login("user_a", "PasswordA123!")
        csrf_a = self._get_csrf("/dashboard")

        # Invalid mood payloads
        for bad_payload in ({"value": 0}, {"value": 6}, {"value": True}, {"value": "abc"}, {}):
            resp = self.client.post(
                "/api/mood", json=bad_payload, headers={"X-CSRFToken": csrf_a}
            )
            self.assertEqual(resp.status_code, 400, msg=f"Accepted bad mood: {bad_payload}")

        resp_non_json = self.client.post(
            "/api/mood",
            data="not json",
            content_type="text/plain",
            headers={"X-CSRFToken": csrf_a},
        )
        self.assertEqual(resp_non_json.status_code, 400)

        # Valid moods
        self.assertEqual(
            self.client.post(
                "/api/mood", json={"value": 2}, headers={"X-CSRFToken": csrf_a}
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.post(
                "/api/mood", json={"value": 4}, headers={"X-CSRFToken": csrf_a}
            ).status_code,
            200,
        )
        dash_a = self.client.get("/dashboard")
        self.assertEqual(dash_a.status_code, 200)
        self.assertIn(b"3.0", dash_a.data)

        chart_a = self.client.get("/api/mood/chart").get_json()
        self.assertEqual(chart_a["values"], [2, 4])
        self.assertEqual(len(chart_a["labels"]), 2)

        # Journal entry
        j_resp = self.client.post(
            "/journal",
            data={
                "title": "User A Secret",
                "content": "Private reflection A",
                "csrf_token": csrf_a,
            },
            follow_redirects=True,
        )
        self.assertEqual(j_resp.status_code, 200)
        self.assertIn(b"User A Secret", j_resp.data)

        # Logout User A & login User B
        self.client.post("/logout", data={"csrf_token": csrf_a})
        self._signup("user_b", "PasswordB123!")
        self._login("user_b", "PasswordB123!")

        chart_b = self.client.get("/api/mood/chart").get_json()
        self.assertEqual(chart_b["values"], [])
        self.assertEqual(chart_b["labels"], [])

        journal_b = self.client.get("/journal")
        self.assertNotIn(b"User A Secret", journal_b.data)
        self.assertNotIn(b"Private reflection A", journal_b.data)

        with self.app.app_context():
            self.assertEqual(Mood.query.count(), 2)
            self.assertEqual(Journal.query.count(), 1)

    @patch("utils.ai_engine.OpenAI")
    def test_chatbot_groq_success_and_client_config(self, mock_openai_cls):
        mock_client = MagicMock()
        mock_client.chat.completions.create.return_value = SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(content="I hear you. Take a slow breath.")
                )
            ]
        )
        mock_openai_cls.return_value = mock_client

        self._signup("chat_user", "ChatPass123!")
        self._login("chat_user", "ChatPass123!")
        csrf = self._get_csrf("/chat")

        resp = self.client.post(
            "/api/chat",
            json={"message": "Feeling stressed today"},
            headers={"X-CSRFToken": csrf},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(
            resp.get_json(), {"response": "I hear you. Take a slow breath."}
        )

        mock_openai_cls.assert_called_once_with(
            api_key="mock-groq-key-do-not-use",
            base_url=DEFAULT_GROQ_BASE_URL,
            timeout=25.0,
            max_retries=1,
        )
        create_kwargs = mock_client.chat.completions.create.call_args.kwargs
        self.assertEqual(DEFAULT_GROQ_MODEL, "openai/gpt-oss-20b")
        self.assertEqual(create_kwargs["model"], "openai/gpt-oss-20b")
        self.assertEqual(create_kwargs["messages"][0]["role"], "system")
        self.assertEqual(
            create_kwargs["messages"][1],
            {"role": "user", "content": "Feeling stressed today"},
        )

        # Backward-compatible wrapper still works
        with self.app.app_context():
            self.assertEqual(
                get_openai_response("hello again"), "I hear you. Take a slow breath."
            )

    def test_chatbot_missing_groq_key(self):
        self.app.config["GROQ_API_KEY"] = None
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("GROQ_API_KEY", None)
            self._signup("nokey_user", "NoKeyPass123!")
            self._login("nokey_user", "NoKeyPass123!")
            csrf = self._get_csrf("/chat")

            resp = self.client.post(
                "/api/chat", json={"message": "Hi"}, headers={"X-CSRFToken": csrf}
            )
            self.assertEqual(resp.status_code, 503)
            err = resp.get_json()["error"]
            self.assertNotIn("Render", err)

    @patch("utils.ai_engine.OpenAI")
    def test_chatbot_timeout_and_upstream_errors_do_not_leak_internals(
        self, mock_openai_cls
    ):
        req = httpx2.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
        resp_500 = httpx2.Response(500, request=req)

        mock_client = MagicMock()
        mock_openai_cls.return_value = mock_client

        # Timeout -> 504
        mock_client.chat.completions.create.side_effect = APITimeoutError(request=req)
        with self.app.app_context():
            msg, code = generate_chat_reply("hello")
            self.assertEqual(code, 504)
            self.assertNotIn("Traceback", msg)

        # Upstream status error -> 502, no internal message leak
        mock_client.chat.completions.create.side_effect = APIStatusError(
            "secret-internal-detail", response=resp_500, body=None
        )
        with self.app.app_context():
            msg, code = generate_chat_reply("hello")
            self.assertEqual(code, 502)
            self.assertNotIn("secret-internal-detail", msg)

        # Connection error -> 502
        mock_client.chat.completions.create.side_effect = APIConnectionError(
            message="internal-host-error", request=req
        )
        with self.app.app_context():
            msg, code = generate_chat_reply("hello")
            self.assertEqual(code, 502)
            self.assertNotIn("internal-host-error", msg)

    def test_chatbot_invalid_messages_and_404_handlers(self):
        self._signup("val_user", "ValidPass123!")
        self._login("val_user", "ValidPass123!")
        csrf = self._get_csrf("/chat")

        for payload in ({}, {"message": ""}, {"message": "   "}, {"message": 123}, {"message": "x" * 4001}):
            resp = self.client.post(
                "/api/chat", json=payload, headers={"X-CSRFToken": csrf}
            )
            self.assertEqual(resp.status_code, 400, msg=f"Accepted bad chat: {payload}")

        api_404 = self.client.get("/api/does-not-exist")
        self.assertEqual(api_404.status_code, 404)
        self.assertIn("error", api_404.get_json())

        html_404 = self.client.get("/does-not-exist")
        self.assertEqual(html_404.status_code, 404)


if __name__ == "__main__":
    unittest.main(verbosity=2)
