# MindCarePlus — Vercel Deployment & Operations Guide

> This guide prepares MindCarePlus for a fresh PostgreSQL-backed deployment on **Vercel** while keeping the existing **Render** service untouched as a rollback option.

## 1. Environment Variables

Configure these in **Vercel Project Settings → Environment Variables** (never commit secrets to Git):

| Name | Required | Purpose | Notes |
|---|---|---|---|
| `GROQ_API_KEY` | Yes (for AI chat) | Groq API key | Preserves existing Groq integration (`https://api.groq.com/openai/v1`, `llama-3.1-8b-instant`) |
| `SECRET_KEY` | Yes | Flask session signing key | Generate a fresh CSPRNG value: `python -c "import secrets; print(secrets.token_hex(32))"` |
| `DATABASE_URL` | Yes | Fresh PostgreSQL connection string | Use the provider's **pooled** URL for serverless; `postgres://` and `postgresql://` are automatically normalized to `postgresql+psycopg://` with `sslmode=require` on remote hosts |
| `APP_ENV` | Optional | Set `production` on Render | Vercel sets `VERCEL=1` automatically, which enables production mode |
| `AUTO_CREATE_DB` | Optional | Default `false` in production | Keep `false` on Vercel; initialize schema explicitly once (see Section 3) |
| `SESSION_COOKIE_SECURE` | Optional | Default `true` in production | Enforces HTTPS-only session cookies |
| `CSRF_ENABLED` | Optional | Default `true` | Do not disable in production |
| `DB_USE_NULL_POOL` | Optional | Default `false` | Set `true` only if using an unpooled direct Postgres connection with high concurrency |
| `GROQ_MODEL` | Optional | Default `llama-3.1-8b-instant` | Override Groq model name if needed |
| `GROQ_TIMEOUT` | Optional | Default `25.0` | Timeout in seconds (must stay below `maxDuration: 30` in `vercel.json`) |
| `GROQ_MAX_RETRIES` | Optional | Default `1` | Retry cap for transient Groq API errors |

## 2. Database Provisioning (Fresh PostgreSQL)

Vercel Postgres and Vercel KV are no longer offered directly. Provision a fresh PostgreSQL database via the **Vercel Marketplace** (recommended: **Neon Postgres** or **Supabase Postgres**), or an external managed PostgreSQL instance.

- Do **not** import data from `instance/mindcare.db` (per project decision: fresh application database, old SQLite preserved locally as an untouched backup).
- Copy the provider's **pooled** connection string into `DATABASE_URL`.
- Verify SSL is enabled (`config.py` appends `sslmode=require` automatically for non-localhost Postgres URLs if not already set).

## 3. One-Time Schema Initialization

Because `AUTO_CREATE_DB` defaults to `false` in production, initialize the fresh empty database **once** before opening traffic:

```powershell
# PowerShell (set DATABASE_URL and SECRET_KEY temporarily in your shell session only)
$env:APP_ENV = "production"
$env:SECRET_KEY = "<generated-random-secret>"
$env:DATABASE_URL = "<pooled-or-direct-postgres-url>"
.\.venv\Scripts\python.exe -m flask --app app init-db
```

For future schema changes after the first live deployment, add `Flask-Migrate` (Alembic) and initialize migrations against the **PostgreSQL** database (never against the backed-up `instance/mindcare.db`).

## 4. Preview Deployment

1. Review and commit your approved local changes (including untracking `.env`, `instance/mindcare.db`, `__pycache__/*.pyc`, and `Mindcareplus` — note these local files remain intact on disk).
2. Import `mayankahuja142/Mindcareplus` in Vercel (or deploy a preview branch via `vercel`).
3. Confirm Python version resolves to `3.12` (`.python-version`).
4. Set `GROQ_API_KEY`, `SECRET_KEY`, and `DATABASE_URL` for **Preview** and **Production** environments.
5. Deploy a **Preview** build and verify:
   - `GET /api/health` returns `200 {"status": "ok"}`.
   - Static files (`/static/css/style.css`, `/static/js/main.js`, `/static/js/chart.js`) load with `200`.
   - Full end-to-end flow: signup → login → log mood → reload (confirm persistence) → journal entry → reload (confirm persistence) → AI chat reply → user isolation check → logout.
   - Check Vercel Runtime Logs for zero unhandled `500` errors.

### Optional Static Asset CDN Optimization
Currently `static/` is kept in place for minimal change and full Render parity. To serve CSS/JS directly from Vercel's edge CDN without invoking the Python function, relocate `static/` to `public/static/` and update `Flask(__name__, static_folder="public/static", static_url_path="/static")` in `app.py`.

## 5. Production Cutover Checklist

- [ ] Preview deployment passed all checks above against the fresh PostgreSQL DB.
- [ ] All historical credentials previously present in Git history (e.g., old `SECRET_KEY`, old `GEMINI_API_KEY` from commits `4655401` / `e9c85ba`) have been rotated if still active.
- [ ] Vercel Production environment variables (`GROQ_API_KEY`, `SECRET_KEY`, `DATABASE_URL`) are set.
- [ ] Fresh Production Postgres tables are initialized via `flask --app app init-db`.
- [ ] Production deploy completes cleanly and `/api/health` returns `200`.
- [ ] Existing Render service remains running and healthy until post-cutover verification is complete.

## 6. Render Rollback Procedure

The existing Render service is untouched by this migration (`gunicorn` remains in `requirements.txt`, `create_app()` remains intact in `app.py`, and `PORT` handling is preserved).

If a critical issue appears after Vercel cutover:
1. Revert DNS / custom domain routing back to the existing Render service URL.
2. Confirm Render environment variables (`GROQ_API_KEY`, `SECRET_KEY`, `PORT`, plus `DATABASE_URL` if configured) are intact.
3. Verify Render serves `/`, `/login`, `/dashboard`, `/journal`, and `/chat`.
4. Note: Any new records written to the fresh Vercel PostgreSQL database during the cutover window will remain in PostgreSQL and will not automatically appear in Render's separate database.
