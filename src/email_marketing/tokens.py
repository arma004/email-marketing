"""Signed links. Whoever changes a character of such a link gets nothing."""

from __future__ import annotations

from typing import Any

from itsdangerous import BadData, URLSafeSerializer, URLSafeTimedSerializer

from email_marketing.settings import SettingsError, credential


class TokenError(Exception):
    """The link was changed, is incomplete or too old."""


def _key() -> str:
    key = credential("SECRET_KEY")
    if len(key) < 32:
        raise SettingsError("EMAIL_MARKETING_SECRET_KEY needs at least 32 characters")
    return key


def create(purpose: str, data: Any) -> str:
    """The purpose is part of the signature, so a link for one thing never works for another."""
    return URLSafeSerializer(_key(), salt=f"email-marketing.{purpose}").dumps(data)


def read(purpose: str, token: str) -> Any:
    try:
        return URLSafeSerializer(_key(), salt=f"email-marketing.{purpose}").loads(token)
    except BadData:
        raise TokenError from None


def create_timed(purpose: str, data: Any) -> str:
    return URLSafeTimedSerializer(_key(), salt=f"email-marketing.{purpose}").dumps(data)


def read_timed(purpose: str, token: str, max_seconds: int) -> Any:
    try:
        return URLSafeTimedSerializer(_key(), salt=f"email-marketing.{purpose}").loads(token, max_age=max_seconds)
    except BadData:
        raise TokenError from None
