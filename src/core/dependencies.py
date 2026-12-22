from collections.abc import Generator

from sqlalchemy.orm import Session

from core.database import SessionLocal
from core.email import EmailSender, get_email_sender
from core.storage import FileStorage, get_file_storage


def get_db() -> Generator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def get_mailer() -> EmailSender:
    return get_email_sender()


def get_storage() -> FileStorage:
    return get_file_storage()
