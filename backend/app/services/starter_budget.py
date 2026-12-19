"""A bounded shared admission window and short-lived single-flight receipts."""

from __future__ import annotations

from collections.abc import Awaitable
from typing import Any, cast
from uuid import uuid4

from redis.asyncio import Redis

# One transaction. A lease counts against the budget even on error/cancellation.
# Use Redis time across workers. A late worker cannot overwrite a newer result.
_CLAIM = """
local receipt = redis.call('GET',KEYS[1])
if receipt then return receipt end
local t = redis.call('TIME')
local now = tonumber(t[1])*1000+math.floor(tonumber(t[2])/1000)
redis.call('ZREMRANGEBYSCORE',KEYS[2],'-inf',now-60000)
if redis.call('ZCARD',KEYS[2]) >= tonumber(ARGV[2]) then return 'budget' end
redis.call('ZADD',KEYS[2],now,ARGV[1])
redis.call('EXPIRE',KEYS[2],61)
redis.call('SET',KEYS[1],ARGV[1],'EX',35)
return 'claimed'
"""
_COMPLETE = """
if redis.call('GET',KEYS[1]) == ARGV[1] then
  redis.call('SET',KEYS[1],ARGV[2],'EX',45)
end
"""


class SharedChecks:
    def __init__(self, url: str, timeout: float):
        self.client = Redis.from_url(
            url, decode_responses=True, socket_timeout=timeout, socket_connect_timeout=timeout
        )
        self.prefix = "odirag:{starter}:v2:"

    async def claim(self, key: str, limit: int) -> tuple[str, str]:
        token = "running:" + uuid4().hex
        result = await cast(
            Awaitable[Any],
            self.client.eval(_CLAIM, 2, self.prefix + key, self.prefix + "budget", token, limit),
        )
        return str(result), token

    async def finish(self, key: str, token: str, value: str) -> None:
        await cast(Awaitable[Any], self.client.eval(_COMPLETE, 1, self.prefix + key, token, value))

    async def close(self) -> None:
        await self.client.aclose()
