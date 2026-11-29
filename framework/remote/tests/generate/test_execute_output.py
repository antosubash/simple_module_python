import io
import os

import click
import httpx
import pytest


def json_ok(data):
    return lambda req: httpx.Response(200, json=data)


def test_204_says_done_on_stderr(execute_harness, make_op):
    h = execute_harness(lambda r: httpx.Response(204))
    assert h.run(make_op(method="DELETE")) == 0
    assert h.out.getvalue() == "" and "done" in h.err.getvalue()


def test_csv_with_format_flags_is_refused(execute_harness, make_op):
    csv = httpx.Response(200, text="a,b\n1,2\n", headers={"Content-Type": "text/csv"})
    h = execute_harness(lambda r: csv)
    with pytest.raises(click.ClickException, match="not JSON"):
        h.run(make_op(), output="json")
    assert h.run(make_op()) == 0 and h.out.getvalue() == "a,b\n1,2\n"


def test_broken_pipe_is_quiet_and_exits_0(execute_harness, make_op, monkeypatch):
    class Pipe(io.StringIO):
        def write(self, text):
            raise BrokenPipeError

    h = execute_harness(json_ok({"a": 1}))
    h.ctx.stdout = Pipe()
    monkeypatch.setattr(os, "dup2", lambda *a: None)
    assert h.run(make_op()) == 0
    assert h.err.getvalue() == ""


def test_out_errors_are_readable(execute_harness, make_op, tmp_path):
    missing = execute_harness(json_ok({"a": 1}))
    assert missing.run(make_op(), out=str(tmp_path / "nope" / "x")) == 1
    assert "no such file or directory" in missing.err.getvalue()
    directory = execute_harness(json_ok({"a": 1}))
    assert directory.run(make_op(), out=str(tmp_path)) == 1
    assert "it is a directory" in directory.err.getvalue()


@pytest.mark.parametrize("flags", [{"output": "id"}, {"quiet": True}])
def test_id_mode_refuses_bodies_it_cannot_render(execute_harness, make_op, flags):
    binary = httpx.Response(200, content=b"\x00\x01", headers={"Content-Type": "image/png"})
    h = execute_harness(lambda r: binary)
    with pytest.raises(click.ClickException, match="cannot be used here"):
        h.run(make_op(), **flags)
    assert h.out.getvalue() == ""
    broken = httpx.Response(
        200, content=b"not json at all", headers={"Content-Type": "application/json"}
    )
    h = execute_harness(lambda r: broken)
    with pytest.raises(click.ClickException, match="cannot be used here"):
        h.run(make_op(), **flags)
    assert h.out.getvalue() == ""


def test_id_mode_on_an_empty_200_is_an_error_not_silence(execute_harness, make_op):
    h = execute_harness(
        lambda r: httpx.Response(200, content=b"", headers={"Content-Type": "application/json"})
    )
    with pytest.raises(click.ClickException, match="empty"):
        h.run(make_op(), output="id")
    assert h.run(make_op()) == 0  # without id mode an empty body is still fine
    h = execute_harness(lambda r: httpx.Response(204))
    assert h.run(make_op(method="DELETE"), quiet=True) == 0  # 204 keeps its behaviour


@pytest.mark.parametrize("kind", ["text/vnd.api+json", "foo/bar+json", "application/problem+json"])
def test_any_plus_json_response_is_rendered_as_json(execute_harness, make_op, kind):
    h = execute_harness(
        lambda r: httpx.Response(200, content=b'{"id": 7}', headers={"Content-Type": kind})
    )
    assert h.run(make_op(), output="id") == 0
    assert h.out.getvalue() == "7\n"


@pytest.mark.parametrize(
    "kind", ["application/xml", "text/xml", "application/atom+xml", "image/svg+xml"]
)
def test_xml_content_types_are_treated_as_text_not_binary(execute_harness, make_op, kind):
    h = execute_harness(lambda r: httpx.Response(200, text="<ok/>", headers={"Content-Type": kind}))
    h.ctx.is_tty = True
    assert h.run(make_op()) == 0
    assert h.out.getvalue() == "<ok/>"
    assert "binary" not in h.err.getvalue()


@pytest.mark.parametrize(
    ("query_names", "expected_fragment"),
    [
        (("page", "per_page"), "per_page=100&page=1"),
        (("page", "page_size"), "page_size=100&page=1"),
        (("limit", "offset"), "limit=100&offset=0"),
    ],
)
def test_all_dry_run_prints_first_page_request(
    execute_harness, make_op, query_names, expected_fragment
):
    from simple_module_remote.generate.operations import Param

    op = make_op(
        path="/api/items",
        params=tuple(Param(n, "query", False, {"type": "integer"}, "") for n in query_names),
    )
    h = execute_harness(lambda r: pytest.fail("dry-run must not send"))
    h.ctx.root = {
        "paths": {
            "/api/items": {
                "get": {
                    "responses": {
                        "200": {
                            "content": {
                                "application/json": {"schema": {"type": "array", "items": {}}}
                            }
                        }
                    }
                }
            }
        }
    }
    assert h.run(op, all_pages=True, dry_run=True) == 0
    assert expected_fragment in h.out.getvalue()
    assert h.requests == []


def test_all_works_when_cursor_param_is_required_in_schema(tmp_path, monkeypatch):
    import json

    from click.testing import CliRunner
    from simple_module_remote.commands.root import build_cli

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    schema_file = tmp_path / "openapi.json"
    schema_file.write_text(
        json.dumps(
            {
                "openapi": "3.1.0",
                "info": {"title": "T", "version": "1"},
                "paths": {
                    "/api/items": {
                        "get": {
                            "tags": ["Items"],
                            "operationId": "items_list",
                            "x-sm-token": True,
                            "parameters": [
                                {
                                    "name": "page",
                                    "in": "query",
                                    "required": True,
                                    "schema": {"type": "integer"},
                                },
                                {
                                    "name": "per_page",
                                    "in": "query",
                                    "required": False,
                                    "schema": {"type": "integer"},
                                },
                            ],
                            "responses": {
                                "200": {
                                    "content": {
                                        "application/json": {
                                            "schema": {"type": "array", "items": {}}
                                        }
                                    }
                                }
                            },
                        }
                    }
                },
            }
        )
    )
    cli = build_cli(
        name="smdev",
        version="1.0",
        schema_path=schema_file,
        transport=httpx.MockTransport(
            lambda r: httpx.Response(
                200, json=[{"id": 1}] if r.url.params.get("page") == "1" else []
            )
        ),
    )
    env = {"SMDEV_ENV": "dev", "SMDEV_URL": "http://localhost:8000", "SMDEV_TOKEN": "tok"}
    runner = CliRunner()
    res = runner.invoke(cli, ["items", "list", "--all", "-o", "json"], env=env)
    assert res.exit_code == 0, res.output
    assert json.loads(res.output) == [{"id": 1}]
    missing = runner.invoke(cli, ["items", "list"], env=env)
    assert missing.exit_code != 0 and "--page" in missing.output
