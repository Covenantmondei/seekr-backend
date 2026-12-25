import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from accounts.dependencies import require_org_role
from core.dependencies import get_db
from core.responses import COMMON_ERROR_RESPONSES
from jobs.models import JobStatus
from organisations.models import OrganisationMember, OrganisationRole
from reporting import service
from reporting.schemas import JobReportBreakdown, OrganisationReportOverview

router = APIRouter(
    prefix="/organisations/{org_id}/reports",
    tags=["Reporting"],
    responses=COMMON_ERROR_RESPONSES,
)

REPORT_ROLES = (OrganisationRole.OWNER, OrganisationRole.ADMIN, OrganisationRole.RECRUITER)


@router.get(
    "/overview",
    response_model=OrganisationReportOverview,
    summary="Get organisation vacancy and application stage statistics",
)
def organisation_overview(
    org_id: uuid.UUID,
    job_status: JobStatus | None = Query(default=None, alias="status"),
    _member: OrganisationMember = Depends(require_org_role(*REPORT_ROLES)),
    db: Session = Depends(get_db),
) -> OrganisationReportOverview:
    return service.get_organisation_overview(db, org_id, job_status_filter=job_status)


@router.get(
    "/jobs/{job_id}",
    response_model=JobReportBreakdown,
    summary="Get application stage breakdown for a single job",
)
def job_report(
    org_id: uuid.UUID,
    job_id: uuid.UUID,
    _member: OrganisationMember = Depends(require_org_role(*REPORT_ROLES)),
    db: Session = Depends(get_db),
) -> JobReportBreakdown:
    return service.get_job_report(db, org_id, job_id)
