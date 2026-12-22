import re
import secrets

from sqlalchemy import select
from sqlalchemy.orm import Session

from organisations.models import Organisation


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug or "organisation"


def generate_unique_org_slug(db: Session, name: str) -> str:
    base = slugify(name)[:200]
    candidate = base
    while db.scalar(select(Organisation.id).where(Organisation.slug == candidate)) is not None:
        candidate = f"{base}-{secrets.token_hex(3)}"
    return candidate
