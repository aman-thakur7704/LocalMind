"""Generate fresh LocalMind administrator and pepper secrets for .env.

Usage:
    python scripts/bootstrap_admin.py
"""

import secrets
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.core.security import generate_admin_key, hash_admin_key  # noqa: E402


def main() -> None:
    admin_key = generate_admin_key()
    admin_hash = hash_admin_key(admin_key)
    pepper = secrets.token_urlsafe(32)

    print("Add these values to your local .env file (never commit .env):")
    print("-" * 68)
    print(f"LOCALMIND_ADMIN_API_KEY_HASH={admin_hash}")
    print(f"LOCALMIND_API_KEY_PEPPER={pepper}")
    print("-" * 68)
    print("Keep your raw administrator key in a password manager (shown once):")
    print(f"ADMIN_KEY={admin_key}")
    print()
    print("Send it in requests using header: X-Admin-Key: <ADMIN_KEY>")


if __name__ == "__main__":
    main()
