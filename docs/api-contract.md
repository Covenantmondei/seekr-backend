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
    "is_platform_admin": false,
    "created_at": "2026-12-21T19:00:00Z",
    "updated_at": "2026-12-21T19:00:00Z"
  },
  "tokens": {
    "access_token": "<jwt>",
    "refresh_token": "<jwt>",
    "token_type": "bearer",
    "expires_in": 1800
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
  "created_at": "2026-12-21T19:00:00Z",
  "updated_at": "2026-12-21T19:05:00Z",
  "has_applicant_profile": true,
  "applicant_profile_id": "1d4c9a11-7a99-4a1a-b2d1-6f3e8c0b4a22",
  "organisations": []
}
```

### `PATCH /api/users/me` *(Bearer auth required)*
**Request:** `{ "full_name": "Ada Byron", "phone": "+447700900999" }`  
**Response `200`:** `UserResponse`

### `POST /api/users/me/change-password` *(Bearer auth required)*
Verifies current password, revokes all active refresh tokens, and returns a new token pair.

**Request:** `{ "current_password": "Password123!", "new_password": "NewPassword456!" }`  
**Response `200`:** `TokenPairResponse`
