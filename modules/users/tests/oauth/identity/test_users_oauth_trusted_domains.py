"""Exact, normalised domain matching for trusted OAuth emails (#878)."""

import pytest
from users.oauth.identity import OAuthIdentity, email_on_domains, normalize_domain

_DOMAINS = frozenset({"iiasa.ac.at", "xn--bcher-kva.example"})


@pytest.mark.parametrize(
    "email, expected",
    [
        ("jane@iiasa.ac.at", True),
        ("Jane@IIASA.AC.AT", True),
        ("jane@bücher.example", True),
        ("jane@mail.iiasa.ac.at", False),
        ("jane@iiasa.ac.at.evil.com", False),
        ("jane@notiiasa.ac.at", False),
        ("jane@other.org", False),
        ("a@b@iiasa.ac.at", False),
        ("", False),
        (None, False),
    ],
)
def test_email_on_domains_is_exact(email, expected):
    assert email_on_domains(email, _DOMAINS) is expected


@pytest.mark.parametrize(
    "bad",
    [
        "",
        " ",
        "*.iiasa.ac.at",
        ".iiasa.ac.at",
        "a@iiasa.ac.at",
        "https://iiasa.ac.at",
        "http://iiasa.ac.at",
        "iiasa.ac.at/x",
        "iiasa.ac.at:443",
        "iiasa.ac.at?a=1",
        "iiasa.ac.at#frag",
        "iiasa.ac.at extra",
        "iiasa\tac.at",
        "example\n.com",
        "a..b",
        "iiasa.ac.at..",
        "iiasa.ac.at.。",
        "iiasa.ac.at。。",
        "。",
        "-iiasa.ac.at",
        "iiasa-.ac.at",
        "iiasa.-ac.at",
        "a" * 64 + ".example",
        # 254 characters (3 * 63 + 3 dots + 62 = 254) — 1 over RFC 1035 max.
        ".".join(["a" * 63] * 3 + ["b" * 62]),
        ".".join(["a" * 63] * 4 + ["b"]),
    ],
)
def test_normalize_domain_refuses_non_domains(bad):
    with pytest.raises(ValueError, match="not a domain"):
        normalize_domain(bad)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("iiasa.ac.at", "iiasa.ac.at"),
        (" IIASA.AC.AT ", "iiasa.ac.at"),
        ("sub-1.example-host.org", "sub-1.example-host.org"),
        (" Bücher.Example. ", "xn--bcher-kva.example"),
        ("iiasa.ac.at\u3002", "iiasa.ac.at"),
        ("iiasa.ac.at\uff0e", "iiasa.ac.at"),
        ("iiasa.ac.at\uff61", "iiasa.ac.at"),
        ("a" * 63 + ".example", "a" * 63 + ".example"),
        # Exact 253-character RFC 1035 maximum (3 * 63 + 3 dots + 61 = 253).
        (".".join(["a" * 63] * 3 + ["b" * 61]), ".".join(["a" * 63] * 3 + ["b" * 61])),
    ],
)
def test_normalize_domain_lowercases_and_encodes(raw, expected):
    assert normalize_domain(raw) == expected


def test_trusting_marks_only_a_listed_domain_verified():
    identity = OAuthIdentity("1", "jane@iiasa.ac.at", False)
    assert identity.trusting(_DOMAINS).email_verified is True
    other = OAuthIdentity("1", "jane@other.org", False)
    assert other.trusting(_DOMAINS) is other
