"""Regression tests for malformed Redis cache envelopes, stamps, and corrupt-key deletion."""

from __future__ import annotations

import json

import pytest
from simple_module_core.cache._failover import FailoverCacheStore
from simple_module_core.cache._memory import MemoryCacheStore
from simple_module_core.cache._types import CacheDecodeError
from simple_module_core.cache.repository import CacheRepository
from simple_module_hosting.caching import _redis_codec
from simple_module_hosting.caching._redis import RedisCacheStore
from simple_module_hosting.caching._redis_scripts import _MAX_SEQ


class _TinyRedis:
    def __init__(self) -> None:
        self.data: dict[str, str | bytes] = {}

    async def eval(self, script: str, numkeys: int, *args):
        keys = args[:numkeys]
        if "HGET', KEYS[1], 'ep'" in script:
            return "1"
        if "return {ep, g_str, wt}" in script:
            return ["1", "0", "1"]
        if "redis.call('DEL', KEYS[1])" in script:
            return [1000, self.data.pop(keys[0], None) or False]
        if "if not existing then return {now, false}" in script:
            return [1000, self.data.get(keys[0]) or False]
        if "cjson.encode({v = ARGV[1]" in script:
            self.data[keys[0]] = json.dumps(
                {"v": args[numkeys], "e": 9999999999999, "s": None, "ep": "1", "g": "0", "wt": "1"}
            )
            return [1, "1", "0", "1"]
        return [1]

    async def aclose(self) -> None:
        return None


@pytest.mark.parametrize(
    "raw_bad",
    [
        json.dumps({"v": '"x"', "e": 10**400}),
        '{"v": "x", "e": 9999999999999, "ep": 1, "wt": 1e999}',
        json.dumps({"v": '"x"', "e": 9999999999999, "ep": True, "wt": 1}),
        json.dumps({"v": '"x"', "e": 9999999999999, "ep": 1, "wt": 1.5}),
        json.dumps({"v": '"x"', "e": 9999999999999, "ep": 1, "wt": -1}),
        json.dumps({"v": '"x"', "e": 9999999999999, "ep": 1, "wt": _MAX_SEQ + 1}),
        json.dumps({"v": '"x"', "e": 9999999999999, "ep": "1_0", "wt": "1"}),
        json.dumps({"v": '"x"', "e": 9999999999999, "ep": "1", "wt": "1_0"}),
        json.dumps({"v": '"x"', "e": 9999999999999, "ep": "1", "wt": "\u0661"}),
        json.dumps({"v": '"x"', "e": 9999999999999, "ep": 1}),
        json.dumps({"v": '"x"', "e": 9999999999999, "g": 1}),
        '{"v": "x", "e": 9999999999999, "extra": ' + ("[" * 10000) + "1" + ("]" * 10000) + "}",
    ],
)
async def test_redis_decode_rejects_malformed_stamps_overflow_and_recursion(raw_bad: str) -> None:
    with pytest.raises(CacheDecodeError):
        _redis_codec.decode_envelope(raw_bad)
    fake = _TinyRedis()
    store = RedisCacheStore("redis://unused/0", factory=lambda: fake)
    fake.data["sm:cache:p:bad"] = raw_bad
    assert (
        await CacheRepository(store).platform().remember("bad", 10, lambda: "repaired")
        == "repaired"
    )
    ok_max = _redis_codec.decode_envelope(
        json.dumps({"v": '"x"', "e": 9999999999999, "ep": "1", "g": "0", "wt": str(_MAX_SEQ)})
    )
    assert ok_max is not None and ok_max.write_stamp is not None


async def test_redis_forget_deletes_corrupt_entry_and_broadcasts_to_secondary() -> None:
    fake = _TinyRedis()
    redis = RedisCacheStore("redis://unused/0", factory=lambda: fake)
    mem = MemoryCacheStore()
    await mem.put_entry("p:k", '"stale-mem"', 60)
    fake.data["sm:cache:p:k"] = json.dumps({"v": '"x"', "e": 9999999999999, "ep": 1, "wt": -1})

    fo = FailoverCacheStore([redis, mem])
    assert await fo.forget("p:k") is True
    assert "sm:cache:p:k" not in fake.data
    assert await mem.get_entry("p:k") is None


def test_redis_lua_scripts_include_ascii_and_range_stamp_validation() -> None:
    from simple_module_hosting.caching import _redis_scripts

    for script in (
        _redis_scripts._FORGET_BEFORE,
        _redis_scripts._FORGET_BEFORE_CHECKED,
        _redis_scripts._FORGET_UNLESS_ALLOWED,
        _redis_scripts._INCREMENT,
    ):
        assert "parse_doc_stamp" in script
        assert "^%d+$" in script
        assert str(_MAX_SEQ) in script
    assert "parse_doc_stamp(doc) == 'BAD'" in _redis_scripts._INCREMENT
    assert "return nil, nil" in _redis_scripts._PARSE_STAMP
    assert "if g == cjson.null then g = nil end" in _redis_scripts._PARSE_STAMP
    assert "^0*(%d+)$" in _redis_scripts._PARSE_STAMP
    null_gen = _redis_codec.decode_envelope(
        json.dumps({"v": '"x"', "e": 9999999999999, "ep": "1", "g": None, "wt": "8"})
    )
    assert null_gen is not None and null_gen.write_stamp is not None
    with pytest.raises(CacheDecodeError):
        _redis_codec.decode_envelope(
            json.dumps({"v": '"x"', "e": 9999999999999, "ep": "1", "g": False, "wt": "8"})
        )


async def test_redis_flush_escapes_glob_chars_in_custom_key_prefix() -> None:
    fake = _TinyRedis()
    store = RedisCacheStore("redis://unused/0", factory=lambda: fake, key_prefix="app:[v1]*:")
    assert store._prefix_pattern("p:") == r"app:\[v1\]\*:p:*"
    fake.data[r"app:[v1]*:p:a"] = "1"
    fake.data["app:v1x:p:b"] = "2"

    async def scan(cursor: int = 0, match: str = "*", count: int = 100):
        del cursor, count
        assert match == r"app:\[v1\]\*:*"
        return 0, ["app:[v1]*:p:a"]

    async def delete(*keys: str) -> int:
        return sum(1 for k in keys if fake.data.pop(k, None) is not None)

    fake.scan = scan  # type: ignore[attr-defined]
    fake.delete = delete  # type: ignore[attr-defined]
    assert await store.flush() == 1
    assert "app:v1x:p:b" in fake.data
