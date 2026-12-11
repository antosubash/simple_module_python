"""Attachment model and validation shared by mail messages."""

from __future__ import annotations

import base64
import re
from collections.abc import Sequence
from typing import Any

from pydantic import ConfigDict, field_serializer, field_validator
from sqlmodel import SQLModel

MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024
# Keeps "Content-ID: <id>" well below the 998-byte SMTP line limit without folding or RFC 2047.
MAX_CONTENT_ID_LENGTH = 255
_MEDIA_TYPE = re.compile(
    r"[A-Za-z0-9][A-Za-z0-9!#$&^_.+-]{0,126}/[A-Za-z0-9][A-Za-z0-9!#$&^_.+-]{0,126}"
)
_ENCODED_WORD = re.compile(r"=\?[^?]+\?[bBqQ]\?[^?]*\?=")


class MailAttachment(SQLModel):
    """An attached file; content is bytes in Python and base64 in durable JSON."""

    model_config = ConfigDict(frozen=True)  # ty: ignore[invalid-assignment]

    filename: str
    content_type: str
    content: bytes
    content_id: str | None = None

    @field_validator("filename")
    @classmethod
    def validate_filename(cls, value: str) -> str:
        if (
            not value
            or value in {".", ".."}
            or any(c in value for c in "/\\")
            or any(ord(c) < 32 or ord(c) == 127 for c in value)
        ):
            raise ValueError(
                "attachment filename must be nonempty with no path separators or control characters"
            )
        return value

    @field_validator("content_type")
    @classmethod
    def validate_content_type(cls, value: str) -> str:
        if not _MEDIA_TYPE.fullmatch(value):
            raise ValueError(
                "attachment content_type must be a valid type/subtype without parameters"
            )
        if value.split("/", 1)[0].lower() in {"message", "multipart"}:
            raise ValueError(
                "attachment structured MIME types (message/*, multipart/*) are not supported"
            )
        return value

    @field_validator("content_id")
    @classmethod
    def validate_content_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if (
            not value
            or len(value) > MAX_CONTENT_ID_LENGTH
            or not value.isascii()
            or any(c in value for c in "<>")
            or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in value)
            or _ENCODED_WORD.search(value)
        ):
            raise ValueError(
                f"attachment content_id must be 1-{MAX_CONTENT_ID_LENGTH} ASCII characters "
                "with no angle brackets, whitespace, control characters, or encoded words"
            )
        return value

    @field_validator("content", mode="before")
    @classmethod
    def decode_content(cls, value: Any) -> Any:
        if isinstance(value, str):
            return base64.b64decode(value, validate=True)
        return value

    @field_serializer("content", when_used="json")
    def encode_content(self, value: bytes) -> str:
        return base64.b64encode(value).decode("ascii")


def validate_unique_content_ids(attachments: Sequence[MailAttachment]) -> None:
    seen: set[str] = set()
    for attachment in attachments:
        if attachment.content_id is None:
            continue
        if attachment.content_id in seen:
            raise ValueError(f"duplicate attachment content_id: {attachment.content_id!r}")
        seen.add(attachment.content_id)
