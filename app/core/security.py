"""Cryptographic key generation, hashing, verification, and secret redaction."""

import hashlib
import hmac
import re
import secrets
from typing import Iterable

from app.core.config import Settings

API_KEY_PREFIX = "lm_sk_"
ADMIN_KEY_PREFIX = "lm_admin_"

# Patterns redacted from application logs to prevent credential leaks.
_REDACTION_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"lm_sk_[A-Za-z0-9_-]+"), "lm_sk_[REDACTED]"),
    (re.compile(r"lm_admin_[A-Za-z0-9_-]+"), "lm_admin_[REDACTED]"),
    (
        re.compile(r"(?i)(authorization[\"']?\s*[:=]\s*[\"']?bearer\s+)[^\s\"',}]+"),
        r"\1[REDACTED]",
    ),
    (
        re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]+"),
        r"\1[REDACTED]",
    ),
    (
        re.compile(r"(?i)(x-admin-key[\"']?\s*[:=]\s*[\"']?)[^\s\"',}]+"),
        r"\1[REDACTED]",
    ),
)


def generate_api_key() -> tuple[str, str]:
    """Generate a cryptographically secure client API key and non-secret prefix.

    Returns:
        (raw_api_key, key_prefix) — raw_api_key has 256 bits of secret entropy
        and must be shown to the administrator only once.
    """
    short_id = secrets.token_hex(4)
    secret_part = secrets.token_urlsafe(32)
    prefix = f"{API_KEY_PREFIX}{short_id}"
    return f"{prefix}_{secret_part}", prefix


def generate_admin_key() -> str:
    """Generate a cryptographically secure administrator API key."""
    return f"{ADMIN_KEY_PREFIX}{secrets.token_urlsafe(32)}"


def hash_api_key(raw_key: str, pepper: str = "") -> str:
    """Hash a client API key using HMAC-SHA256 (if peppered) or SHA-256."""
    key_bytes = raw_key.encode("utf-8")
    if pepper:
        return hmac.new(pepper.encode("utf-8"), key_bytes, hashlib.sha256).hexdigest()
    return hashlib.sha256(key_bytes).hexdigest()


def hash_admin_key(raw_key: str) -> str:
    """Return the SHA-256 hex digest of an administrator key."""
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def verify_api_key_hash(raw_key: str, stored_hash: str, pepper: str = "") -> bool:
    """Constant-time verification of a client API key against its stored hash."""
    computed = hash_api_key(raw_key, pepper=pepper)
    return hmac.compare_digest(computed, stored_hash)


def verify_admin_key(candidate: str | None, settings: Settings) -> tuple[bool, bool]:
    """Verify an administrator credential using constant-time comparison.

    Returns:
        (is_configured, is_valid)
    """
    if not settings.is_admin_configured:
        return False, False
    if not candidate or not candidate.strip():
        return True, False

    candidate_clean = candidate.strip()
    candidate_digest = hash_admin_key(candidate_clean)

    # Prefer hash comparison; hashing both sides also masks secret length.
    if settings.admin_api_key_hash:
        expected_digest = settings.admin_api_key_hash.strip().lower()
        return True, hmac.compare_digest(candidate_digest, expected_digest)

    expected_digest = hash_admin_key(settings.admin_api_key)
    return True, hmac.compare_digest(candidate_digest, expected_digest)


def extract_bearer_token(authorization_header: str | None) -> str | None:
    """Strictly parse a `Bearer <token>` Authorization header."""
    if not authorization_header:
        return None
    parts = authorization_header.strip().split(" ")
    if len(parts) != 2:
        return None
    scheme, token = parts
    if scheme.lower() != "bearer":
        return None
    if not token or any(ch.isspace() or ord(ch) < 32 for ch in token):
        return None
    return token


def is_client_api_key_format(token: str) -> bool:
    """Quick structural check for client API keys."""
    if not token.startswith(API_KEY_PREFIX):
        return False
    if len(token) < 24 or len(token) > 256:
        return False
    return all(ch.isalnum() or ch in {"_", "-"} for ch in token)


def redact_sensitive_text(text: str, extra_secrets: Iterable[str] = ()) -> str:
    """Scrub API keys, bearer tokens, and configured secrets from log strings."""
    if not text:
        return text
    sanitized = text
    for pattern, replacement in _REDACTION_PATTERNS:
        sanitized = pattern.sub(replacement, sanitized)
    for secret in extra_secrets:
        if secret and len(secret) >= 6 and secret in sanitized:
            sanitized = sanitized.replace(secret, "[REDACTED]")
    return sanitized
