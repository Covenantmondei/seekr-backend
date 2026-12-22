from collections.abc import Generator

from sqlalchemy.orm import Session

from core.database import SessionLocal
from core.email import EmailSender, get_email_sender


def get_db() -> Generator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def get_mailer() -> EmailSender:
    return get_email_sender()
