from cryptography.fernet import Fernet, InvalidToken

from core.config import get_settings
from core.exceptions import BadRequestError


def _get_fernet(key: str | None = None) -> Fernet:
    raw_key = (key if key is not None else get_settings().token_encryption_key).strip()
    if not raw_key:
        raise BadRequestError(
            "TOKEN_ENCRYPTION_KEY is not configured.",
            code="ENCRYPTION_NOT_CONFIGURED",
        )
    try:
        return Fernet(raw_key.encode("utf-8"))
    except (ValueError, TypeError) as exc:
        raise BadRequestError(
            "TOKEN_ENCRYPTION_KEY is invalid; expected a Fernet base64 key.",
            code="ENCRYPTION_KEY_INVALID",
        ) from exc


def encrypt_secret(plaintext: str, *, key: str | None = None) -> str:
    fernet = _get_fernet(key)
    return fernet.encrypt(plaintext.encode("utf-8")).decode("utf-8")


def decrypt_secret(ciphertext: str, *, key: str | None = None) -> str:
    fernet = _get_fernet(key)
    try:
        return fernet.decrypt(ciphertext.encode("utf-8")).decode("utf-8")
    except InvalidToken as exc:
        raise BadRequestError(
            "Failed to decrypt stored credential token.",
            code="TOKEN_DECRYPTION_FAILED",
        ) from exc
