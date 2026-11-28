from pathlib import Path

import click
import pytest
from simple_module_remote.commands.generated import operation_command
from simple_module_remote.generate.naming import command_name
from simple_module_remote.generate.operations import Operation, Param, parse_operations
from simple_module_remote.generate.params import click_params_for, param_map, returns_list
from simple_module_remote.schema.loader import load_schema

ROOT = load_schema(Path(__file__).parent / "fixtures" / "mini_openapi.json")


@pytest.fixture(scope="module")
def ops() -> dict[str, Operation]:
    return {o.operation_id: o for o in parse_operations(ROOT)}


def by_name(params):
    return {p.name: p for p in params}


def test_query_options_and_types(ops):
    params = by_name(click_params_for(ops["users_list_users"]))
    assert isinstance(params["q_role"].type, click.Choice)
    assert params["q_tag"].multiple is True
    assert params["q_page"].type is click.INT
    assert params["q_page"].required is True


def test_path_arguments_in_order(ops):
    args = [p for p in click_params_for(ops["users_delete_user"]) if isinstance(p, click.Argument)]
    assert [a.name for a in args] == ["p_user_id"]


def test_path_order_follows_template(make_op):
    op = make_op(
        path="/api/{b}/x/{a}",
        params=(Param("a", "path", True, {}, ""), Param("b", "path", True, {}, "")),
    )
    args = [p.name for p in click_params_for(op) if isinstance(p, click.Argument)]
    assert args == ["p_b", "p_a"]


def test_param_name_collision_prefixed(make_op):
    op = make_op(
        params=(Param("json", "query", False, {}, ""), Param("all", "query", False, {}, ""))
    )
    opts = {o for p in click_params_for(op, list_returning=True) for o in getattr(p, "opts", [])}
    assert "--param-json" in opts
    assert "--param-all" in opts
    assert {"--all", "--limit"} <= opts
    assert param_map(op)["q_json"].name == "json"


def test_body_options_by_kind(ops):
    def opts(op):
        return {o for p in click_params_for(op) for o in getattr(p, "opts", [])}

    assert {"--json", "--file", "--set", "--set-json"} <= opts(ops["users_create_user"])
    assert {"--upload", "--set"} <= opts(ops["file_storage_upload"])
    assert {"--body-file", "--content-type"} <= opts(ops["file_storage_put_raw"])
    assert "--json" not in opts(ops["users_delete_user"])
    assert {"--dry-run", "--output", "-o", "--columns", "-q", "--out", "--yes"} <= opts(
        ops["users_delete_user"]
    )


def test_unexpressible_operation_still_builds(ops):
    opts = {o for p in click_params_for(ops["users_choose"]) for o in getattr(p, "opts", [])}
    assert "--json" in opts


def test_returns_list(make_op):
    root = {
        "paths": {
            "/a": {"get": {"responses": {"200": {"content": {"application/json": {
                "schema": {"type": "array", "items": {}}}}}}}},
            "/b": {"get": {"responses": {"200": {"content": {"application/json": {
                "schema": {"$ref": "#/c/Page"}}}}}}},
            "/c": {"get": {"responses": {"200": {"content": {"application/json": {
                "schema": {"type": "object"}}}}}}},
        },
        "c": {"Page": {"type": "object", "properties": {"items": {"type": "array"}}}},
    }  # fmt: skip
    assert returns_list(make_op(path="/a"), root)
    assert returns_list(make_op(path="/b"), root)
    assert not returns_list(make_op(path="/c"), root)
    assert not returns_list(make_op(path="/a", method="POST"), root)


def test_json_media_with_params_and_suffix():
    def kind(media):
        doc = {
            "paths": {
                "/api/x": {
                    "post": {"requestBody": {"content": {media: {"schema": {"type": "object"}}}}}
                }
            }
        }
        return parse_operations(doc)[0].body_kind

    assert kind("application/json; charset=utf-8") == "json"
    assert kind("application/vnd.api+json") == "json"
    assert kind("application/octet-stream") == "raw"


@pytest.mark.parametrize("op_id", ["", "___", "!!"])
def test_command_name_never_empty(op_id):
    assert command_name(op_id, None, None, method="get", path="/api/x") == "get-api-x"
    assert command_name(op_id, None, None) == "operation"


def test_help_is_a_reserved_option_name(make_op):
    op = make_op(params=(Param("help", "query", False, {"type": "string"}, ""),))
    flags = [o for p in click_params_for(op) for o in p.opts]
    assert "--param-help" in flags
    assert "--help" not in flags


def _list_root(media: str) -> dict:
    return {
        "paths": {
            "/api/x": {
                "get": {
                    "responses": {
                        "200": {"content": {media: {"schema": {"type": "array", "items": {}}}}}
                    }
                }
            }
        }
    }


@pytest.mark.parametrize(
    "media", ["application/json", "application/json; charset=utf-8", "application/problem+json"]
)
def test_returns_list_json_media_variants(media, make_op):
    assert returns_list(make_op(), _list_root(media)) is True


def test_returns_list_ignores_non_json_media(make_op):
    assert returns_list(make_op(), _list_root("text/csv")) is False


def test_limit_zero_is_usage_error(make_op):
    from click.testing import CliRunner

    params = click_params_for(make_op(), list_returning=True)
    cmd = click.Command("c", params=params, callback=lambda **kw: None)
    assert CliRunner().invoke(cmd, ["--limit", "0"]).exit_code == 2
    assert CliRunner().invoke(cmd, ["--limit", "1"]).exit_code == 0


def test_all_and_limit_only_where_paging_is_supported(make_op):
    paging = tuple(Param(n, "query", False, {"type": "integer"}, "") for n in ("page", "per_page"))
    root = _list_root("application/json")

    def flags(op):
        return {o for p in operation_command(op, root).params for o in getattr(p, "opts", [])}

    assert "--all" not in flags(make_op()) and "--limit" not in flags(make_op())
    assert {"--all", "--limit"} <= flags(make_op(params=paging))
    page_size = tuple(
        Param(n, "query", False, {"type": "integer"}, "") for n in ("page", "page_size")
    )
    limit_offset = tuple(
        Param(n, "query", False, {"type": "integer"}, "") for n in ("limit", "offset")
    )
    assert {"--all", "--limit"} <= flags(make_op(params=page_size))
    assert {"--all", "--limit"} <= flags(make_op(params=limit_offset))


def test_uuid_format_validated_client_side_for_path_and_query(make_op):
    from click.testing import CliRunner

    op = make_op(
        path="/api/items/{item_id}",
        params=(
            Param("item_id", "path", True, {"type": "string", "format": "uuid"}, ""),
            Param("owner_id", "query", False, {"type": "string", "format": "uuid"}, ""),
        ),
    )
    seen: list[dict] = []
    cmd = click.Command("c", params=click_params_for(op), callback=lambda **kw: seen.append(kw))
    runner = CliRunner()
    bad_path = runner.invoke(cmd, ["not-a-uuid"])
    assert bad_path.exit_code == 2 and "not a valid UUID" in bad_path.output
    good = "550e8400-e29b-41d4-a716-446655440000"
    bad_query = runner.invoke(cmd, [good, "--owner-id", "nope"])
    assert bad_query.exit_code == 2 and "not a valid UUID" in bad_query.output
    ok = runner.invoke(cmd, [good, "--owner-id", good.upper()])
    assert ok.exit_code == 0, ok.output
    assert seen[-1]["p_item_id"] == good
    assert seen[-1]["q_owner_id"] == good


def test_array_of_enum_ref_query_param_keeps_click_choice():
    doc = {
        "components": {"schemas": {"Role": {"type": "string", "enum": ["admin", "member"]}}},
        "paths": {
            "/api/users": {
                "get": {
                    "operationId": "list_users",
                    "x-sm-token": True,
                    "parameters": [
                        {
                            "name": "role",
                            "in": "query",
                            "schema": {
                                "type": "array",
                                "items": {"$ref": "#/components/schemas/Role"},
                            },
                        }
                    ],
                }
            }
        },
    }
    op = parse_operations(doc)[0]
    params = by_name(click_params_for(op))
    assert params["q_role"].multiple is True
    assert isinstance(params["q_role"].type, click.Choice)
    assert list(params["q_role"].type.choices) == ["admin", "member"]


def test_colliding_kebab_query_params_are_disambiguated(make_op):
    op = make_op(
        params=(
            Param("foo_bar", "query", False, {"type": "string"}, ""),
            Param("foo-bar", "query", False, {"type": "string"}, ""),
            Param("fooBar", "query", False, {"type": "string"}, ""),
        )
    )
    opts = [o for p in click_params_for(op) for o in getattr(p, "opts", []) if o.startswith("--")]
    assert "--foo-bar" in opts
    assert "--foo-bar-2" in opts
    assert "--foo-bar-3" in opts
    assert len(opts) == len(set(opts))


def test_path_params_named_like_keywords_or_reserved_options(make_op):
    from click.testing import CliRunner

    op = make_op(
        path="/api/{from}/{class}/{json}/{output}/{all}/{help}",
        params=(
            Param("from", "path", True, {"type": "string"}, ""),
            Param("class", "path", True, {"type": "string"}, ""),
            Param("json", "path", True, {"type": "string"}, ""),
            Param("output", "path", True, {"type": "string"}, ""),
            Param("all", "path", True, {"type": "string"}, ""),
            Param("help", "path", True, {"type": "string"}, ""),
        ),
    )
    seen: list[dict] = []
    cmd = click.Command(
        "c", params=click_params_for(op, list_returning=True), callback=lambda **kw: seen.append(kw)
    )
    res = CliRunner().invoke(cmd, ["a", "b", "c", "d", "e", "f"])
    assert res.exit_code == 0, res.output
    assert seen[0]["p_from"] == "a"
    assert seen[0]["p_class"] == "b"
    assert seen[0]["p_json"] == "c"
    assert seen[0]["p_output"] == "d"
    assert seen[0]["p_all"] == "e"
    assert seen[0]["p_help"] == "f"
