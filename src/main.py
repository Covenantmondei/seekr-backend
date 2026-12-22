import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import APIRouter, FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.utils import get_openapi

from core.config import get_settings
from core.exceptions import register_exception_handlers, request_id_ctx
from core.models import load_all_models
from routers.accounts import auth, users
from routers.health import router as health_router

load_all_models()

OPENAPI_TAGS = [
    {"name": "Health", "description": "Service and database health checks."},
    {
        "name": "Auth",
        "description": "Registration, JWT login/refresh, logout, and OTP-based password reset.",
    },
    {"name": "Users", "description": "Authenticated user profile management."},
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
        try:
            response = await call_next(request)
        finally:
            request_id_ctx.reset(token)
        response.headers["X-Request-ID"] = req_id
        return response

    register_exception_handlers(app)

    api_router = APIRouter(prefix=settings.api_prefix)
    api_router.include_router(health_router)
    api_router.include_router(auth.router)
    api_router.include_router(users.router)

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
