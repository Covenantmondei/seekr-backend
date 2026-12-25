# Seekr RMS API Contract

- **Base URL:** `http://localhost:8000/api`
- **Interactive Swagger Docs:** `/docs`
- **ReDoc:** `/redoc`
- **OpenAPI Schema:** `/openapi.json`
- **Authentication:** Bearer JWT (`Authorization: Bearer <access_token>`)

---

## Standard Error Format

All errors (domain errors, HTTP errors, validation errors, unexpected errors) share the same envelope and include an `X-Request-ID` header matching `error.request_id`.

```json
{
  "error": {
    "code": "INVALID_CREDENTIALS",
    "message": "Invalid email or password.",
    "details": null,
    "request_id": "9f1c2e7b4a104f9ab4f6d2c1e8b3a501"
  }
}
```

Validation errors (`422`) populate `details` with field-level messages:

```json
{
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "Request validation failed.",
    "details": [
      {
        "field": "email",
        "message": "value is not a valid email address: ...",
        "type": "value_error"
      }
    ],
    "request_id": "9f1c2e7b4a104f9ab4f6d2c1e8b3a501"
  }
}
```

---

## Health

### `GET /api/health`
**Response `200`**
```json
{
  "status": "ok",
  "service": "Seekr RMS API",
  "version": "0.1.0",
  "environment": "dev",
  "database": "ok"
}
```

---

## Auth (`/api/auth`)

### `POST /api/auth/register/applicant`
Creates a `User` + `ApplicantProfile` and returns tokens immediately.

**Request**
```json
{
  "email": "ada.lovelace@example.com",
  "password": "Password123!",
  "full_name": "Ada Lovelace",
  "phone": "+447700900123"
}
```

**Response `201`**
```json
{
  "user": {
    "id": "8e1b8f0a-7c43-4c5c-84a2-2d1d6b8e9a10",
    "email": "ada.lovelace@example.com",
    "full_name": "Ada Lovelace",
    "phone": "+447700900123",
    "is_active": true,
    "is_platform_admin": false
  },
  "tokens": {
    "access_token": "<jwt>",
    "refresh_token": "<jwt>"
  },
  "organisation": null
}
```

### `POST /api/auth/register/organisation`
Creates a `User` + `Organisation` (`status: "pending"`, `is_personal: false`) + `OrganisationMember` (`role: "owner"`).

**Request**
```json
{
  "email": "owner@acme.example.com",
  "password": "Password123!",
  "full_name": "Grace Hopper",
  "phone": "+12025550142",
  "organisation_name": "Acme Engineering",
  "organisation_website": "https://acme.example.com",
  "organisation_industry": "Software",
  "organisation_location": "Remote"
}
```

**Response `201`**
Same as applicant registration, with `organisation` populated:
```json
{
  "organisation_id": "2c8d3f22-1c4f-4bb1-9c2a-90b5a4e61f33",
  "organisation_name": "Acme Engineering",
  "organisation_slug": "acme-engineering",
  "organisation_status": "pending",
  "is_personal": false,
  "role": "owner"
}
```

### `POST /api/auth/register/recruiter`
Creates a `User` + personal `Organisation` (`is_personal: true`, `status: "pending"`) + `OrganisationMember` (`role: "owner"`).

**Request**
```json
{
  "email": "recruiter@example.com",
  "password": "Password123!",
  "full_name": "Alan Turing",
  "phone": "+447700900456",
  "workspace_name": "Alan Turing Recruiting"
}
```

### `POST /api/auth/login`
**Request:** `{ "email": "ada.lovelace@example.com", "password": "Password123!" }`  
**Response `200`:** `AuthResponse` (`user`, `tokens`, `organisation: null`)

### `POST /api/auth/refresh`
Rotates the refresh token. Reusing a revoked/used refresh token revokes all active refresh tokens for that user and returns `401 REFRESH_TOKEN_REUSED`.

**Request:** `{ "refresh_token": "<jwt>" }`  
**Response `200`:** `TokenPairResponse`

### `POST /api/auth/logout`
**Request:** `{ "refresh_token": "<jwt>" }`  
**Response `200`:** `{ "message": "Signed out successfully." }`

### `POST /api/auth/logout-all` *(Bearer auth required)*
**Response `200`:** `{ "message": "Signed out from all sessions." }`

### `POST /api/auth/password-reset/request`
**Request:** `{ "email": "ada.lovelace@example.com" }`  
**Response `200`:** Generic success message (prevents email enumeration). Sends a 6-digit OTP code valid for 10 minutes (invalidates any previous unused code).

### `POST /api/auth/password-reset/confirm`
Locks/revokes the code after 5 invalid attempts (`OTP_MAX_ATTEMPTS_EXCEEDED`). Resets the password and revokes all active refresh tokens.

**Request:** `{ "email": "ada.lovelace@example.com", "otp": "482910", "new_password": "NewPassword123!" }`  
**Response `200`:** `{ "message": "Password has been reset successfully." }`

---

## Users (`/api/users`)

### `GET /api/users/me` *(Bearer auth required)*
**Response `200`**
```json
{
  "id": "8e1b8f0a-7c43-4c5c-84a2-2d1d6b8e9a10",
  "email": "ada.lovelace@example.com",
  "full_name": "Ada Lovelace",
  "phone": "+447700900123",
  "is_active": true,
  "is_platform_admin": false,
  "has_applicant_profile": true,
  "applicant_profile_id": "1d4c9a11-7a99-4a1a-b2d1-6f3e8c0b4a22",
  "organisations": []
}
```

### `PATCH /api/users/update` *(Bearer auth required)*
**Request:** `{ "full_name": "Ada Byron", "phone": "+447700900999" }`  
**Response `200`:** `UserResponse`

### `POST /api/users/change-password` *(Bearer auth required)*
Verifies current password, revokes all active refresh tokens, and returns a new token pair.

**Request:** `{ "current_password": "Password123!", "new_password": "NewPassword456!" }`  
**Response `200`:** `TokenPairResponse`

---

## Organisations (`/api/organisations`)

### `POST /api/organisations/new` *(HttpJwtAuth)*
Creates a new organisation (`status: "pending"`, `is_personal: false`) with the caller as `owner`.

### `GET /api/organisations/all` *(HttpJwtAuth)*
Lists organisations where the caller has an active membership.

### `GET /api/organisations/{org_id}/details` *(PermissionAuth — any active member)*
Returns organisation details.

### `PATCH /api/organisations/{org_id}/update` *(PermissionAuth — `owner`, `admin`)*
Updates `name`, `description`, `website`, `industry`, `location`, or `logo_url`.

### `POST /api/organisations/{org_id}/logo/upload` *(PermissionAuth — `owner`, `admin`)*
Uploads or replaces the organisation logo (PNG, JPEG, or WebP, max 2 MB) on Cloudinary (`resource_type: "image"`, public `upload`) and deletes the previous asset.

### `DELETE /api/organisations/{org_id}/logo/del` *(PermissionAuth — `owner`, `admin`)*
Removes the organisation logo from Cloudinary and clears `logo_url`.

---

## Members (`/api/organisations/{org_id}/members`)

### `GET /api/organisations/{org_id}/members/all` *(PermissionAuth — any active member)*
Lists active members with user info and role.

### `PATCH /api/organisations/{org_id}/members/{member_id}/update` *(PermissionAuth — `owner`, `admin`)*
Changes a member's role. Only `owner` may assign/modify `owner`. The last active `owner` cannot be demoted.

### `DELETE /api/organisations/{org_id}/members/{member_id}/remove` *(PermissionAuth — `owner`, `admin`, or self)*
Deactivates membership (`is_active: false`) to preserve interview history. The last active `owner` cannot be removed.

---

## Invitations

### `POST /api/organisations/{org_id}/invitations/new-invite` *(PermissionAuth — `owner`, `admin`)*
Creates and emails an expiring invitation token (`status: "pending"`). Blocked on personal workspaces (`PERSONAL_ORG_NO_INVITES`).

**Request:** `{ "email": "recruiter@acme.example.com", "role": "recruiter" }`

### `GET /api/organisations/{org_id}/invitations/all-invites` *(PermissionAuth — `owner`, `admin`)*
Lists invitations (optional `?status=pending|accepted|revoked|expired`). Lazily expires overdue pending invites.

### `DELETE /api/organisations/{org_id}/invitations/{invitation_id}/del` *(PermissionAuth — `owner`, `admin`)*
Revokes a pending invitation.

### `POST /api/organisations/invitations/accept` *(HttpJwtAuth)*
Accepts an invitation token. Caller's email must match `invitation.email`.

**Request:** `{ "token": "<opaque-token>" }`

---

## Jobs — Management (`/api/organisations/{org_id}/jobs`)

Write operations require `owner`, `admin`, or `recruiter` (`PermissionAuth`). Read operations allow any active member (including `interviewer`).

- `POST /api/organisations/{org_id}/jobs/new` — Create draft job (`required_skills`, `preferred_skills`, optional `screening_criteria`)
- `GET /api/organisations/{org_id}/jobs/all` — Paginated list (`?status=&employment_type=&q=&page=&page_size=`)
- `GET /api/organisations/{org_id}/jobs/{job_id}/detail` — Job detail
- `PATCH /api/organisations/{org_id}/jobs/{job_id}/update` — Edit fields, skills, or screening config
- `DELETE /api/organisations/{org_id}/jobs/{job_id}` — Soft-delete job
- `POST /api/organisations/{org_id}/jobs/{job_id}/publish` — Publish (`403 ORG_NOT_VERIFIED` or `ORG_SUSPENDED` unless org is `verified`)
- `POST /api/organisations/{org_id}/jobs/{job_id}/pause` — Pause published job
- `POST /api/organisations/{org_id}/jobs/{job_id}/close` — Close job (terminal)
- `PUT /api/organisations/{org_id}/jobs/{job_id}/screening` — Set `ai_screening_enabled` and `screening_criteria`

---

## Jobs — Public (`/api/jobs` & `/api/skills`)

- `GET /api/jobs` — Search & filter published, non-expired jobs from `verified` organisations (`?q=&location=&is_remote=&employment_type=&skill=&organisation_id=&page=&page_size=`). Omits internal fields like `screening_criteria`.
- `GET /api/jobs/{job_id}` — Public job detail (`404` if draft/paused/closed/deleted/unverified org).
- `GET /api/skills` — Autocomplete normalized skills (`?q=&limit=`).

---

## Applicants & CVs (`/api/applicants/me`)

- `POST /api/applicants/me/new` *(HttpJwtAuth)* — Create an applicant profile if the user does not have one (`409` if already exists).
- `GET /api/applicants/me/profile` *(PermissionAuth — applicant)* — Full profile with education, work experiences, certifications, skills, and active CVs.
- `PATCH /api/applicants/me/update` — Update summary fields (`headline`, `summary`, `location`, `linkedin_url`, `portfolio_url`, `years_of_experience`).
- `POST /api/applicants/me/education/add`, `GET /api/applicants/me/education/list`, `PATCH /api/applicants/me/education/{item_id}/update`, `DELETE /api/applicants/me/education/{item_id}/del`
- `POST /api/applicants/me/work-experiences/add`, `GET /api/applicants/me/work-experiences/list`, `PATCH /api/applicants/me/work-experiences/{item_id}/update`, `DELETE /api/applicants/me/work-experiences/{item_id}/del`
- `POST /api/applicants/me/certifications/add`, `GET /api/applicants/me/certifications/all`, `PATCH /api/applicants/me/certifications/{item_id}/update`, `DELETE /api/applicants/me/certifications/{item_id}/del`
- `GET /api/applicants/me/skills/list`, `PUT /api/applicants/me/skills/update`, `DELETE /api/applicants/me/skills/{skill_id}/del`
- `POST /api/applicants/me/resumes/upload` — Multipart upload (`file`, optional `title`). PDF or DOCX only, magic-byte verified, max 5 MB. Stored on Cloudinary as an authenticated `raw` asset (`version` auto-increments, immutable).
- `GET /api/applicants/me/resumes/list` — List active (non-deleted) CVs.
- `GET /api/applicants/me/resumes/{resume_id}/detail` — CV metadata.
- `GET /api/applicants/me/resumes/{resume_id}/download` — Download CV (`X-Content-Type-Options: nosniff`).
- `DELETE /api/applicants/me/resumes/{resume_id}/del` — Soft-delete CV (underlying file retained for submitted applications).

---

## Applications

### Applicant endpoints *(PermissionAuth — applicant)*
- `POST /api/jobs/{job_id}/applications/apply` — Body: `{ "resume_id", "cover_letter?", "ai_consent": false }`.
  - Sets `screening_pending` when job has AI screening enabled **and** `ai_consent` is `true`; otherwise `awaiting_recruiter_review`.
  - Blocks duplicates (`409 ALREADY_APPLIED`), soft-deleted or foreign CVs (`404 RESUME_NOT_FOUND`), and closed/expired jobs (`400 JOB_NOT_OPEN`).
- `GET /api/applicants/me/applications/all` — Paginated list (`?status=&page=&page_size=`).
- `GET /api/applicants/me/applications/{application_id}/detail` — Detail with resume metadata and stage history.
- `POST /api/applicants/me/applications/{application_id}/withdraw` — Withdraw before final decision (`hired`, `rejected`, `withdrawn`).

### Organisation endpoints *(PermissionAuth)*
- `GET /api/organisations/{org_id}/applications/all` — Any active member. Filters: `?job_id=&status=&q=&ai_consent=&submitted_from=&submitted_to=&page=&page_size=`.
- `GET /api/organisations/{org_id}/jobs/{job_id}/applications/all` — Any active member. Applications for one job.
- `GET /api/organisations/{org_id}/applications/{application_id}/detail` — Any active member. Full detail (applicant profile, career history, skills, CV metadata, stage history).
- `GET /api/organisations/{org_id}/applications/{application_id}/resume` — Any active member. Downloads exact submitted CV (even if applicant soft-deleted it later).
- `POST /api/organisations/{org_id}/applications/{application_id}/shortlist` — `owner`, `admin`, `recruiter`.
- `POST /api/organisations/{org_id}/applications/{application_id}/reject` — `owner`, `admin`, `recruiter`.
- `PATCH /api/organisations/{org_id}/applications/{application_id}/status` — `owner`, `admin`, `recruiter`. Body: `{ "status", "reason?" }`. Enforces valid transitions and writes `application_stage_history`.

---

## AI Screening (`/api/organisations/{org_id}/applications/{application_id}/evaluations`)

Requires `PermissionAuth`.

- `GET .../evaluations/all` — Any active member. Lists all AI evaluation attempts (newest first).
- `GET .../evaluations/{evaluation_id}/detail` — Any active member. Full evaluation report, criteria snapshot, model, prompt version, task status, failure reason, and override info.
- `POST .../evaluations/retry` — `owner`, `admin`, `recruiter`. Creates a new `CVEvaluation` row (preserving history) and re-queues Celery screening.
- `PATCH .../evaluations/{evaluation_id}/override` — `owner`, `admin`, `recruiter`. Records recruiter override recommendation and reason without modifying the AI's original evaluation.

**Run the Celery worker locally (Upstash-friendly flags):**
```bash
PYTHONPATH=src uv run celery -A core.celery_app:celery_app worker --loglevel=info --without-gossip --without-mingle --without-heartbeat
```

---

## Google Calendar & Meet OAuth (`/api/integrations/google`)

- `GET /api/integrations/google/connect` *(HttpJwtAuth)* — Returns signed Google OAuth authorization URL.
- `GET /api/integrations/google/callback` *(Public, signed `state`)* — Exchanges code, encrypts tokens with Fernet (`TOKEN_ENCRYPTION_KEY`), redirects to frontend (or returns JSON with `?format=json`).
- `GET /api/integrations/google/status` *(HttpJwtAuth)* — Connection status and Google email (never exposes tokens).
- `DELETE /api/integrations/google/disconnect` *(HttpJwtAuth)* — Revokes token (best-effort) and disconnects.

---

## Human Interviews

### Organisation endpoints *(PermissionAuth)*
- `POST /api/organisations/{org_id}/applications/{application_id}/interviews/new` — `owner`, `admin`, `recruiter`. Requires application status in `shortlisted`, `interview_pending`, `interview_scheduled`, or `interview_completed`. Auto-creates Google Meet link when `interview_type="video"` and connected; never blocks on Google failures.
- `GET /api/organisations/{org_id}/applications/{application_id}/interviews/all` — Any active member (`interviewer` sees only assigned).
- `GET /api/organisations/{org_id}/interviews/all` — Paginated org list (`?job_id=&status=&interview_type=&assigned_to_me=&page=&page_size=`).
- `GET /api/organisations/{org_id}/interviews/{interview_id}/detail` — Interview detail with interviewers & feedback.
- `PATCH /api/organisations/{org_id}/interviews/{interview_id}/reschedule` — `owner`, `admin`, `recruiter`. Updates Google Calendar event if linked.
- `POST /api/organisations/{org_id}/interviews/{interview_id}/cancel` — `owner`, `admin`, `recruiter`. Deletes Google Calendar event if linked; reverts `interview_scheduled` → `interview_pending` if no other active interviews remain.
- `PATCH /api/organisations/{org_id}/interviews/{interview_id}/status` — `owner`, `admin`, `recruiter`. Supports `completed` and `no_show`.
- `POST /api/organisations/{org_id}/interviews/{interview_id}/submit-feedback` — Assigned active interviewer only. **Immutable once submitted** (`409 FEEDBACK_ALREADY_SUBMITTED` on duplicate).

### Applicant endpoints *(PermissionAuth — applicant)*
- `GET /api/applicants/me/interviews/all` — Own interviews (no internal feedback/ratings/sync errors).
- `GET /api/applicants/me/interviews/{interview_id}/detail` — Applicant-safe interview detail.

---

## Notifications (`/api/notifications`, `HttpJwtAuth`)

- `GET /api/notifications/all` — Paginated list (`?unread_only=true&page=&page_size=`) including `unread_count`.
- `GET /api/notifications/unread-count` — `{ "unread_count": N }`.
- `PATCH /api/notifications/{notification_id}/read` — Mark one notification as read (`404` across users).
- `POST /api/notifications/read-all` — Mark all unread notifications read.

All notification emails (submitted, shortlisted, rejected, status change, screening completed/failed, interview scheduled/rescheduled/cancelled, org verified/suspended) are dispatched asynchronously via the Celery task `notifications.send_email`. Password reset OTP and organisation invitations remain synchronous.

---

## Platform Admin (`/api/admin/organisations`, `PermissionAuth` — `is_platform_admin`)

- `GET /api/admin/organisations/all` — Paginated list (`?status=&is_personal=&q=&page=&page_size=`) with member/job/active-job counts and owner emails.
- `GET /api/admin/organisations/{org_id}/detail` — Organisation detail and counts.
- `POST /api/admin/organisations/{org_id}/verify` — Verifies organisation, clears suspension fields, notifies owner(s).
- `POST /api/admin/organisations/{org_id}/suspend` — Body: `{ "reason": "..." }`. Suspends organisation, pauses all currently `published` jobs (returning `paused_jobs_count`), and notifies owner(s).

**Bootstrap first platform admin (local SQLite):**
```bash
uv run python -c "import sqlite3; c=sqlite3.connect('seekr.db'); c.execute(\"UPDATE users SET is_platform_admin=1 WHERE email='admin@example.com'\"); c.commit()"
```

---

## Reporting (`/api/organisations/{org_id}/reports`, `PermissionAuth` — `owner`, `admin`, `recruiter`)

- `GET /api/organisations/{org_id}/reports/overview` — `total_vacancies`, `active_vacancies`, `vacancies_by_status`, `total_applications`, `applications_per_job`, `applicants_per_stage` (all 11 statuses zero-filled).
- `GET /api/organisations/{org_id}/reports/jobs/{job_id}` — Single-job application count and stage breakdown.

---

## Audit Logs (`PermissionAuth`)

- `GET /api/admin/audit-logs/all` — Platform admin only. Platform-wide audit trail (`?organisation_id=&user_id=&action=&resource_type=&created_from=&created_to=&page=&page_size=`).
- `GET /api/organisations/{org_id}/audit-logs/all` — Organisation `owner` / `admin` only. Strictly scoped to `org_id`.

Sensitive fields (`password`, `secret`, `token`, `otp`, `api_key`, `authorization`, `cv_text`, `extracted_text`) are automatically stripped before persistence.

---

## Rate Limiting

Auth endpoints (`/api/auth/login`, `/api/auth/register/*`, `/api/auth/password-reset/request`, `/api/auth/password-reset/confirm`, `/api/auth/refresh`) and `/api/organisations/invitations/accept` enforce fixed-window rate limits backed by `REDIS_URL` (in-memory fallback in test/dev). Exceeded limits return `429 Too Many Requests` with `Retry-After` and error code `RATE_LIMITED`.
