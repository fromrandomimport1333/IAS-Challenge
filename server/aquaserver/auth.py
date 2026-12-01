"""Users, passwords and login tokens.

Two roles, as in the report: a "viewer" reads; an "operator" can also send
manual commands and record the real cause of an alert.

Passwords are never stored: only a scrypt hash with a random salt. scrypt is
deliberately slow to compute, which makes guessing passwords from a stolen
database expensive. It comes with Python, so there is nothing extra to install.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from typing import Any, Callable

from .db import Database

ROLES = ("viewer", "operator")

_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 2**14, 8, 1
_dummy_hash: str | None = None


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode(), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P, dklen=32
    )
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, n, r, p, salt_hex, hash_hex = stored.split("$")
    except ValueError:
        return False
    if algo != "scrypt":
        return False
    digest = hashlib.scrypt(
        password.encode(),
        salt=bytes.fromhex(salt_hex),
        n=int(n),
        r=int(r),
        p=int(p),
        dklen=len(hash_hex) // 2,
    )
    # compare_digest takes the same time whatever the answer, so timing
    # does not reveal how much of the hash matched.
    return hmac.compare_digest(digest.hex(), hash_hex)


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _public(row: dict[str, Any]) -> dict[str, Any]:
    return {"id": row["id"], "email": row["email"], "name": row["name"], "role": row["role"]}


class Users:
    def __init__(self, db: Database, token_hours: float, now: Callable[[], float] = time.time):
        self.db = db
        self.token_hours = token_hours
        self.now = now

    def add(self, email: str, name: str, role: str, password: str) -> dict[str, Any]:
        email = email.strip().lower()
        if role not in ROLES:
            raise ValueError(f"role must be one of: {', '.join(ROLES)}")
        if "@" not in email:
            raise ValueError("the email address looks wrong")
        if not name.strip():
            raise ValueError("the name is empty")
        if len(password) < 8:
            raise ValueError("the password must have at least 8 characters")
        if self.db.query_one("SELECT id FROM users WHERE email = ?", (email,)):
            raise ValueError(f"{email} already exists")
        self.db.execute(
            "INSERT INTO users (email, name, role, password_hash, created_at) VALUES (?, ?, ?, ?, ?)",
            (email, name.strip(), role, hash_password(password), self.now()),
        )
        return self.by_email(email)

    def by_email(self, email: str) -> dict[str, Any] | None:
        row = self.db.query_one("SELECT * FROM users WHERE email = ?", (email.strip().lower(),))
        return _public(row) if row else None

    def list(self) -> list[dict[str, Any]]:
        return [_public(r) for r in self.db.query("SELECT * FROM users ORDER BY id")]

    def count(self) -> int:
        return self.db.query_one("SELECT COUNT(*) AS n FROM users")["n"]

    def set_password(self, email: str, password: str) -> None:
        if len(password) < 8:
            raise ValueError("the password must have at least 8 characters")
        user = self.by_email(email)
        if user is None:
            raise ValueError(f"no user {email}")
        self.db.execute(
            "UPDATE users SET password_hash = ? WHERE id = ?", (hash_password(password), user["id"])
        )
        # Old sessions end with the old password.
        self.db.execute("DELETE FROM tokens WHERE user_id = ?", (user["id"],))

    def set_role(self, email: str, role: str) -> None:
        if role not in ROLES:
            raise ValueError(f"role must be one of: {', '.join(ROLES)}")
        user = self.by_email(email)
        if user is None:
            raise ValueError(f"no user {email}")
        self.db.execute("UPDATE users SET role = ? WHERE id = ?", (role, user["id"]))

    def login(self, email: str, password: str) -> dict[str, Any] | None:
        """Return a new token and the user, or None if the email or password is wrong."""
        global _dummy_hash
        row = self.db.query_one("SELECT * FROM users WHERE email = ?", (email.strip().lower(),))
        if row is None:
            # Hash anyway, so an unknown email takes as long as a wrong password.
            if _dummy_hash is None:
                _dummy_hash = hash_password("not-a-real-password")
            verify_password(password, _dummy_hash)
            return None
        if not verify_password(password, row["password_hash"]):
            return None
        now = self.now()
        token = secrets.token_urlsafe(32)
        expires_at = now + self.token_hours * 3600
        self.db.execute("DELETE FROM tokens WHERE expires_at < ?", (now,))  # housekeeping
        self.db.execute(
            "INSERT INTO tokens (token_hash, user_id, expires_at) VALUES (?, ?, ?)",
            (_token_hash(token), row["id"], expires_at),
        )
        return {"token": token, "expires_at": expires_at, "user": _public(row)}

    def logout(self, token: str) -> None:
        self.db.execute("DELETE FROM tokens WHERE token_hash = ?", (_token_hash(token),))

    def user_for_token(self, token: str) -> dict[str, Any] | None:
        row = self.db.query_one(
            "SELECT u.*, t.expires_at FROM tokens t JOIN users u ON u.id = t.user_id "
            "WHERE t.token_hash = ?",
            (_token_hash(token),),
        )
        if row is None or row["expires_at"] < self.now():
            return None
        return _public(row)
