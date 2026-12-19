"""Atomic Lua scripts for :class:`RedisCacheStore` using Redis server ``TIME``."""

from __future__ import annotations

_NOW_MS = """
local t = redis.call('TIME')
local now = tonumber(t[1]) * 1000 + math.floor(tonumber(t[2]) / 1000)
"""

_GEN_WT = """
local g = redis.call('HGET', KEYS[2], 'g')
if not g then
  g = string.format('%.0f', tonumber(t[1]) * 1000000 + tonumber(t[2]))
  redis.call('HSET', KEYS[2], 'g', g, 's', 0)
end
local wt = string.format('%.0f', redis.call('HINCRBY', KEYS[2], 's', 1))
"""

_SEQ_NEXT = (
    """
local t = redis.call('TIME')
"""
    + _GEN_WT
    + """
return {g, wt}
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
local doc = cjson.encode({v = ARGV[1], e = e, s = s, g = g, wt = wt})
redis.call('SET', KEYS[1], doc, 'PX', math.max(1, px))
return 1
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
    return 0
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
    + _GEN_WT
    + """
local existing = redis.call('GET', KEYS[1])
if not existing then return 0 end
local ok, doc = pcall(cjson.decode, existing)
if not ok or type(doc) ~= 'table' or not tonumber(doc.e) or tonumber(doc.e) <= now then
  return 0
end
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
doc.g = g
doc.wt = wt
local px = math.max(1, limit - now)
redis.call('SET', KEYS[1], cjson.encode(doc), 'PX', px)
return 1
"""
)

_FORGET_BEFORE = """
local existing = redis.call('GET', KEYS[1])
if not existing then return 0 end
local ok, doc = pcall(cjson.decode, existing)
if ok and type(doc) == 'table' and doc.wt ~= nil then
  local cg, cs = tonumber(ARGV[1]), tonumber(ARGV[2])
  local dg = tonumber(doc.g or 0)
  local ds = tonumber(doc.wt)
  if dg and ds and (dg > cg or (dg == cg and ds >= cs)) then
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
  local payload = cjson.encode({v = val, e = now + ttl_ms, s = cjson.null, g = g, wt = wt})
  redis.call('SET', KEYS[1], payload, 'PX', math.max(1, ttl_ms))
  return {'OK', val}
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
doc.g = g
doc.wt = wt
local limit = tonumber(doc.e)
if doc.s and doc.s ~= cjson.null and tonumber(doc.s) and tonumber(doc.s) > limit then
  limit = tonumber(doc.s)
end
local px = math.max(1, limit - now)
redis.call('SET', KEYS[1], cjson.encode(doc), 'PX', px)
return {'OK', updated}
"""
)

__all__ = [
    "_ADD",
    "_FORGET_BEFORE",
    "_GET",
    "_INCREMENT",
    "_MGET",
    "_PULL",
    "_PUT",
    "_SEQ_NEXT",
    "_TOUCH",
]
