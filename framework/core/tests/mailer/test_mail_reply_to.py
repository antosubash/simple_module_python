"""Per-message reply addresses survive transports and durable delivery (#1025)."""

import json
from dataclasses import dataclass

import pytest
from simple_module_core.eventing.durable_events import deserialize_event, serialize_event
from simple_module_core.eventing.events import Event
from simple_module_core.mailer import mail


@dataclass
class BookingConfirmed(Event):
    message: mail.MailMessage


@pytest.mark.parametrize(
    "address",
    [
        "",
        "not-an-address",
        "guide@",
        "guide@bad domain",
        "jäne@example.com",
        "guide@example.com, other@example.com",
        "guide@example.com; other@example.com",
        '"Doe, Jane" <guide@example.com>, Other <other@example.com>',
        "Guides: guide@example.com;",
        "Guide <guide@example.com>\r\nBcc: other@example.com",
        '"Guide\nName" <guide@example.com>',
        "guide@example.com\r\nBcc: other@example.com",
        "guide@example.com\rBcc: other@example.com",
        "guide@example.com\nBcc: other@example.com",
        "guide@example.com\x00",
    ],
)
def test_reply_to_rejects_invalid_addresses_and_header_injection(address) -> None:
    with pytest.raises(ValueError, match="reply_to"):
        mail.MailMessage("visitor@example.com", "Booking", "Confirmed", reply_to=address)


@pytest.mark.parametrize(
    "address",
    [
        "",
        "guide@",
        "guide@example.com, other@example.com",
        "guide@example.com;other@example.com",
        "Guides: guide@example.com;",
        "guide@example.com\nBcc: other@example.com",
        "guide@example.com\x00",
        ',\\,([)"',
        " : ;[a;",
    ],
)
def test_to_must_be_exactly_one_mailbox(address) -> None:
    with pytest.raises(ValueError, match=r"^to must be one email address"):
        mail.MailMessage(address, "Booking", "Confirmed")


@pytest.mark.parametrize(
    "address", ["guide@example.com", "Guide <guide@example.com>", "jäne@example.com"]
)
def test_to_accepts_one_mailbox(address) -> None:
    assert mail.MailMessage(address, "Booking", "Confirmed").to == address


NOT_PLAIN_HOSTS = [
    "user@=?utf-8?q?a=2Ecom=2Cevil=40x=2Ecom?=",
    "u@=?utf-8?q?ok=2Ecom=3E=2C_=3Cevil=40x=2Ecom?=",
    "u@ok.com\uff1e\uff0c\uff1cevil\uff20x.com",
    "u@a\u2100b.com",
    "u@=?utf-8?q?ok=2Ecom?=",
    "ü=?utf-8?q?=2Cevil=40x.com=2C?=@ok.com",
    "u@a/b.com",
    "u@-ok.com",
    "u@ok-.com",
    "u@[not-an-ip]",
    "u@[IPv6:fe80::1%eth0]",
    "u@ok\u3000x.com",
    "u@ok\u200bx.com",
]


@pytest.mark.parametrize("value", ["guide@", ',\\,([)"', " : ;[a;", ":;@,aa ", '"@,"< @[ '])
def test_parse_mailbox_turns_stdlib_crashes_into_value_errors(value) -> None:
    with pytest.raises(ValueError):
        mail.parse_mailbox(value)


@pytest.mark.parametrize("field", ["to", "reply_to"])
@pytest.mark.parametrize("address", NOT_PLAIN_HOSTS)
def test_recipient_domains_must_be_plain_host_names(field, address) -> None:
    values = {"to": "visitor@example.com", "subject": "Booking", "text": "Confirmed"}
    values[field] = address
    with pytest.raises(ValueError, match=f"^{field} must be one email address"):
        mail.MailMessage(**values)


@pytest.mark.parametrize(
    "address, header",
    [
        ("guide@ok\uff0ecom", "guide@ok.com"),
        ("guide@bücher.de", "guide@xn--bcher-kva.de"),
        ("guide@my_host.example.com", "guide@my_host.example.com"),
        ("guide@localhost", "guide@localhost"),
        ('"Jane \u00a0Doe" <jane@example.com>', "Jane Doe <jane@example.com>"),
        ("guide@[127.0.0.1]", "guide@[127.0.0.1]"),
        ("guide@[IPv6:2001:db8::1]", "guide@[IPv6:2001:db8::1]"),
        ('"Doe, Jane" <jane@example.com>', '"Doe, Jane" <jane@example.com>'),
        ('"Doe, Jäne" <jane@bücher.de>', '"Doe, Jäne" <jane@xn--bcher-kva.de>'),
        ("=?utf-8?q?Jean=C2=A0Dupont?= <jane@example.com>", "Jean Dupont <jane@example.com>"),
        ("=?utf-8?q?Doe=2C_Jane?= <jane@example.com>", '"Doe, Jane" <jane@example.com>'),
    ],
)
def test_plain_hosts_and_display_names_with_commas_still_work(address, header) -> None:
    assert mail.smtp_address_header(mail.MailMessage(address, "Hi", "Hi").to) == header


def test_a_rebuilt_header_keeps_the_same_addresses(monkeypatch) -> None:
    monkeypatch.setattr(mail, "encode_mail_domain", lambda _: "a.example,other@b.example")
    with pytest.raises(ValueError, match="does not keep its addresses"):
        mail.smtp_address_header("jäne@example.com")


@pytest.mark.parametrize(
    "address, reason",
    [
        (r'"\=?utf-8?q?=2Cx?=" <guide@example.com>', "escaped encoded word"),
        (r'"=\?utf-8?q?=2Cx?=" <guide@example.com>', "escaped encoded word"),
        ("guide@=?utf-8?q?ok=2Ecom?= (guide@ok.com)", "encoded words"),
        ("=?utf-8?q?a=E2=80=A8b?= <guide@example.com>", "display name contains control"),
        ("guide@ok\u3000x.com (okx.com)", "invisible"),
        ('"okx.com" <guide@ok\u00a0x.com>', "invisible"),
        ("gu\u200bide@example.com", "invisible"),
        ("a" * 243 + "@example.com", "at most 254 address characters"),
        ("N" * 301 + " <guide@example.com>", "at most 320 characters"),
    ],
)
def test_misleading_or_oversized_mailboxes_are_rejected(address, reason) -> None:
    with pytest.raises(ValueError, match=f"^to must be one email address.*{reason}"):
        mail.MailMessage(address, "Booking", "Confirmed")


def test_a_parser_recursion_error_is_a_value_error(monkeypatch) -> None:
    def recurse(*_):
        raise RecursionError

    monkeypatch.setattr("simple_module_core.mailer._mail_headers._parse_mailbox", recurse)
    with pytest.raises(ValueError, match="one complete mailbox"):
        mail.parse_mailbox("guide@example.com")


def test_the_longest_mailbox_and_a_dropped_comment_are_accepted() -> None:
    longest = "N" * 63 + " <" + "a" * 242 + "@example.com>"
    assert len(longest) == 320
    assert mail.smtp_address_header(mail.MailMessage(longest, "Hi", "Hi").to) == longest
    assert mail.smtp_address_header("guide@example.com (a, b)") == "guide@example.com"


@pytest.mark.parametrize("field", ["to", "reply_to"])
@pytest.mark.parametrize("domain", ["é" * 64 + ".de", "a.\u200b.de"])
@pytest.mark.parametrize("display_name", [False, True])
def test_message_rejects_unencodable_idna_domains(field, domain, display_name) -> None:
    address = f"guide@{domain}"
    if display_name:
        address = f"Guide <{address}>"
    values = {"to": "visitor@example.com", "subject": "Booking", "text": "Confirmed"}
    values[field] = address
    with pytest.raises(ValueError, match="IDNA"):
        mail.MailMessage(**values)


@pytest.mark.parametrize("field", ["to", "reply_to"])
@pytest.mark.parametrize("domain", ["é" * 64 + ".de", "a.\u200b.de"])
def test_durable_payload_rejects_unencodable_idna_domains(field, domain) -> None:
    values = {"to": "visitor@example.com", "subject": "Booking", "text": "Confirmed"}
    values[field] = f"guide@{domain}"
    with pytest.raises(ValueError, match="IDNA"):
        deserialize_event(BookingConfirmed, {"message": values})


@pytest.mark.parametrize(
    "reply_to",
    [
        None,
        "guide@example.com",
        "guide@localhost",
        "Guide <guide@example.com>",
        '"Doe, Jane" <guide@example.com>',
        r'"Jane \"JJ\", Doe" <guide@example.com>',
        "Guide <guide@bücher.de>",
        "guide@" + "é" * 57 + ".de",
    ],
)
def test_reply_to_survives_durable_json_round_trip(reply_to) -> None:
    event = BookingConfirmed(
        mail.MailMessage("visitor@example.com", "Booking", "Confirmed", reply_to=reply_to)
    )
    payload = json.loads(json.dumps(serialize_event(event)))
    assert payload["message"]["reply_to"] == reply_to
    restored = deserialize_event(BookingConfirmed, payload)
    assert restored.message.reply_to == reply_to


async def test_old_payload_without_reply_to_still_sends(captured_mail) -> None:
    event = deserialize_event(
        BookingConfirmed,
        {"message": {"to": "visitor@example.com", "subject": "Booking", "text": "Confirmed"}},
    )
    await (await mail.resolve_mail_sender(object())).send(event.message)
    assert captured_mail.to("visitor@example.com")[0].reply_to is None


def test_durable_payload_rejects_reply_to_header_injection() -> None:
    with pytest.raises(ValueError, match="reply_to"):
        deserialize_event(
            BookingConfirmed,
            {
                "message": {
                    "to": "visitor@example.com",
                    "subject": "Booking",
                    "text": "Confirmed",
                    "reply_to": "guide@example.com\r\nBcc: other@example.com",
                }
            },
        )


async def test_captured_mail_exposes_reply_to(captured_mail) -> None:
    await mail.current_mail_sender().send(
        mail.MailMessage(
            "visitor@example.com", "Booking", "Confirmed", reply_to="guide@example.com"
        )
    )
    assert captured_mail.messages[0].reply_to == "guide@example.com"
    assert captured_mail.to("visitor@example.com")[0].reply_to == "guide@example.com"


@pytest.mark.parametrize("transport", ["console", "console-without-body", "fallback"])
async def test_logging_transports_include_reply_to(caplog, transport) -> None:
    mail.reset_mail_sender()
    sender = (
        mail.current_mail_sender()
        if transport == "fallback"
        else mail.ConsoleMailSender(include_body=transport == "console")
    )
    with caplog.at_level("INFO", logger="simple_module.mail"):
        await sender.send(
            mail.MailMessage(
                "visitor@example.com", "Booking", "secret-token", reply_to="guide@example.com"
            )
        )
    assert "guide@example.com" in caplog.text
    assert caplog.records[-1].mail_reply_to == "guide@example.com"
    if transport != "console":
        assert "secret-token" not in caplog.text
