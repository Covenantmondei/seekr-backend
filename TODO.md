## Backend tasks

### Setup (P0) ✅ 
- Repo structure, Docker Compose (API, Postgres, Redis, worker), environment config
- CI for lint and tests
- Alembic migrations and the first schema from the ER diagram
- Consistent error format, API versioning, Swagger docs
- Publish the API contract with example responses so frontend can start

### 1. Auth and users (P0). ✅ 
- Register for applicant, organisation owner and independent recruiter
- Login, logout, JWT access and refresh tokens
- Argon2 password hashing
- Email verification and password reset (token-based, expiring)
- Current user and profile endpoints
- Role and permission dependencies

### 2. Organisations (P0) ✅ 
- Create organisation, edit profile
- Personal organisation for independent recruiters
- Invitations: create, email, accept, expire
- Member list, role change, removal
- Tenant isolation: every query scoped by organisation, with tests

### 3. Jobs (P0) ✅ 
- Create, edit, publish, pause, close
- Required and preferred skills
- Deadline handling and auto-close
- Public listing with search and filters
- Block publishing for unverified or suspended organisations
- Screening on/off and criteria per job

### 4. Applicant profiles and CVs (P0) ✅ 
- Profile, education, work experience, certifications, skills
- Multiple CV uploads with type and size validation
- Secure file storage and access control
- CV versions kept immutable

### 5. Applications (P0) ✅ 
- Apply with a chosen CV and AI consent, block duplicates
- Withdraw until a final decision
- Stage and status changes with history records
- Recruiter search, filter, shortlist, reject
- Application detail with CV, profile and history

### 6. AI screening (P1) ✅ 
- Celery and Redis workers with retries and task status
- CV text extraction (PDF and DOCX)
- AI service layer wrapping Gemini, so the provider can change
- Structured prompt and response validation
- Treat CV text as untrusted input (prompt injection)
- Store evaluation: score, skills, gaps, summary, recommendation, model, prompt version, criteria used
- Failure state and retry, with manual review still possible
- Notify the recruiter when done
- Recruiter override recorded

7. Human interviews (P1) ✅ 
Schedule, reschedule, cancel
Assign interviewers from organisation members
Type, time, location or link, instructions
Google connection: OAuth flow for recruiters to connect their Google account, with encrypted token storage and refresh handling
Auto Meet link: creating a video interview creates a Google Calendar event with a Meet link and invites the applicant and interviewers. Rescheduling updates the event, and cancelling deletes it.
Fallback: if Google isn't connected or the API fails, the recruiter can paste a link manually. Scheduling never blocks on Google.
Feedback and recommendation per interviewer
Interview status tracking

### 8. Notifications (P1) ✅ 
- In-app notification records, list, mark as read
- Email sending through a background task
- Triggers: submitted, shortlisted, rejected, interview scheduled or rescheduled, status change

### 9. Platform admin (P1) done ✅ 
- List organisations
- Verify and suspend
- Admin-only access

### 10. Reporting (P2) ✅ 
- Vacancies and active vacancies per organisation
- Applications per job
- Applicants per stage

### 11. Hardening and delivery (P0) ✅
- Audit logs for key actions
- Tenant isolation, permission and regression tests
- Rate limiting on auth endpoints
- Deploy with Nginx, HTTPS, backups and logging (FastAPI Cloud guide & hardening)
- README, environment guide and demo data

### Suggested order
1. Setup, auth, organisations
2. Jobs, profiles, CVs, applications
3. AI screening, interviews, notifications
4. Admin, reporting, deployment, hardening