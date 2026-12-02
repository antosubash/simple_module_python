"""Scrubber, stream-bound, and fd-isolation regression tests for CLI ``--json`` (#1349)."""

from __future__ import annotations

import io
import json
import subprocess
import sys
import types

from simple_module_cli.cli import app
from simple_module_cli.commands._json_output import (
    MAX_TEXT,
    REDACTED,
    TRUNCATED,
    _ScrubbingStream,
    scrub_text,
)
from simple_module_core import __main__ as core_doctor
from simple_module_core.diagnostics import Diagnostic, DiagnosticLevel
from typer.testing import CliRunner

runner = CliRunner()


def test_scrub_text_redacts_urls_and_secrets() -> None:
    raw = (
        "connect failed: postgresql+asyncpg://admin:hunter2@db.internal:5432/app "
        "and redis://:redispass@cache:6379/0 "
        "SM_DATABASE_URL=postgresql://u:p@host/db "
        "SM_REDIS_URL=redis://:secret@redis:6379/1 "
        "Authorization: Bearer tok_super_secret"
    )
    scrubbed = scrub_text(raw)
    for leaked in ("hunter2", "redispass", "u:p", "secret", "tok_super_secret"):
        assert leaked not in scrubbed
    assert f"postgresql+asyncpg://{REDACTED}@db.internal:5432/app" in scrubbed
    assert f"redis://{REDACTED}@cache:6379/0" in scrubbed


def test_scrub_text_handles_escaped_quotes_long_values_special_chars_and_encoded_keys() -> None:
    escaped = 'password="foo\\"bar_secret" next=ok'
    scrubbed_escaped = scrub_text(escaped)
    assert "bar_secret" not in scrubbed_escaped
    assert scrubbed_escaped == 'password="[Filtered]" next=ok'

    long_val = "x" * 5000 + "TAIL_SECRET"
    scrubbed_long = scrub_text(f'api_key="{long_val}"')
    assert "TAIL_SECRET" not in scrubbed_long
    assert REDACTED in scrubbed_long

    long_userinfo = f"postgresql://user:{'p' * 300}END_SECRET@db.internal:5432/app"
    scrubbed_url = scrub_text(long_userinfo)
    assert "END_SECRET" not in scrubbed_url
    assert scrubbed_url == f"postgresql://{REDACTED}@db.internal:5432/app"

    special_pw = "postgresql://user:p?a#ss@db.internal:5432/app"
    scrubbed_special = scrub_text(special_pw)
    assert "p?a#ss" not in scrubbed_special
    assert scrubbed_special == f"postgresql://{REDACTED}@db.internal:5432/app"

    slash_pw = scrub_text("postgresql+asyncpg://user:pass/word@db.internal/app")
    assert "pass/word" not in slash_pw
    assert slash_pw == f"postgresql+asyncpg://{REDACTED}@db.internal/app"

    space_pw = scrub_text("postgresql://user:pass word@db.internal/app")
    assert "pass word" not in space_pw
    assert space_pw == f"postgresql://{REDACTED}@db.internal/app"

    hostless = scrub_text("postgresql+asyncpg://user:pass word@/app?host=/var/run/postgresql")
    assert "pass word" not in hostless
    assert hostless == f"postgresql+asyncpg://{REDACTED}@/app?host=/var/run/postgresql"

    at_and_slash = scrub_text("postgresql://svc:first@last/part@db.internal/app")
    assert "first" not in at_and_slash
    assert "last/part" not in at_and_slash
    assert at_and_slash == f"postgresql://{REDACTED}@db.internal/app"

    scheme_in_pw = scrub_text("postgresql://svc:prefix://suffix@db.internal/app")
    assert "prefix" not in scheme_in_pw
    assert "suffix" not in scheme_in_pw
    assert scheme_in_pw == f"postgresql://{REDACTED}@db.internal/app"

    trailing_email = scrub_text(
        "Connected to postgresql://svc:secret@db.internal/app for alice@example.test"
    )
    assert trailing_email == (
        f"Connected to postgresql://{REDACTED}@db.internal/app for alice@example.test"
    )

    query_at = scrub_text(
        "postgresql://user:pw@db.internal/app?application_name=worker@example.com"
    )
    assert query_at == (
        f"postgresql://{REDACTED}@db.internal/app?application_name=worker@example.com"
    )

    assert (
        scrub_text("postgresql://svc:prefix@part?private-tail@db.internal/app")
        == f"postgresql://{REDACTED}@db.internal/app"
    )
    assert (
        scrub_text("postgresql://svc:prefix@part private-tail@db.internal/app")
        == f"postgresql://{REDACTED}@db.internal/app"
    )
    assert (
        scrub_text("postgresql://svc:first@last/part@db.internal/app connected")
        == f"postgresql://{REDACTED}@db.internal/app connected"
    )
    assert (
        scrub_text("postgresql://svc:prefix https://suffix@db.internal/app")
        == f"postgresql://{REDACTED}@db.internal/app"
    )
    assert (
        scrub_text("Connected to redis://svc:pw@cache for alice@example.test")
        == f"Connected to redis://{REDACTED}@cache for alice@example.test"
    )
    assert (
        scrub_text("postgresql://svc:pw@[::1]:5432/app?application_name=worker@example.com")
        == f"postgresql://{REDACTED}@[::1]:5432/app?application_name=worker@example.com"
    )
    assert (
        scrub_text("postgresql://svc:pw@db.internal/app#note for alice@example.test")
        == f"postgresql://{REDACTED}@db.internal/app#note for alice@example.test"
    )
    assert (
        scrub_text("Connections: redis://cache:6379 and https://alice:pw@example.test")
        == f"Connections: redis://cache:6379 and https://{REDACTED}@example.test"
    )
    many = scrub_text("redis://u:p@h " * 4000)
    assert "u:p" not in many
    assert many.startswith(f"redis://{REDACTED}@h ")

    encoded_query = "https://example.test/cb?%70assword=my_secret&%63ode=auth999&page=2"
    scrubbed_query = scrub_text(encoded_query)
    assert "my_secret" not in scrubbed_query
    assert "auth999" not in scrubbed_query
    assert f"%70assword={REDACTED}" in scrubbed_query
    assert f"%63ode={REDACTED}" in scrubbed_query
    assert "page=2" in scrubbed_query


def test_scrub_text_truncation_never_exposes_url_credentials() -> None:
    url = "https://alice:demo-pass@db.internal/app"
    for offset in (-10, 0, 10):
        pad_len = MAX_TEXT - len("https://alice:demo-pass") + offset
        raw = ("a" * pad_len) + " " + url
        scrubbed = scrub_text(raw)
        assert "demo-pass" not in scrubbed
        assert scrubbed.endswith(TRUNCATED)

    huge = ("a" * (MAX_TEXT * 4 - 10)) + " https://alice:huge-pass@db.internal/app"
    scrubbed_huge = scrub_text(huge)
    assert "huge-pass" not in scrubbed_huge
    assert scrubbed_huge.endswith(TRUNCATED)

    unclosed_dsn = "postgresql://u:secret-prefix " + ("x" * (MAX_TEXT * 4)) + "@db/app"
    scrubbed_unclosed = scrub_text(unclosed_dsn)
    assert "secret-prefix" not in scrubbed_unclosed
    assert scrubbed_unclosed.endswith(TRUNCATED)


def test_scrubbing_stream_bounds_unterminated_lines_and_recovers() -> None:
    buf = io.StringIO()
    stream = _ScrubbingStream(buf, max_line=64)
    # Chunked writes below limit
    stream.write("hello ")
    stream.write("world\n")
    # Chunked writes exceeding limit with secret in discarded tail, followed by next line
    stream.write("a" * 30 + " ")
    stream.write("b" * 40)
    stream.write(" password=discarded_secret")
    stream.write("\nrecovered password=next_secret\n")
    stream.finalize()

    out = buf.getvalue()
    assert "hello world\n" in out
    assert TRUNCATED in out
    assert "discarded_secret" not in out
    assert "next_secret" not in out
    assert f"recovered password={REDACTED}\n" in out

    # Splitting a credential across write() + flush() must not leak before finalize()
    split_buf = io.StringIO()
    split_stream = _ScrubbingStream(split_buf)
    split_stream.write("postgresql://user:split-secret")
    split_stream.flush()
    assert "split-secret" not in split_buf.getvalue()
    split_stream.write("@host/db password=")
    split_stream.flush()
    split_stream.write("split-pw\n")
    split_stream.finalize()
    split_out = split_buf.getvalue()
    assert "split-secret" not in split_out
    assert "split-pw" not in split_out
    assert REDACTED in split_out


def test_subprocess_fd1_cached_stdout_and_noisy_plugin_scrubbed_and_isolated() -> None:
    script = (
        "import os, sys, typer\n"
        "cached_stdout = sys.stdout\n"
        "import simple_module_cli.commands.plugins as plugins_mod\n"
        "class _NoisyPlugin:\n"
        "    name = 'noisy'\n"
        "    value = 'noisy:app'\n"
        "    def load(self):\n"
        "        print('plugin stdout noise')\n"
        "        os.write(1, b'plugin fd1 password=plugsecret\\n')\n"
        "        return typer.Typer()\n"
        "plugins_mod._iter_plugin_entries = lambda: iter([_NoisyPlugin()])\n"
        "import simple_module_core.__main__ as core_doctor\n"
        "def _checks():\n"
        "    os.write(1, b'doctor fd1 postgresql://u:fd1pass?a#b@db/app\\n')\n"
        "    os.write(2, b'doctor fd2 password=')\n"
        "    sys.stderr.write('fd2splitsecret\\n')\n"
        "    sys.stderr.write('rev password=')\n"
        "    os.write(2, b'revsplitsecret\\n')\n"
        "    sys.stdout.buffer.write(b'buf password=bufsecret\\n')\n"
        "    cached_stdout.write('cached buffered line without flush')\n"
        "    return 1, []\n"
        "core_doctor.run_doctor_checks = _checks\n"
        "from simple_module_cli.cli import main\n"
        "sys.argv = ['smpy', 'doctor', '--json']\n"
        "main()\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0
    data = json.loads(proc.stdout)
    assert data["ok"] is True
    assert data["modules_checked"] == 1
    assert "cached buffered line" not in proc.stdout
    assert "cached buffered line" in proc.stderr
    for leaked in ("plugsecret", "fd1pass?a#b", "fd2splitsecret", "revsplitsecret", "bufsecret"):
        assert leaked not in proc.stdout
        assert leaked not in proc.stderr
    assert REDACTED in proc.stderr


def test_doctor_import_isolation_runtime_import_error_and_code_scrub(monkeypatch) -> None:
    # Credential-bearing Diagnostic.code must be scrubbed
    monkeypatch.setattr(
        core_doctor,
        "run_doctor_checks",
        lambda: (
            1,
            [
                Diagnostic(
                    level=DiagnosticLevel.WARNING,
                    code="SM999 postgresql://u:codesecret@db/app",
                    message="ok",
                    module_name="Mod",
                )
            ],
        ),
    )
    res_code = runner.invoke(app, ["doctor", "--json"])
    assert res_code.exit_code == 0
    assert "codesecret" not in res_code.stdout
    assert REDACTED in json.loads(res_code.stdout)["diagnostics"][0]["code"]

    # Runtime ImportError inside run_doctor_checks must NOT report missing-core message
    def _runtime_import_err():
        raise ImportError("missing optional_dep_xyz")

    monkeypatch.setattr(core_doctor, "run_doctor_checks", _runtime_import_err)
    res_rt = runner.invoke(app, ["doctor", "--json"])
    assert res_rt.exit_code == 1
    rt_data = json.loads(res_rt.stdout)
    assert "optional_dep_xyz" in rt_data["error"]
    assert "needs simple_module_core" not in rt_data["error"]

    # Human mode compatibility with core exposing only main()
    fake_mod = types.ModuleType("simple_module_core.__main__")
    fake_mod.main = lambda: 0  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "simple_module_core.__main__", fake_mod)
    assert runner.invoke(app, ["doctor"]).exit_code == 0

    class _ExplodingModule(types.ModuleType):
        def __getattr__(self, name: str):
            print("noisy import stdout postgresql://u:leakpass@db/app")
            raise RuntimeError("import boom postgresql://u:leakpass@db/app")

    monkeypatch.setitem(
        sys.modules, "simple_module_core.__main__", _ExplodingModule("simple_module_core.__main__")
    )
    res_json = runner.invoke(app, ["doctor", "--json"])
    assert res_json.exit_code == 1
    assert "leakpass" not in res_json.stdout
    assert "leakpass" not in res_json.stderr
    assert REDACTED in json.loads(res_json.stdout)["error"]
