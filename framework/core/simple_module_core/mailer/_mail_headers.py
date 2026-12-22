"""Validation shared by mail messages and transports."""

import re
from email import policy
from email.errors import NonASCIILocalPartDefect
from email.headerregistry import Address
from ipaddress import IPv4Address, IPv6Address

_HEADER_NAME = re.compile(r"[!-9;-~]{1,997}")
# Underscores are not legal in host names, but some real mail domains use them.
_HOST_LABEL = r"[A-Za-z0-9_](?:[A-Za-z0-9_-]*[A-Za-z0-9_])?"
_HOSTNAME = re.compile(rf"{_HOST_LABEL}(?:\.{_HOST_LABEL})*")
# The limits of the smtp_from setting: they keep a header line within SMTP's 998
# bytes and bound the parser and folding time.
_MAX_MAILBOX = 320
_MAX_ADDRESS = 254
_UNSAFE_VALUE = re.compile(r"[\x00-\x08\x0a-\x1f\x7f-\x9f\u2028\u2029]")
_RESERVED_HEADERS = frozenset(
    {
        "from",
        "to",
        "cc",
        "bcc",
        "subject",
        "reply-to",
        "date",
        "message-id",
        "mime-version",
        "sender",
        "return-path",
        "received",
        "received-spf",
        "dkim-signature",
        "authentication-results",
        "delivered-to",
        "envelope-to",
        "envelope-from",
    }
)

# Routing, authentication and delivery trace fields belong to the transport/MTA.
_RESERVED_PREFIXES = ("content-", "resent-", "arc-", "x-original-", "x-delivered-", "x-envelope-")


def encode_mail_domain(domain: str) -> str:
    """Return *domain* as an ASCII host name or IP address literal.

    The check runs on the IDNA result, because IDNA maps some characters (the
    full-width forms, for example) to ASCII ones that separate addresses.
    Raises ``ValueError`` for anything else.
    """
    if domain.startswith("[") and domain.endswith("]"):
        literal = domain[1:-1]
        ipv6 = literal[:5].lower() == "ipv6:"
        try:
            address = IPv6Address(literal[5:]) if ipv6 else IPv4Address(literal)
        except ValueError as exc:
            raise ValueError("mail address literals must be IP addresses") from exc
        if ipv6 and "%" in literal:  # a zone may contain any character
            raise ValueError("mail address literals must be IP addresses")
        return f"[IPv6:{address}]" if ipv6 else f"[{address}]"
    try:
        encoded = domain.encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise ValueError("mail address domains must be IDNA-encodable") from exc
    if not _HOSTNAME.fullmatch(encoded):
        raise ValueError("mail address domains must be plain host names")
    return encoded


def parse_mailbox(value: str, *, allow_smtputf8: bool = False) -> Address:
    """Parse one complete mailbox, optionally accepting SMTPUTF8 local parts.

    Raises ``ValueError`` for anything else, including input the stdlib parser
    itself crashes on (GH #1467).
    """
    try:
        return _parse_mailbox(value, allow_smtputf8)
    except (IndexError, AttributeError, UnboundLocalError, RecursionError) as exc:
        raise ValueError("expected one complete mailbox") from exc


def _parse_mailbox(value: str, allow_smtputf8: bool) -> Address:
    if len(value) > _MAX_MAILBOX:
        raise ValueError(f"at most {_MAX_MAILBOX} characters are allowed")
    header = policy.default.header_factory("To", value)
    if (
        any(
            not (allow_smtputf8 and isinstance(defect, NonASCIILocalPartDefect))
            for defect in header.defects
        )
        or len(header.addresses) != 1
        or any(group.display_name is not None for group in header.groups)
    ):
        raise ValueError("expected one complete mailbox")
    address = header.addresses[0]
    if not address.username or not address.domain:
        raise ValueError("expected a mailbox with a local part and domain")
    if len(address.addr_spec) > _MAX_ADDRESS:
        raise ValueError(f"at most {_MAX_ADDRESS} address characters are allowed")
    # An encoded word is only valid in a display name. The parser also decodes
    # it inside the address, so the result would differ from what was written.
    if "=?" in value and not value.rstrip().endswith((address.addr_spec, f"<{address.addr_spec}>")):
        raise ValueError("encoded words are only allowed in a display name before the address")
    # One left after decoding (it was escaped) would be decoded again on sending.
    if "=?" in address.username or "=?" in address.display_name:
        raise ValueError("the mailbox contains an escaped encoded word")
    if _UNSAFE_VALUE.search(address.display_name):
        raise ValueError("the display name contains control characters")
    encode_mail_domain(address.domain)
    # Invisible characters and odd spaces: the parser and IDNA drop them from a
    # domain without notice, so the mail would go to another host than written.
    if ("=?" not in value and _odd_spaces(value) != _odd_spaces(address.display_name)) or not (
        address.username + address.domain
    ).isprintable():
        raise ValueError("the address contains invisible characters")
    return address


def _odd_spaces(text: str) -> int:
    return sum(c.isspace() and c not in " \t" for c in text)


def validate_mail_headers(headers: dict[str, str]) -> dict[str, str]:
    """Copy custom headers, excluding transport/MTA fields and control characters."""
    for name, value in headers.items():
        if not isinstance(name, str) or not _HEADER_NAME.fullmatch(name):
            raise ValueError(
                "mail header names must be 1-997 ASCII characters without spaces or colons"
            )
        if name.lower() in _RESERVED_HEADERS or name.lower().startswith(_RESERVED_PREFIXES):
            raise ValueError(f"mail header {name!r} is owned by the sender")
        if not isinstance(value, str) or _UNSAFE_VALUE.search(value):
            raise ValueError(
                "mail header values must be strings without controls other than horizontal tab"
            )
    return dict(headers)
