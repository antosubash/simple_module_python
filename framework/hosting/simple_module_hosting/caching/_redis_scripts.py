"""Atomic Lua scripts for :class:`RedisCacheStore` using Redis server ``TIME``."""

from __future__ import annotations

_NOW_MS = """
local t = redis.call('TIME')
local now = tonumber(t[1]) * 1000 + math.floor(tonumber(t[2]) / 1000)
"""

_MAX_SEQ = 4503599627370494
_SEQ_BITS = 52
_SEQ_MASK = (1 << _SEQ_BITS) - 1
_GEN_BITS = 32
_GEN_MASK = (1 << _GEN_BITS) - 1

_GEN_WT = f"""
local ep = redis.call('HGET', KEYS[2], 'ep')
local g
if not ep then
  ep = string.format('%.0f', tonumber(t[1]) * 1000000 + tonumber(t[2]))
  g = 0
  redis.call('HSET', KEYS[2], 'ep', ep, 'g', '0', 's', 0)
else
  g = tonumber(redis.call('HGET', KEYS[2], 'g') or '0')
end
local s_num = redis.call('HINCRBY', KEYS[2], 's', 1)
if s_num > {_MAX_SEQ} then
  g = g + 1
  s_num = 1
  redis.call('HSET', KEYS[2], 'g', string.format('%.0f', g), 's', 1)
end
local g_str = string.format('%.0f', g)
local wt = string.format('%.0f', s_num)
"""

_CURRENT_EP = "return redis.call('HGET', KEYS[1], 'ep')"

_SEQ_NEXT = (
    """
local t = redis.call('TIME')
"""
    + _GEN_WT
    + """
return {ep, g_str, wt}
"""
)

_WRITE_ENTRY = (
    _GEN_WT
    + """
local ttl_ms = tonumber(ARGV[2])
local stale_ms = tonumber(ARGV[3])
local e = now + ttl_ms
local s = cjson.null
local px = ttl_ms
if stale_ms and stale_ms > 0 then
  s = now + stale_ms
  if s > e then px = stale_ms end
end
local doc = cjson.encode({v = ARGV[1], e = e, s = s, ep = ep, g = g_str, wt = wt})
redis.call('SET', KEYS[1], doc, 'PX', math.max(1, px))
return {1, ep, g_str, wt}
"""
)

_GET = (
    _NOW_MS
    + """
local existing = redis.call('GET', KEYS[1])
if not existing then return {now, false} end
return {now, existing}
"""
)

_MGET = (
    _NOW_MS
    + """
local vals = redis.call('MGET', unpack(KEYS))
return {now, vals}
"""
)

_PUT = _NOW_MS + _WRITE_ENTRY

_ADD = (
    _NOW_MS
    + """
local existing = redis.call('GET', KEYS[1])
if existing then
  local ok, doc = pcall(cjson.decode, existing)
  if ok and type(doc) == 'table' and tonumber(doc.e) and tonumber(doc.e) > now then
    return {0}
  end
end
"""
    + _WRITE_ENTRY
)

_PULL = (
    _NOW_MS
    + """
local existing = redis.call('GET', KEYS[1])
if not existing then return {now, false} end
redis.call('DEL', KEYS[1])
return {now, existing}
"""
)

_TOUCH = (
    _NOW_MS
    + """
local existing = redis.call('GET', KEYS[1])
if not existing then return {0} end
local ok, doc = pcall(cjson.decode, existing)
if not ok or type(doc) ~= 'table' or not tonumber(doc.e) or tonumber(doc.e) <= now then
  return {0}
end
"""
    + _GEN_WT
    + """
local new_e = now + tonumber(ARGV[1])
doc.e = new_e
local limit = new_e
if doc.s and doc.s ~= cjson.null and tonumber(doc.s) then
  local s = tonumber(doc.s)
  if s < new_e then
    doc.s = new_e
    s = new_e
  end
  if s > limit then limit = s end
end
doc.ep = ep
doc.g = g_str
doc.wt = wt
local px = math.max(1, limit - now)
redis.call('SET', KEYS[1], cjson.encode(doc), 'PX', px)
return {1, ep, g_str, wt}
"""
)


def _forget_before_script(mismatch_return: str) -> str:
    return f"""
local existing = redis.call('GET', KEYS[1])
if not existing then return 0 end
local ok, doc = pcall(cjson.decode, existing)
if ok and type(doc) == 'table' and doc.wt ~= nil then
  if not doc.ep or tostring(doc.ep) ~= ARGV[1] then
    {mismatch_return}
  end
  local cg, cs = tonumber(ARGV[2]), tonumber(ARGV[3])
  local dg, ds = tonumber(doc.g or 0), tonumber(doc.wt)
  if dg and ds and (dg > cg or (dg == cg and ds >= cs)) then
    return 0
  end
end
redis.call('DEL', KEYS[1])
return 1
"""


_FORGET_BEFORE = _forget_before_script("return 0")
_FORGET_BEFORE_CHECKED = _forget_before_script("return {-1, doc.ep and tostring(doc.ep) or ''}")

_FORGET_UNLESS_ALLOWED = """
local existing = redis.call('GET', KEYS[1])
if not existing then return 0 end
local ok, doc = pcall(cjson.decode, existing)
if ok and type(doc) == 'table' and doc.wt ~= nil and doc.ep then
  local dep, dg, ds = tostring(doc.ep), tonumber(doc.g or 0), tonumber(doc.wt)
  local saw_cur = false
  local cur_ep = KEYS[2] and redis.call('HGET', KEYS[2], 'ep') or false
  for i = 1, #ARGV, 3 do
    if cur_ep and ARGV[i] == tostring(cur_ep) then
      saw_cur = true
    end
    if dep == ARGV[i] then
      local cg, cs = tonumber(ARGV[i + 1]), tonumber(ARGV[i + 2])
      if dg and ds and (dg > cg or (dg == cg and ds >= cs)) then
        return 0
      end
    end
  end
  if cur_ep and not saw_cur and dep == tostring(cur_ep) then
    return 0
  end
end
redis.call('DEL', KEYS[1])
return 1
"""

_INCREMENT = (
    _NOW_MS
    + """
local MAX_SAFE = 9007199254740991
local amount = tonumber(ARGV[1])
local ttl_ms = tonumber(ARGV[2])
if not amount or amount > MAX_SAFE or amount < -MAX_SAFE then
  return {'ERR_OVERFLOW'}
end
local existing = redis.call('GET', KEYS[1])
local doc = nil
if existing then
  local ok, parsed = pcall(cjson.decode, existing)
  if ok and type(parsed) == 'table' and tonumber(parsed.e) and tonumber(parsed.e) > now then
    doc = parsed
  end
end
if not doc then
  if not ttl_ms or ttl_ms <= 0 then
    return {'NIL'}
  end
  local val = string.format('%.0f', amount)
  """
    + _GEN_WT
    + """
  local payload = cjson.encode(
    {v = val, e = now + ttl_ms, s = cjson.null, ep = ep, g = g_str, wt = wt}
  )
  redis.call('SET', KEYS[1], payload, 'PX', math.max(1, ttl_ms))
  return {'OK', val, ep, g_str, wt}
end
if type(doc.v) ~= 'string' or not string.match(doc.v, '^%-?%d+$') then
  return {'ERR_DECODE'}
end
local cur = tonumber(doc.v)
if not cur or cur > MAX_SAFE or cur < -MAX_SAFE then
  return {'ERR_OVERFLOW'}
end
if (amount > 0 and cur > MAX_SAFE - amount) or (amount < 0 and cur < -MAX_SAFE - amount) then
  return {'ERR_OVERFLOW'}
end
local updated = string.format('%.0f', cur + amount)
"""
    + _GEN_WT
    + """
doc.v = updated
doc.ep = ep
doc.g = g_str
doc.wt = wt
local limit = tonumber(doc.e)
if doc.s and doc.s ~= cjson.null and tonumber(doc.s) and tonumber(doc.s) > limit then
  limit = tonumber(doc.s)
end
local px = math.max(1, limit - now)
redis.call('SET', KEYS[1], cjson.encode(doc), 'PX', px)
return {'OK', updated, ep, g_str, wt}
"""
)


def pack_stamp(ep: int, gen: int, seq: int) -> int:
    return (ep << (_SEQ_BITS + _GEN_BITS)) | ((gen & _GEN_MASK) << _SEQ_BITS) | (seq & _SEQ_MASK)


def unpack_stamp(stamp: int) -> tuple[int, int, int]:
    ep = stamp >> (_SEQ_BITS + _GEN_BITS)
    gen = (stamp >> _SEQ_BITS) & _GEN_MASK
    seq = stamp & _SEQ_MASK
    return ep, gen, seq


def next_backoff_stamp(stamp: int) -> int:
    ep, gen, seq = unpack_stamp(stamp)
    return pack_stamp(ep, gen, seq + 1) if seq < _MAX_SEQ else pack_stamp(ep, gen + 1, 1)


__all__ = [
    "_ADD",
    "_CURRENT_EP",
    "_FORGET_BEFORE",
    "_FORGET_UNLESS_ALLOWED",
    "_GET",
    "_INCREMENT",
    "_MAX_SEQ",
    "_MGET",
    "_PULL",
    "_PUT",
    "_SEQ_NEXT",
    "_TOUCH",
    "next_backoff_stamp",
    "pack_stamp",
    "unpack_stamp",
]
