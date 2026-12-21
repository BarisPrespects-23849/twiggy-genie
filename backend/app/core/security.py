"""Password hashing and bearer-token primitives.

Bearer tokens are opaque random strings. Only their SHA-256 digest is stored, so a database
leak does not leak usable tokens. A fast digest is enough here because the tokens carry 256 bits
of entropy; passwords, which do not, use Argon2id.
"""

import hashlib
import secrets

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

TOKEN_PREFIX = "tg_"  # noqa: S105 - a public prefix, not a secret


def generate_token() -> str:
    return TOKEN_PREFIX + secrets.token_urlsafe(32)


def hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


class Passwords:
    def __init__(self, profile: str = "default") -> None:
        if profile == "fast":
            self._ph = PasswordHasher(time_cost=1, memory_cost=8 * 1024, parallelism=1)
        else:
            self._ph = PasswordHasher()  # argon2id with the library's recommended parameters
        # Verified against when the email is unknown, so both paths cost the same time.
        self._dummy_hash = self._ph.hash(secrets.token_urlsafe(16))

    def hash(self, password: str) -> str:
        return self._ph.hash(password)

    def verify(self, password_hash: str | None, password: str) -> bool:
        try:
            return self._ph.verify(password_hash or self._dummy_hash, password) and password_hash is not None
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            return False

    def needs_rehash(self, password_hash: str) -> bool:
        return self._ph.check_needs_rehash(password_hash)
