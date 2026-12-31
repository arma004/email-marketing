"""Logins of the administration: passwords, second factor, sessions and invitations."""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
import time
from datetime import timedelta
from typing import Any

from cryptography.fernet import Fernet, InvalidToken
from pymysql.connections import Connection

from email_marketing import tokens
from email_marketing.database import execute, insert, now, row
from email_marketing.settings import credential, is_address

MIN_LENGTH = 12
IDLE, LONGEST = timedelta(hours=12), timedelta(days=7)
INVITE_SECONDS = 48 * 3600
_COST = {"n": 2**15, "r": 8, "p": 1, "maxmem": 64 * 1024 * 1024}
ROLES = ("viewer", "editor", "admin")


class AuthError(Exception):
    """The message is shown to the user."""


# Passwords


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, dklen=32, **_COST)
    return f"scrypt${salt.hex()}${digest.hex()}"


def check_password(password: str, stored: str) -> bool:
    _, salt, digest = stored.split("$")
    given = hashlib.scrypt(password.encode()[:1024], salt=bytes.fromhex(salt), dklen=32, **_COST)
    return hmac.compare_digest(given.hex(), digest)


# Compared for unknown addresses, so that the time of the answer does not tell who has a login
_NOBODY = hash_password(secrets.token_hex(16))


def check_new_password(password: str, email: str) -> None:
    if len(password) < MIN_LENGTH:
        raise AuthError("The password needs at least 12 characters")
    if len(password) > 256:
        raise AuthError("The password is too long")
    if len(set(password)) < 5 or email.split("@")[0].lower() in password.lower():
        raise AuthError("The password is too easy to guess")


# Second factor (TOTP, RFC 6238)


def _box() -> Fernet:
    key = hashlib.sha256(b"email-marketing.totp:" + credential("SECRET_KEY").encode()).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def new_totp_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode()


def lock_secret(secret: str) -> bytes:
    return _box().encrypt(secret.encode())


def totp(secret: str, step: int) -> str:
    digest = hmac.new(base64.b32decode(secret), struct.pack(">Q", step), hashlib.sha1).digest()
    start = digest[-1] & 15
    return f"{(struct.unpack('>I', digest[start : start + 4])[0] & 0x7FFFFFFF) % 1_000_000:06d}"


def check_totp(secret: str, code: str, last_step: int | None = None) -> int | None:
    """Returns the time step of a right code. A code works only once."""
    code = code.replace(" ", "")
    current = int(time.time()) // 30
    for step in (current - 1, current, current + 1):
        if (last_step is None or step > last_step) and hmac.compare_digest(totp(secret, step).encode(), code.encode()):
            return step
    return None


# Login


def login(connection: Connection, email: str, password: str, code: str) -> tuple[dict[str, Any] | None, bool]:
    """Returns the user, or whether only the second factor is missing."""
    user = row(connection, "SELECT * FROM users WHERE email = %s AND active = 1", email.strip().lower())
    right = check_password(password, user["password_hash"] if user else _NOBODY)
    if user is None or not right:
        return None, False
    if user["totp_secret"]:
        if not code:
            return None, True
        try:
            secret = _box().decrypt(bytes(user["totp_secret"])).decode()
        except InvalidToken:
            return None, True
        step = check_totp(secret, code, user["totp_last_step"])
        # Changes nothing if another request used the same code a moment ago
        if step is None or not execute(
            connection,
            "UPDATE users SET totp_last_step = %s WHERE id = %s AND (totp_last_step IS NULL OR totp_last_step < %s)",
            step,
            user["id"],
            step,
        ):
            return None, True
    return user, False


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def start_session(connection: Connection, user_id: int) -> str:
    """Returns the token for the cookie. The database only knows its hash."""
    token = secrets.token_urlsafe(32)
    execute(
        connection,
        "INSERT INTO sessions (token_hash, user_id, csrf, created_at, seen_at) VALUES (%s, %s, %s, %s, %s)",
        _hash(token),
        user_id,
        secrets.token_urlsafe(32),
        now(),
        now(),
    )
    return token


def session(connection: Connection, token: str) -> dict[str, Any] | None:
    found = row(
        connection,
        "SELECT s.token_hash, s.csrf, s.created_at, s.seen_at, u.id, u.email, u.role, u.language,"
        " u.totp_secret IS NOT NULL AS has_totp FROM sessions s JOIN users u ON u.id = s.user_id"
        " WHERE s.token_hash = %s AND u.active = 1",
        _hash(token),
    )
    if found is None:
        return None
    if now() - found["seen_at"] > IDLE or now() - found["created_at"] > LONGEST:
        execute(connection, "DELETE FROM sessions WHERE token_hash = %s", found["token_hash"])
        connection.commit()
        return None
    if now() - found["seen_at"] > timedelta(minutes=5):
        execute(connection, "UPDATE sessions SET seen_at = %s WHERE token_hash = %s", now(), found["token_hash"])
        connection.commit()
    return found


def end_sessions(connection: Connection, user_id: int, keep: str = "") -> None:
    execute(connection, "DELETE FROM sessions WHERE user_id = %s AND token_hash <> %s", user_id, keep)


# Invitations


def invite(connection: Connection, email: str, role: str) -> str:
    """Creates a user without a password, or resets one. The returned token sets the password once."""
    email = email.strip().lower()
    if not is_address(email):
        raise AuthError("Please check the mail address")
    if role not in ROLES:
        raise AuthError("Unknown role")
    user = row(connection, "SELECT id FROM users WHERE email = %s", email)
    # An unusable password. Its hash is part of the token, so the token stops working after it was used.
    marker = hash_password(secrets.token_hex(32))
    if user:
        execute(
            connection,
            "UPDATE users SET password_hash = %s, role = %s, active = 1, totp_secret = NULL WHERE id = %s",
            marker,
            role,
            user["id"],
        )
        end_sessions(connection, user["id"])
        number = user["id"]
    else:
        number = insert(connection, "users", email=email, password_hash=marker, role=role)
    return tokens.create_timed("invite", [number, _hash(marker)])


def invited(connection: Connection, token: str) -> dict[str, Any]:
    number, marker = tokens.read_timed("invite", token, INVITE_SECONDS)
    user = row(connection, "SELECT * FROM users WHERE id = %s AND active = 1", number)
    if user is None or _hash(user["password_hash"]) != marker:
        raise tokens.TokenError
    return user


def set_password(connection: Connection, user_id: int, password: str, keep: str = "") -> None:
    execute(connection, "UPDATE users SET password_hash = %s WHERE id = %s", hash_password(password), user_id)
    end_sessions(connection, user_id, keep)
