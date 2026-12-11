"""MIME structure for inline (Content-ID) attachments sent by SmtpMailSender."""

from __future__ import annotations

from email import policy
from email.parser import BytesParser
from unittest.mock import AsyncMock

import pytest
from mail.delivery.sender import SmtpMailSender
from simple_module_core.mailer.mail import MAX_CONTENT_ID_LENGTH, MailAttachment, MailMessage

pytestmark = pytest.mark.usefixtures("smtp_delivery")


@pytest.fixture
def smtp_send(monkeypatch):
    send = AsyncMock()
    monkeypatch.setattr("aiosmtplib.SMTP.sendmail", send)
    sender = SmtpMailSender("smtp.test", 2525, "user", "pw", "from@test", True)

    async def _send(message: MailMessage):
        await sender.send(message)
        wire = send.call_args.args[2]
        return wire, BytesParser(policy=policy.default).parsebytes(wire)

    return _send


async def test_smtp_inline_attachments_with_text_and_html(smtp_send) -> None:
    _, email = await smtp_send(
        MailMessage(
            "to@test",
            "Hi",
            "Plain body",
            html='<img src="cid:map"><img src="cid:logo">',
            attachments=[
                MailAttachment(
                    filename="map.png",
                    content_type="image/png",
                    content=b"\x89PNG-map",
                    content_id="map",
                ),
                MailAttachment(
                    filename="logo.png",
                    content_type="image/png",
                    content=b"\x89PNG-logo",
                    content_id="logo",
                ),
            ],
        )
    )
    assert email.get_content_type() == "multipart/alternative"
    alt_parts = list(email.iter_parts())
    assert [p.get_content_type() for p in alt_parts] == ["text/plain", "multipart/related"]
    assert alt_parts[0].get_content().strip() == "Plain body"
    assert alt_parts[1].get_param("type") == "text/html"

    related_parts = list(alt_parts[1].iter_parts())
    assert [p.get_content_type() for p in related_parts] == ["text/html", "image/png", "image/png"]
    assert related_parts[0].get_content().strip() == '<img src="cid:map"><img src="cid:logo">'
    assert [
        (p["Content-ID"], p.get_content_disposition(), p.get_filename(), p.get_payload(decode=True))
        for p in related_parts[1:]
    ] == [
        ("<map>", "inline", "map.png", b"\x89PNG-map"),
        ("<logo>", "inline", "logo.png", b"\x89PNG-logo"),
    ]


async def test_smtp_inline_and_regular_attachments_with_text_and_html(smtp_send) -> None:
    _, email = await smtp_send(
        MailMessage(
            "to@test",
            "Hi",
            "Plain body",
            html='<img src="cid:map">',
            attachments=[
                MailAttachment(
                    filename="invite.ics",
                    content_type="text/calendar",
                    content=b"BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n",
                ),
                MailAttachment(
                    filename="map.png",
                    content_type="image/png",
                    content=b"\x89PNG-map",
                    content_id="map",
                ),
            ],
        )
    )
    assert email.get_content_type() == "multipart/mixed"
    mixed_parts = list(email.iter_parts())
    assert [p.get_content_type() for p in mixed_parts] == [
        "multipart/alternative",
        "text/calendar",
    ]

    alt_parts = list(mixed_parts[0].iter_parts())
    assert [p.get_content_type() for p in alt_parts] == ["text/plain", "multipart/related"]
    assert alt_parts[1].get_param("type") == "text/html"
    related_parts = list(alt_parts[1].iter_parts())
    assert [p.get_content_type() for p in related_parts] == ["text/html", "image/png"]
    inline_part = related_parts[1]
    assert inline_part["Content-ID"] == "<map>"
    assert inline_part.get_content_disposition() == "inline"
    assert inline_part.get_filename() == "map.png"
    assert inline_part.get_payload(decode=True) == b"\x89PNG-map"

    regular_part = mixed_parts[1]
    assert regular_part["Content-ID"] is None
    assert regular_part.get_content_disposition() == "attachment"
    assert regular_part.get_filename() == "invite.ics"
    assert regular_part.get_payload(decode=True) == b"BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n"


@pytest.mark.parametrize("with_regular", [False, True])
async def test_smtp_html_only_with_inline_attachments(smtp_send, with_regular) -> None:
    attachments = [
        MailAttachment(
            filename="map.png",
            content_type="image/png",
            content=b"\x89PNG-map",
            content_id="map",
        )
    ]
    if with_regular:
        attachments.append(
            MailAttachment(
                filename="doc.pdf",
                content_type="application/pdf",
                content=b"%PDF-1.4",
            )
        )
    _, email = await smtp_send(
        MailMessage(
            "to@test",
            "Hi",
            "",
            html='<img src="cid:map">',
            attachments=attachments,
        )
    )
    if with_regular:
        assert email.get_content_type() == "multipart/mixed"
        mixed_parts = list(email.iter_parts())
        assert [p.get_content_type() for p in mixed_parts] == [
            "multipart/related",
            "application/pdf",
        ]
        related = mixed_parts[0]
        regular = mixed_parts[1]
        assert regular["Content-ID"] is None
        assert regular.get_content_disposition() == "attachment"
        assert regular.get_filename() == "doc.pdf"
        assert regular.get_payload(decode=True) == b"%PDF-1.4"
    else:
        assert email.get_content_type() == "multipart/related"
        related = email

    assert related.get_param("type") == "text/html"
    related_parts = list(related.iter_parts())
    assert [p.get_content_type() for p in related_parts] == ["text/html", "image/png"]
    assert related_parts[0].get_content().strip() == '<img src="cid:map">'
    inline_part = related_parts[1]
    assert inline_part["Content-ID"] == "<map>"
    assert inline_part.get_content_disposition() == "inline"
    assert inline_part.get_filename() == "map.png"
    assert inline_part.get_payload(decode=True) == b"\x89PNG-map"


async def test_smtp_text_only_with_inline_attachments(smtp_send) -> None:
    _, email = await smtp_send(
        MailMessage(
            "to@test",
            "Hi",
            "Plain body",
            attachments=[
                MailAttachment(
                    filename="map.png",
                    content_type="image/png",
                    content=b"\x89PNG-map",
                    content_id="map",
                ),
                MailAttachment(
                    filename="doc.pdf",
                    content_type="application/pdf",
                    content=b"%PDF-1.4",
                ),
            ],
        )
    )
    assert email.get_content_type() == "multipart/mixed"
    parts = list(email.iter_parts())
    assert [p.get_content_type() for p in parts] == ["text/plain", "image/png", "application/pdf"]
    assert parts[0].get_content().strip() == "Plain body"
    assert parts[1]["Content-ID"] == "<map>"
    assert parts[1].get_content_disposition() == "inline"
    assert parts[1].get_filename() == "map.png"
    assert parts[1].get_payload(decode=True) == b"\x89PNG-map"
    assert parts[2]["Content-ID"] is None
    assert parts[2].get_content_disposition() == "attachment"
    assert parts[2].get_filename() == "doc.pdf"
    assert parts[2].get_payload(decode=True) == b"%PDF-1.4"


async def test_smtp_max_length_content_id_stays_unencoded_on_wire(smtp_send) -> None:
    cid = "a" * MAX_CONTENT_ID_LENGTH
    wire, email = await smtp_send(
        MailMessage(
            "to@test",
            "Hi",
            "",
            html=f'<img src="cid:{cid}">',
            attachments=[
                MailAttachment(
                    filename="map.png",
                    content_type="image/png",
                    content=b"\x89PNG-map",
                    content_id=cid,
                )
            ],
        )
    )
    assert f"Content-ID: <{cid}>\r\n".encode("ascii") in wire
    assert b"=?" not in wire
    assert list(email.iter_parts())[1]["Content-ID"] == f"<{cid}>"


async def test_smtp_empty_text_html_without_inline_keeps_alternative(smtp_send) -> None:
    _, email = await smtp_send(
        MailMessage(
            "to@test",
            "Hi",
            "",
            html="<p>Body</p>",
            attachments=[
                MailAttachment(
                    filename="doc.pdf",
                    content_type="application/pdf",
                    content=b"%PDF-1.4",
                )
            ],
        )
    )
    assert email.get_content_type() == "multipart/mixed"
    mixed_parts = list(email.iter_parts())
    assert [p.get_content_type() for p in mixed_parts] == [
        "multipart/alternative",
        "application/pdf",
    ]
    alt_parts = list(mixed_parts[0].iter_parts())
    assert [p.get_content_type() for p in alt_parts] == ["text/plain", "text/html"]
