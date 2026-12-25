import logging
import sys
import time
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from fastapi import APIRouter, FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.utils import get_openapi

_SRC_DIR = str(Path(__file__).resolve().parent / "src")
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from core.config import get_settings  # noqa: E402
from core.exceptions import register_exception_handlers, request_id_ctx  # noqa: E402
from core.models import load_all_models  # noqa: E402
from core.rate_limit import get_client_ip  # noqa: E402
from routers.accounts import auth, users  # noqa: E402
from routers.admin import organisations as admin_orgs  # noqa: E402
from routers.applicants import profile as applicant_profile  # noqa: E402
from routers.applicants import resumes as applicant_resumes  # noqa: E402
from routers.applications import applicant as applications_applicant  # noqa: E402
from routers.applications import recruiter as applications_recruiter  # noqa: E402
from routers.audit import audit_logs as audit_routes  # noqa: E402
from routers.health import router as health_router  # noqa: E402
from routers.integrations import google as google_integration  # noqa: E402
from routers.interviews import applicant as interviews_applicant  # noqa: E402
from routers.interviews import feedback as interviews_feedback  # noqa: E402
from routers.interviews import manage as interviews_manage  # noqa: E402
from routers.jobs import manage as jobs_manage  # noqa: E402
from routers.jobs import public as jobs_public  # noqa: E402
from routers.notifications import notifications as notifications_routes  # noqa: E402
from routers.organisations import invitations as org_invitations  # noqa: E402
from routers.organisations import members as org_members  # noqa: E402
from routers.organisations import organisations as org_routes  # noqa: E402
from routers.reporting import reports as reporting_routes  # noqa: E402
from routers.screening import evaluations as screening_evaluations  # noqa: E402

load_all_models()

request_logger = logging.getLogger("seekr.requests")

OPENAPI_TAGS = [
    {"name": "Health", "description": "Service and database health checks."},
    {
        "name": "Auth",
        "description": "Registration, JWT login/refresh, logout, and OTP-based password reset.",
    },
    {"name": "Users", "description": "Authenticated user profile management."},
    {"name": "Organisations", "description": "Create and manage organisation workspaces."},
    {"name": "Members", "description": "Organisation membership, roles, and removal."},
    {"name": "Invitations", "description": "Invite team members and accept invitations."},
    {"name": "Jobs", "description": "Organisation-scoped job management and AI screening config."},
    {"name": "Public Jobs", "description": "Public job board search, details, and skills."},
    {
        "name": "Applicants",
        "description": (
            "Applicant profiles, education, work experience, certifications, and skills."
        ),
    },
    {"name": "Resumes", "description": "Immutable CV uploads, versioning, and soft delete."},
    {"name": "Applications", "description": "Job applications, ATS statuses, and review history."},
    {
        "name": "AI Screening",
        "description": "AI-assisted CV screening reports, retries, and recruiter overrides.",
    },
    {
        "name": "Google Integration",
        "description": "OAuth connection for Google Calendar and auto-generated Meet links.",
    },
    {
        "name": "Interviews",
        "description": "Human interview scheduling, interviewer assignments, and feedback.",
    },
    {"name": "Notifications", "description": "In-app notifications and unread tracking."},
    {"name": "Platform Admin", "description": "Verify and suspend organisations (admin only)."},
    {"name": "Reporting", "description": "Organisation vacancy and application pipeline metrics."},
    {"name": "Audit Logs", "description": "Audit trail for key security and workflow actions."},
]


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        description=(
            "Multi-tenant Recruitment Management System (RMS) backend API. "
            "Supports applicants, organisations, independent recruiters, ATS tracking, "
            "AI-assisted CV screening, and human interviews."
        ),
        openapi_tags=OPENAPI_TAGS,
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def attach_request_id(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        req_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex
        token = request_id_ctx.set(req_id)
        started = time.perf_counter()
        client_ip = get_client_ip(request)
        try:
            response = await call_next(request)
        except Exception:
            duration_ms = round((time.perf_counter() - started) * 1000, 2)
            request_logger.error(
                "request_failed method=%s path=%s duration_ms=%s request_id=%s client_ip=%s",
                request.method,
                request.url.path,
                duration_ms,
                req_id,
                client_ip,
            )
            raise
        finally:
            request_id_ctx.reset(token)
        duration_ms = round((time.perf_counter() - started) * 1000, 2)
        request_logger.info(
            "request_completed method=%s path=%s status=%s duration_ms=%s "
            "request_id=%s client_ip=%s",
            request.method,
            request.url.path,
            response.status_code,
            duration_ms,
            req_id,
            client_ip,
        )
        response.headers["X-Request-ID"] = req_id
        return response

    register_exception_handlers(app)

    api_router = APIRouter(prefix=settings.api_prefix)
    api_router.include_router(health_router)
    api_router.include_router(auth.router)
    api_router.include_router(users.router)
    # Register static invitation accept route before /organisations/{org_id}.
    api_router.include_router(org_invitations.accept_router)
    api_router.include_router(org_routes.router)
    api_router.include_router(org_members.router)
    api_router.include_router(org_invitations.router)
    api_router.include_router(jobs_manage.router)
    api_router.include_router(jobs_public.router)
    api_router.include_router(applicant_profile.router)
    api_router.include_router(applicant_resumes.router)
    api_router.include_router(applications_applicant.apply_router)
    api_router.include_router(applications_applicant.router)
    api_router.include_router(applications_recruiter.router)
    api_router.include_router(screening_evaluations.router)
    api_router.include_router(google_integration.router)
    api_router.include_router(interviews_manage.router)
    api_router.include_router(interviews_feedback.router)
    api_router.include_router(interviews_applicant.router)
    api_router.include_router(notifications_routes.router)
    api_router.include_router(admin_orgs.router)
    api_router.include_router(reporting_routes.router)
    api_router.include_router(audit_routes.admin_router)
    api_router.include_router(audit_routes.org_router)

    app.include_router(api_router)

    def custom_openapi() -> dict[str, Any]:
        if app.openapi_schema:
            return app.openapi_schema
        schema = get_openapi(
            title=app.title,
            version=app.version,
            description=app.description,
            routes=app.routes,
            tags=OPENAPI_TAGS,
        )
        security_schemes = schema.setdefault("components", {}).setdefault("securitySchemes", {})
        security_schemes.setdefault("HttpJwtAuth", {"type": "http", "scheme": "bearer"})
        security_schemes.setdefault("PermissionAuth", {"type": "http", "scheme": "bearer"})
        app.openapi_schema = schema
        return schema

    app.openapi = custom_openapi
    return app


app = create_app()
