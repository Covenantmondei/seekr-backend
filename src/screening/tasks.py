import uuid

from core.celery_app import celery_app
from core.config import get_settings
from core.database import SessionLocal
from screening.ai.base import RetryableAIError
from screening.service import run_cv_evaluation


@celery_app.task(
    bind=True,
    name="screening.screen_application_cv",
    max_retries=3,
)
def screen_application_cv(self, evaluation_id: str) -> dict[str, str]:
    settings = get_settings()
    max_retries = settings.screening_max_retries
    self.max_retries = max_retries
    is_final_attempt = self.request.retries >= max_retries

    db = SessionLocal()
    try:
        try:
            evaluation = run_cv_evaluation(
                db,
                uuid.UUID(evaluation_id),
                raise_on_retryable=not is_final_attempt,
                is_final_attempt=is_final_attempt,
            )
        except RetryableAIError as exc:
            countdown = 10 * (2**self.request.retries)
            raise self.retry(exc=exc, countdown=countdown) from exc
    finally:
        db.close()

    return {
        "evaluation_id": evaluation_id,
        "status": evaluation.status.value if evaluation else "not_found",
    }
