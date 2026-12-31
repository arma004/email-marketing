"""Pictures for mails. They get random names, and only their content decides what they are."""

from __future__ import annotations

import secrets
from pathlib import Path

FOLDER = Path("media")
MAX_BYTES = 5 * 1024 * 1024
_KINDS = {b"\x89PNG\r\n\x1a\n": "png", b"\xff\xd8\xff": "jpg", b"GIF87a": "gif", b"GIF89a": "gif"}


def kind(content: bytes) -> str | None:
    if content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return "webp"
    return next((name for start, name in _KINDS.items() if content.startswith(start)), None)


def save(content: bytes) -> str | None:
    """Stores a picture and returns its new name, or None if it is no picture."""
    ending = kind(content)
    if ending is None or len(content) > MAX_BYTES:
        return None
    # A new name, so that nothing of the original name gets into a path or a mail
    name = f"{secrets.token_hex(16)}.{ending}"
    FOLDER.mkdir(exist_ok=True)
    (FOLDER / name).write_bytes(content)
    return name
