"""Outgoing mail: the message type, the sender protocol and the process's sender.

Modules send through :func:`current_mail_sender` (web code) or
:func:`resolve_mail_sender` (code that may run in the outbox worker) and never
need to know whether mail is configured: with nothing installed both return a
:class:`ConsoleMailSender`, which logs the message instead of delivering it.

The transport (SMTP and its settings) belongs to the ``mail`` module, which
installs a sender in a web process and a resolver everywhere. The state is
process-level rather than on ``app.state`` because the outbox worker builds
modules without an app (``register_event_handlers(bus, None)``), so a durable
handler has only its database session to go on (GH #496).
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from email.errors import HeaderParseError
from email.headerregistry import Address, Group
from email.message import EmailMessage
from typing import Annotated, Any, Protocol, runtime_checkable

from pydantic import BeforeValidator

from simple_module_core.mailer._mail_attachments import (
    MAX_ATTACHMENT_BYTES,
    MAX_CONTENT_ID_LENGTH,
    MailAttachment,
    validate_unique_content_ids,
)
from simple_module_core.mailer._mail_headers import (
    encode_mail_domain,
    parse_mailbox,
    validate_mail_headers,
)

logger = logging.getLogger("simple_module.mail")

__all__ = [
    "MAX_ATTACHMENT_BYTES",
    "MAX_CONTENT_ID_LENGTH",
    "ConsoleMailSender",
    "MailAttachment",
    "MailMessage",
    "MailSender",
    "MailSenderResolver",
    "current_mail_sender",
    "install_default_mail_sender",
    "install_mail_resolver",
    "install_mail_sender",
    "mail_transport_installed",
    "reset_mail_sender",
    "resolve_mail_sender",
    "smtp_address_header",
    "validate_mail_headers",
]


def _check_encoded_attachment_size(value: Any) -> Any:
    if not isinstance(value, (list, tuple)):
        return value
    encoded_length = padding = 0
    for item in value:
        if isinstance(item, dict) and isinstance(content := item.get("content"), str):
            encoded_length += len(content)
            padding += 2 if content.endswith("==") else int(content.endswith("="))
    # Four base64 characters encode three bytes, less each file's terminal padding.
    if encoded_length * 3 > (MAX_ATTACHMENT_BYTES + padding) * 4:
        raise ValueError(
            f"attachment total size must not exceed {MAX_ATTACHMENT_BYTES} bytes (10 MiB)"
        )
    return value


def smtp_address_header(value: str) -> str:
    """Rebuild an address header from its parsed parts, with IDN domains encoded.

    Never returns *value* itself: comments are dropped and display names quoted
    where needed, so a comma in one cannot read as a second recipient. Raises
    ValueError if a domain is not a host name, or if the new header would not
    parse back to exactly the names and addresses of *value*.
    """
    groups = [
        Group(
            display_name=group.display_name,
            addresses=[
                Address(
                    display_name=" ".join(address.display_name.split()),
                    username=address.username,
                    # The sender class also takes a bare local name as its From.
                    domain=address.domain and encode_mail_domain(address.domain),
                )
                for address in group.addresses
            ],
        )
        for group in _parse_address_header(value).groups
    ]
    header = ", ".join(str(group) for group in groups)
    expected = [address for group in groups for address in group.addresses]
    if _names_and_addresses(_parse_address_header(header).addresses) != _names_and_addresses(
        expected
    ):
        raise ValueError("mail address header does not keep its addresses")
    return header


def _names_and_addresses(addresses: Sequence[Address]) -> list[tuple[str, str]]:
    return [(" ".join(a.display_name.split()), a.addr_spec) for a in addresses]


def _parse_address_header(value: str) -> Any:
    parsed = EmailMessage()
    parsed["To"] = value
    return parsed["To"]


def _validate_mailbox(value: str, name: str, *, allow_smtputf8: bool = False) -> None:
    error = f"{name} must be one email address"
    if not value or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise ValueError(f"{error} without control characters")
    try:
        parse_mailbox(value, allow_smtputf8=allow_smtputf8)
        smtp_address_header(value)
    except (ValueError, HeaderParseError) as exc:
        raise ValueError(f"{error}: {exc}") from exc


@dataclass(frozen=True)
class MailMessage:
    to: str
    subject: str
    text: str
    html: str | None = None
    attachments: Annotated[
        Sequence[MailAttachment], BeforeValidator(_check_encoded_attachment_size)
    ] = ()
    reply_to: str | None = None
    headers: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "headers", validate_mail_headers(self.headers))
        # Exactly one mailbox: the SMTP sender derives its envelope recipients
        # from this header, so a list would mail every address in it.
        _validate_mailbox(self.to, "to", allow_smtputf8=True)
        if self.reply_to is not None:
            _validate_mailbox(self.reply_to, "reply_to")
        object.__setattr__(self, "attachments", tuple(self.attachments))
        validate_unique_content_ids(self.attachments)
        if sum(len(item.content) for item in self.attachments) > MAX_ATTACHMENT_BYTES:
            raise ValueError(
                f"attachment total size must not exceed {MAX_ATTACHMENT_BYTES} bytes (10 MiB)"
            )


@runtime_checkable
class MailSender(Protocol):
    #: ``False`` for a sender that only logs: screens use it to hand the link
    #: back to the person instead of promising an inbox.
    delivers_email: bool

    async def send(self, message: MailMessage) -> None: ...


class ConsoleMailSender:
    """Logs each message instead of sending it.

    With ``include_body`` (the ``mail`` module's explicit ``console`` backend,
    for development) the body is logged, so a developer can follow a
    reset or invite link. The fallback used when no transport is installed
    passes ``include_body=False``: those bodies carry one-time tokens and must
    not end up in a production log just because mail was never configured.
    Attachments are logged only as filenames, byte counts, and optional ``cid:``
    identifiers in either mode.
    """

    delivers_email = False

    def __init__(self, *, include_body: bool = True, configured: bool = False) -> None:
        self.include_body = include_body
        #: ``True`` when an admin or default settings selected the ``console``
        #: backend, so the log names that setting instead of a missing install.
        self.configured = configured

    async def send(self, message: MailMessage) -> None:
        extra = {
            "mail_to": message.to,
            "mail_subject": message.subject,
            "mail_reply_to": message.reply_to,
        }
        reply_to = f" (Reply-To: {message.reply_to})" if message.reply_to else ""
        for attachment in message.attachments:
            cid = f", cid:{attachment.content_id}" if attachment.content_id else ""
            logger.log(
                logging.INFO if self.include_body else logging.WARNING,
                "Mail attachment (not sent): %s (%d bytes%s)",
                attachment.filename,
                len(attachment.content),
                cid,
                extra=extra,
            )
        if self.include_body:
            logger.info(
                "Mail to %s%s (not sent, console sender): %s\n%s",
                message.to,
                reply_to,
                message.subject,
                message.text,
                extra=extra,
            )
        elif self.configured:
            logger.warning(
                "Mail to %s%s not sent: the mail backend is 'console', which only logs. "
                "Set Settings -> Modules -> Mail -> backend to 'smtp' (%s)",
                message.to,
                reply_to,
                message.subject,
                extra=extra,
            )
        else:
            logger.warning(
                "Mail to %s%s not sent: no mail transport is installed (%s)",
                message.to,
                reply_to,
                message.subject,
                extra=extra,
            )


#: Builds a sender from the database (``AsyncSession``); used where no sender
#: is installed, i.e. in the outbox worker.
MailSenderResolver = Callable[[Any], Awaitable[MailSender]]

_sender: MailSender | None = None
_default_sender: MailSender | None = None
_resolver: MailSenderResolver | None = None


def install_mail_sender(sender: MailSender | None) -> None:
    """Install an explicit sender that wins over module settings and reloads.

    ``None`` clears both the explicit sender and the module's default sender.
    """
    global _sender, _default_sender
    _sender = sender
    if sender is None:
        _default_sender = None


def install_default_mail_sender(sender: MailSender) -> None:
    """Set the configured sender without replacing an explicit installation."""
    global _default_sender
    _default_sender = sender


def install_mail_resolver(resolver: MailSenderResolver | None) -> None:
    """Set (or with ``None`` clear) the factory used when no sender is installed."""
    global _resolver
    _resolver = resolver


def reset_mail_sender() -> None:
    """Clear the process sender and resolver between isolated app/test runs."""
    install_mail_sender(None)
    install_mail_resolver(None)


def mail_transport_installed() -> bool:
    """Whether a transport (sender or resolver) is installed in this process.

    False means mail would only reach the fallback log. A durable handler uses
    it to fail, and be retried, rather than drop mail in a worker that was
    started without the ``mail`` module while the web process has it.
    """
    return _sender is not None or _default_sender is not None or _resolver is not None


def current_mail_sender() -> MailSender:
    """The installed sender, else a console sender. Never raises."""
    if _sender is not None:
        return _sender
    return _default_sender if _default_sender is not None else ConsoleMailSender(include_body=False)


async def resolve_mail_sender(db: Any | None = None) -> MailSender:
    """The installed sender, else one built by the resolver from *db*, else console."""
    if _sender is None and _default_sender is None and _resolver is not None and db is not None:
        return await _resolver(db)
    return current_mail_sender()
