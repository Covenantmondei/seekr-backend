# Seekr RMS Backend

Multi-tenant Recruitment Management System (RMS) backend built with **FastAPI**, **SQLAlchemy 2.0**, **Alembic**, **Celery**, **Redis**, **Cloudinary**, **Brevo**, **Google Gemini**, and **Google Calendar / Meet**.

---

## Features

- **Auth & RBAC:** Registration for applicants, organisation owners, and independent recruiters; JWT access/refresh rotation with reuse detection; Argon2 password hashing; 6-digit OTP password reset; `HttpJwtAuth` / `PermissionAuth` OpenAPI schemes.
- **Multi-tenant Organisations:** Workspaces, personal recruiter orgs, invitations, member roles (`owner`, `admin`, `recruiter`, `interviewer`), logo uploads (Cloudinary), strict tenant isolation.
- **Jobs & Public Board:** Draft/published/paused/closed lifecycle, normalized skills, deadline auto-close, verification/suspension publish guards, public search & filters, per-job AI screening criteria.
- **Applicant Profiles & Immutable CVs:** Career history (education, work experience, certifications, skills), PDF/DOCX magic-byte validation, authenticated Cloudinary storage, versioned CVs with soft delete.
- **Applications (ATS):** Consent-gated AI screening trigger, duplicate prevention, withdrawal before final decision, validated stage transitions with full history.
- **AI CV Screening (Celery + Gemini):** Background extraction (PDF/DOCX), prompt-injection hardened structured evaluation, retries, failure fallback to manual review, recruiter overrides.
- **Human Interviews (Google Calendar & Meet):** Scheduling, rescheduling, cancellation, interviewer assignment, OAuth2 with Fernet-encrypted tokens, automatic Meet links with manual fallback, immutable submit-once feedback.
- **Notifications & Background Email:** In-app notifications, unread counts, mark-as-read, async Brevo emails via Celery (`notifications.send_email`).
- **Platform Admin, Reporting & Audit Trail:** Org verification & suspension (pauses published jobs), zero-filled pipeline reports, audit logs for key security and workflow actions.
- **Hardening:** Custom Redis/in-memory rate limiting on auth & invitation endpoints (`429 RATE_LIMITED`), structured request logging with `X-Request-ID`, production config fail-fast checks.

---

## Project Layout

```text
seekr-backend/
├── main.py                      # FastAPI app factory, middleware, router mounting
├── alembic/                     # Database migrations
├── docs/api-contract.md         # Curated endpoint reference
├── scripts/seed_demo.py         # Idempotent local demo seed script
├── src/
│   ├── core/                    # Config, DB, security, email, storage, rate limiting, Celery
│   ├── accounts/                # Auth & user domain
│   ├── organisations/           # Orgs, members, invitations
│   ├── jobs/                    # Skills, jobs, public listing
│   ├── applicants/              # Profiles & immutable CVs
│   ├── applications/            # ATS workflow & stage history
│   ├── screening/               # AI CV screening & Gemini provider
│   ├── integrations/            # Google OAuth & Calendar/Meet
│   ├── interviews/              # Interview scheduling & feedback
│   ├── notifications/           # In-app notifications & Celery email task
│   ├── admin/                   # Platform admin verification & suspension
│   ├── reporting/               # Pipeline analytics
│   ├── audit/                   # Audit log service & sanitizer
│   └── routers/                 # FastAPI routers grouped by domain
└── tests/                       # Pytest suite (offline, isolated SQLite DB)
```

---

## Local Setup

Requires **Python 3.13+** and **[uv](https://docs.astral.sh/uv/)**.

1. **Install dependencies**
   ```bash
   uv sync --dev
   ```

2. **Configure environment**
   ```bash
   cp .env.example .env
   ```
   Fill in required Cloudinary and Brevo credentials (see Environment Variables below). Generate a Fernet key for Google OAuth tokens if using interviews:
   ```bash
   uv run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
   ```

3. **Run migrations**
   ```bash
   uv run alembic upgrade head
   ```

4. **Start the API server**
   ```bash
   uv run uvicorn main:app --reload
   ```
   Interactive docs: `http://127.0.0.1:8000/docs`

5. **Start the Celery worker** (in a second terminal)
   ```bash
   PYTHONPATH=src uv run celery -A core.celery_app:celery_app worker --loglevel=info --without-gossip --without-mingle --without-heartbeat
   ```

---

## Environment Variables

| Variable | Required | Description |
|---|---|---|
| `APP_NAME` | No | API display name (default: `Seekr RMS API`). |
| `ENVIRONMENT` | No | `dev`, `test`, or `prod`. |
| `DEBUG` | No | Must be `false` in `prod`. |
| `API_PREFIX` | No | Defaults to `/api`. |
| `DATABASE_URL` | No | Defaults to `sqlite:///./seekr.db` (use PostgreSQL URL in prod). |
| `JWT_SECRET_KEY` | Yes (`prod`) | Random secret, ≥ 32 chars in `prod`. |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | No | Default `30`. |
| `REFRESH_TOKEN_EXPIRE_DAYS` | No | Default `7`. |
| `PASSWORD_RESET_OTP_EXPIRE_MINUTES` | No | Default `10`. |
| `PASSWORD_RESET_OTP_LENGTH` | No | Default `6`. |
| `PASSWORD_RESET_OTP_MAX_ATTEMPTS` | No | Default `5`. |
| `INVITATION_EXPIRE_DAYS` | No | Default `7`. |
| `FRONTEND_URL` | No | Used in invitation links and OAuth redirects. |
| `CORS_ORIGINS` | Yes (`prod`) | JSON list of allowed origins. Cannot contain `*` in `prod`. |
| `BREVO_API_KEY` | Yes (non-test) | Brevo transactional email API key. |
| `BREVO_SENDER_EMAIL` | Yes (non-test) | Verified sender email in Brevo. |
| `BREVO_SENDER_NAME` | No | Default `Seekr`. |
| `CLOUDINARY_CLOUD_NAME` | Yes (non-test) | Cloudinary cloud name. |
| `CLOUDINARY_API_KEY` | Yes (non-test) | Cloudinary API key. |
| `CLOUDINARY_API_SECRET` | Yes (non-test) | Cloudinary API secret. |
| `CLOUDINARY_FOLDER` | No | Folder prefix (default: `seekr`). |
| `CLOUDINARY_SIGNED_URL_TTL` | No | Signed download TTL in seconds (default: `300`). |
| `MAX_RESUME_SIZE_MB` | No | Default `5`. |
| `MAX_LOGO_SIZE_MB` | No | Default `2`. |
| `REDIS_URL` | Screening / RL | TCP Redis URL (Upstash uses `rediss://...`). |
| `CELERY_TASK_ALWAYS_EAGER` | No | Default `false`. |
| `GEMINI_API_KEY` | Screening | Google Gemini API key. |
| `GEMINI_MODEL` | No | Default `gemini-3.5-flash-lite`. |
| `SCREENING_PROMPT_VERSION` | No | Default `v1`. |
| `SCREENING_MAX_RETRIES` | No | Default `3`. |
| `SCREENING_MAX_CV_CHARS` | No | Default `25000`. |
| `GOOGLE_CLIENT_ID` | Interviews | Google OAuth 2.0 Client ID. |
| `GOOGLE_CLIENT_SECRET` | Interviews | Google OAuth 2.0 Client Secret. |
| `GOOGLE_REDIRECT_URI` | Interviews | OAuth callback URL (`.../api/integrations/google/callback`). |
| `TOKEN_ENCRYPTION_KEY` | Interviews | Fernet key encrypting stored Google tokens. |
| `RATE_LIMIT_ENABLED` | No | Default `true`. Uses `REDIS_URL` with fail-open safety. |

---

## Demo Data & Admin Bootstrap

**Seed demo data (idempotent, offline-safe):**
```bash
uv run python scripts/seed_demo.py
```
Creates sample accounts (all using password `DemoPassword123!`):
- Platform admin: `admin@seekr.demo`
- Verified org (`Acme Labs`) owner: `owner@acmelabs.demo`
- Recruiter: `recruiter@acmelabs.demo`
- Interviewer: `interviewer@acmelabs.demo`
- Independent recruiter: `solo@recruiter.demo`
- Applicant: `ada@applicant.demo`

**Manually promote an existing user to platform admin (SQLite):**
```bash
uv run python -c "import sqlite3; c=sqlite3.connect('seekr.db'); c.execute(\"UPDATE users SET is_platform_admin=1 WHERE email='you@example.com'\"); c.commit()"
```

---

## Testing & CI

Tests run fully offline with isolated temporary SQLite databases and in-memory fakes for Cloudinary, Brevo, and rate limiting.

```bash
uv run ruff format --check .
uv run ruff check .
uv run alembic upgrade head
uv run pytest
```

CI runs the exact same checks on every push and pull request via `.github/workflows/ci.yml`.

---

## Deploying to FastAPI Cloud

1. **Deploy the API:**
   ```bash
   uv run fastapi deploy
   ```
2. **Configure production secrets** in FastAPI Cloud dashboard:
   - Set `ENVIRONMENT=prod`, `DEBUG=false`, a strong `JWT_SECRET_KEY` (≥ 32 chars), and explicit `CORS_ORIGINS`.
   - Add `CLOUDINARY_*`, `BREVO_*`, `REDIS_URL`, `GEMINI_API_KEY`, `GOOGLE_*`, `TOKEN_ENCRYPTION_KEY`, and `RATE_LIMIT_ENABLED=true`.
   - Set `GOOGLE_REDIRECT_URI` to your deployed HTTPS callback URL and add it to Google Cloud Console.
3. **Database & backups:**
   - SQLite is intended for local dev/testing. For persistent production workloads, switch `DATABASE_URL` to a managed PostgreSQL database (install `psycopg[binary]`) and enable automated daily snapshots + point-in-time recovery.
   - If temporarily running SQLite on a single node, back up via `sqlite3 seekr.db ".backup 'backup.db'"` instead of copying the file directly while live.
4. **Celery worker:**
   - Run the Celery worker as a separate background service pointed at the same `DATABASE_URL` and Upstash `REDIS_URL`:
     ```bash
     PYTHONPATH=src celery -A core.celery_app:celery_app worker --loglevel=info --without-gossip --without-mingle --without-heartbeat
     ```
5. **Monitoring & health:**
   - Poll `GET /api/health` for uptime checks.
   - Correlate client error reports with server logs using the `X-Request-ID` header returned on every response (logged by `seekr.requests`).
