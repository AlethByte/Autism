"""
Device password handling for the file manager.

On first run there's no password set yet, so we generate a random one,
print it once, and store only its hash. This avoids shipping a static
default password that everyone leaves unchanged.
"""

import secrets
from werkzeug.security import generate_password_hash, check_password_hash

import config


def ensure_password_initialized():
    """Create a random device password on first run. Safe to call every
    startup - it's a no-op once a hash already exists."""
    if config.FILE_MANAGER_PASSWORD_HASH_PATH.exists():
        return
    password = secrets.token_urlsafe(9)  # ~12 characters
    config.FILE_MANAGER_PASSWORD_HASH_PATH.write_text(generate_password_hash(password))
    print("=" * 60)
    print(f"[first run] Device password: {password}")
    print("Write this down - you'll need it to open the file manager.")
    print("Change it any time from the Settings page once logged in.")
    print("=" * 60)


def check_password(password: str) -> bool:
    if not config.FILE_MANAGER_PASSWORD_HASH_PATH.exists():
        return False
    stored_hash = config.FILE_MANAGER_PASSWORD_HASH_PATH.read_text()
    return check_password_hash(stored_hash, password)


def set_password(new_password: str):
    config.FILE_MANAGER_PASSWORD_HASH_PATH.write_text(generate_password_hash(new_password))


def get_or_create_secret_key() -> bytes:
    """Flask session signing key. Persisted so sessions survive restarts."""
    path = config.FILE_MANAGER_SECRET_KEY_PATH
    if path.exists():
        return bytes.fromhex(path.read_text())
    key = secrets.token_bytes(32)
    path.write_text(key.hex())
    return key
