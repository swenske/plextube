"""Password hashing, secret encryption and session cookies."""

from __future__ import annotations

import base64
import hashlib

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from cryptography.fernet import Fernet, InvalidToken
from itsdangerous import BadSignature, URLSafeTimedSerializer

_hasher = PasswordHasher()
SESSION_MAX_AGE = 14 * 24 * 3600


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except VerifyMismatchError:
        return False
    except Exception:
        return False


class Crypto:
    """Fernet encryption of stored secrets (Plex tokens...), keyed from the app secret."""

    def __init__(self, secret_key: str):
        digest = hashlib.sha256(("plextube-secrets:" + secret_key).encode()).digest()
        self._fernet = Fernet(base64.urlsafe_b64encode(digest))
        self._signer = URLSafeTimedSerializer(secret_key, salt="plextube-session")

    def encrypt(self, value: str) -> str:
        return self._fernet.encrypt(value.encode()).decode()

    def decrypt(self, token: str) -> str:
        try:
            return self._fernet.decrypt(token.encode()).decode()
        except InvalidToken as exc:
            raise ValueError("cannot decrypt stored secret (secret key changed?)") from exc

    def sign_session(self, user_id: int) -> str:
        return self._signer.dumps({"uid": user_id})

    def read_session(self, cookie: str | None) -> int | None:
        if not cookie:
            return None
        try:
            data = self._signer.loads(cookie, max_age=SESSION_MAX_AGE)
        except BadSignature:
            return None
        return int(data.get("uid")) if isinstance(data, dict) and "uid" in data else None
