import os
import re
from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

# Ensure test settings are active before importing app/config.
os.environ["ENVIRONMENT"] = "test"
os.environ["DEBUG"] = "false"
os.environ["JWT_SECRET_KEY"] = "test-secret-key-at-least-32-characters-long"

from core.database import Base, register_sqlite_pragmas
from core.dependencies import get_db, get_mailer
from core.email import EmailMessage
from core.models import load_all_models
from main import create_app

load_all_models()


class CapturingMailer:
    def __init__(self) -> None:
        self.messages: list[EmailMessage] = []

    def send(self, message: EmailMessage) -> None:
        self.messages.append(message)

    def extract_last_token(self, *, to: str | None = None) -> str:
        candidates = [m for m in self.messages if to is None or m.to == to]
        assert candidates, f"No email captured for {to!r}"
        body = candidates[-1].body
        match = re.search(r"token:\s*([A-Za-z0-9_\-]+)", body)
        assert match, f"No token found in email body:\n{body}"
        return match.group(1)

    def extract_last_otp(self, *, to: str | None = None) -> str:
        candidates = [m for m in self.messages if to is None or m.to == to]
        assert candidates, f"No email captured for {to!r}"
        body = candidates[-1].body
        match = re.search(r"code is:\s*(\d+)", body)
        assert match, f"No OTP found in email body:\n{body}"
        return match.group(1)


@pytest.fixture()
def test_db_session(tmp_path: Path) -> Generator[Session]:
    db_file = tmp_path / "test_seekr.db"
    engine = create_engine(
        f"sqlite:///{db_file}",
        connect_args={"check_same_thread": False},
        future=True,
    )
    register_sqlite_pragmas(engine)
    Base.metadata.create_all(bind=engine)
    testing_session_local = sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )
    session = testing_session_local()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture()
def mailer() -> CapturingMailer:
    return CapturingMailer()


@pytest.fixture()
def client(
    test_db_session: Session,
    mailer: CapturingMailer,
) -> Generator[TestClient]:
    app = create_app()

    def _override_get_db() -> Generator[Session]:
        yield test_db_session

    def _override_get_mailer() -> CapturingMailer:
        return mailer

    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_mailer] = _override_get_mailer

    with TestClient(app) as test_client:
        yield test_client

    app.dependency_overrides.clear()
