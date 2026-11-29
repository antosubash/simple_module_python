import io

import pytest
from simple_module_remote.generate.body import MAX_ARRAY_INDEX, BodyError, build_json_body

ROOT: dict = {
    "components": {
        "schemas": {
            "Rule": {
                "type": "object",
                "properties": {
                    "count": {"type": "integer"},
                    "enabled": {"type": "boolean"},
                    "ratio": {"type": "number"},
                    "name": {"type": "string"},
                },
            }
        }
    }
}

SCHEMA: dict = {
    "type": "object",
    "properties": {
        "name": {"type": "string"},
        "count": {"type": "integer"},
        "ratio": {"type": "number"},
        "enabled": {"type": "boolean"},
        "rules": {"type": "array", "items": {"$ref": "#/components/schemas/Rule"}},
        "nums": {"type": "array", "items": {"type": "integer"}},
        "matrix": {
            "type": "array",
            "items": {"type": "array", "items": {"type": "integer"}},
        },
    },
}


def build(**kw):
    args = {
        "json_arg": None,
        "file_arg": None,
        "sets": (),
        "set_jsons": (),
        "body_schema": SCHEMA,
        "root": ROOT,
        "stdin": io.StringIO(""),
    }
    args.update(kw)
    return build_json_body(**args)


def test_array_index_paths_create_and_extend_lists_with_schema_coercion():
    body = build(
        sets=[
            "rules.0.name=first",
            "rules.0.count=3",
            "rules.0.enabled=true",
            "rules.2.ratio=1.5",
        ]
    )
    assert body == {
        "rules": [
            {"name": "first", "count": 3, "enabled": True},
            None,
            {"ratio": 1.5},
        ]
    }


def test_array_index_leaf_coerces_element_type():
    body = build(sets=["nums.0=10", "nums.1=20"])
    assert body == {"nums": [10, 20]}
    assert build(sets=["matrix.0.1=7"]) == {"matrix": [[None, 7]]}
    with pytest.raises(BodyError, match="expected integer"):
        build(sets=["nums.0=abc"])


def test_array_index_rejects_negative_and_oversized_indices():
    with pytest.raises(BodyError, match="negative array index"):
        build(sets=["rules.-1.name=bad"])
    with pytest.raises(BodyError, match="negative array index"):
        build(sets=["nums.-2=1"])
    with pytest.raises(BodyError, match="exceeds maximum"):
        build(sets=[f"nums.{MAX_ARRAY_INDEX + 1}=1"])
    with pytest.raises(BodyError, match="exceeds maximum"):
        build(sets=[f"nums.{'9' * 4305}=1"])
    with pytest.raises(BodyError, match="cannot use array index"):
        build(sets=["0.name=bad"], body_schema=None)


def test_numeric_keys_stay_object_keys_when_schema_or_container_is_object():
    schema = {
        "type": "object",
        "properties": {"metadata": {"type": "object"}},
    }
    assert build(sets=["metadata.2025=value"], body_schema=schema) == {
        "metadata": {"2025": "value"}
    }
    assert build(set_jsons=['metadata={"2024": 1}'], sets=["metadata.2025=two"]) == {
        "metadata": {"2024": 1, "2025": "two"}
    }


def test_array_index_type_mismatch_errors():
    with pytest.raises(BodyError, match="not an array"):
        build(sets=["name=hello", "name.0=x"])
    with pytest.raises(BodyError, match="not an object"):
        build(sets=["nums.0=1", "nums.0.sub=x"])


def test_set_at_file_applies_schema_coercion(tmp_path):
    int_file = tmp_path / "n.txt"
    int_file.write_text("42\n")
    bool_file = tmp_path / "b.txt"
    bool_file.write_text("true\n")
    num_file = tmp_path / "f.txt"
    num_file.write_text("3.5\n")
    body = build(sets=[f"count=@{int_file}", f"enabled=@{bool_file}", f"ratio=@{num_file}"])
    assert body == {"count": 42, "enabled": True, "ratio": 3.5}

    bad_file = tmp_path / "bad.txt"
    bad_file.write_text("not-an-int\n")
    with pytest.raises(BodyError, match="expected integer"):
        build(sets=[f"count=@{bad_file}"])


def test_set_escapes_literal_leading_at():
    assert build(sets=[r"name=\@ada"]) == {"name": "@ada"}
    assert build(sets=[r"name=\@-"]) == {"name": "@-"}
    assert build(sets=[r"name=\\@ada"]) == {"name": r"\\@ada"}
    assert build(file_arg="-", sets=[r"name=\@-"], stdin=io.StringIO('{"count": 1}')) == {
        "count": 1,
        "name": "@-",
    }
