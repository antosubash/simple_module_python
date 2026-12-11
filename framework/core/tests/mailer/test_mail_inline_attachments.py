"""Inline (Content-ID) mail attachment validation, serialization, and console logging."""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass

import pytest
from simple_module_core.eventing.durable_events import deserialize_event, serialize_event
from simple_module_core.eventing.events import Event
from simple_module_core.mailer import mail


@dataclass
class InlineConfirmation(Event):
    message: mail.MailMessage


@pytest.mark.parametrize(
    "content_id",
    [None, "map", "logo@example.com", "chart-1_2026.png", "a" * mail.MAX_CONTENT_ID_LENGTH],
)
def test_valid_content_ids(content_id) -> None:
    attachment = mail.MailAttachment(
        filename="map.png", content_type="image/png", content=b"png", content_id=content_id
    )
    assert attachment.content_id == content_id


@pytest.mark.parametrize(
    "content_id",
    [
        "",
        "   ",
        "<map>",
        "<map",
        "map>",
        "map id",
        "map\tid",
        "map\r\nX-Injected: 1",
        "map\n",
        "map\r",
        "map\x00id",
        "map\x7fid",
        "m\u00e4p",
        "=?us-ascii?Q?map?=",
        "=?utf-8?b?bWFw?=",
        "a" * (mail.MAX_CONTENT_ID_LENGTH + 1),
    ],
)
def test_invalid_content_id_is_rejected(content_id) -> None:
    with pytest.raises(ValueError, match="content_id"):
        mail.MailAttachment(
            filename="map.png", content_type="image/png", content=b"png", content_id=content_id
        )


def test_duplicate_content_id_is_rejected_direct_and_durable() -> None:
    first = mail.MailAttachment(
        filename="map.png", content_type="image/png", content=b"png1", content_id="map"
    )
    second = mail.MailAttachment(
        filename="other.png", content_type="image/png", content=b"png2", content_id="map"
    )
    with pytest.raises(ValueError, match="duplicate attachment content_id"):
        mail.MailMessage(
            "a@test", "Hi", "Body", html='<img src="cid:map">', attachments=[first, second]
        )

    payload = {
        "message": {
            "to": "a@test",
            "subject": "Hi",
            "text": "Body",
            "html": '<img src="cid:map">',
            "attachments": [
                {
                    "filename": "map.png",
                    "content_type": "image/png",
                    "content": base64.b64encode(b"png1").decode("ascii"),
                    "content_id": "map",
                },
                {
                    "filename": "other.png",
                    "content_type": "image/png",
                    "content": base64.b64encode(b"png2").decode("ascii"),
                    "content_id": "map",
                },
            ],
        }
    }
    with pytest.raises(ValueError, match="duplicate attachment content_id"):
        deserialize_event(InlineConfirmation, payload)


def test_multiple_regular_attachments_with_none_content_id_allowed() -> None:
    message = mail.MailMessage(
        "a@test",
        "Hi",
        "Body",
        attachments=[
            mail.MailAttachment(filename="a.txt", content_type="text/plain", content=b"a"),
            mail.MailAttachment(filename="b.txt", content_type="text/plain", content=b"b"),
        ],
    )
    assert [a.content_id for a in message.attachments] == [None, None]


def test_durable_round_trip_preserves_content_id_and_legacy_attachment() -> None:
    event = InlineConfirmation(
        mail.MailMessage(
            "a@test",
            "Hi",
            "Body",
            html='<img src="cid:map">',
            attachments=[
                mail.MailAttachment(
                    filename="map.png",
                    content_type="image/png",
                    content=b"\x89PNG",
                    content_id="map",
                ),
                mail.MailAttachment(
                    filename="invite.ics",
                    content_type="text/calendar",
                    content=b"BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n",
                ),
            ],
        )
    )
    payload = json.loads(json.dumps(serialize_event(event)))
    assert payload["message"]["attachments"][0]["content_id"] == "map"
    assert payload["message"]["attachments"][1]["content_id"] is None
    restored = deserialize_event(InlineConfirmation, payload)
    assert restored == event

    # Legacy serialized attachment dicts without a content_id key still deserialize.
    legacy_payload = json.loads(json.dumps(payload))
    del legacy_payload["message"]["attachments"][1]["content_id"]
    restored_legacy = deserialize_event(InlineConfirmation, legacy_payload)
    assert restored_legacy.message.attachments[0].content_id == "map"
    assert restored_legacy.message.attachments[1].content_id is None


@pytest.mark.parametrize("fallback", [False, True])
async def test_console_logs_inline_attachment_with_content_id_without_content(
    caplog, fallback
) -> None:
    attachment = mail.MailAttachment(
        filename="map.png",
        content_type="image/png",
        content=b"SECRET-IMAGE",
        content_id="map",
    )
    sender = mail.current_mail_sender() if fallback else mail.ConsoleMailSender()
    with caplog.at_level("INFO", logger="simple_module.mail"):
        await sender.send(
            mail.MailMessage(
                "a@test", "Hi", "Body", html='<img src="cid:map">', attachments=[attachment]
            )
        )
    assert "map.png" in caplog.text
    assert "12 bytes" in caplog.text
    assert "cid:map" in caplog.text
    assert "SECRET-IMAGE" not in caplog.text
    assert "SECRET-IMAGE" not in repr([vars(r) for r in caplog.records])
