
import hashlib
import secrets


TOKEN_BYTES = 48


def generate_token() -> str:
    """Generate a high-entropy opaque token."""

    return secrets.token_urlsafe(TOKEN_BYTES)


def hash_token(token: str) -> str:
    """Return the SHA-256 digest stored in the database."""

    return hashlib.sha256(token.encode("utf-8")).hexdigest()
