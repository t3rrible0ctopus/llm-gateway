from datetime import datetime, timezone

from fastapi import Header, HTTPException
from redis.exceptions import RedisError

from .config import TEAMS
from .metrics import REJECTED

# Rate limit and budget reservation in one atomic script: one round trip.
# Returns {0, tokens left}, {1, seconds to wait} or {2, 0} for over budget.
ADMIT = """
local capacity, rate = tonumber(ARGV[1]), tonumber(ARGV[2])
local estimate, budget = tonumber(ARGV[3]), tonumber(ARGV[4])

-- 1. token bucket (KEYS[1])
local t = redis.call('TIME')
local now = t[1] + t[2] / 1000000
local saved = redis.call('HMGET', KEYS[1], 'tokens', 'ts')
local tokens = tonumber(saved[1]) or capacity
local ts = tonumber(saved[2]) or now
tokens = math.min(capacity, tokens + math.max(0, now - ts) * rate)

local wait = 0
if tokens >= 1 then tokens = tokens - 1
else wait = math.ceil((1 - tokens) / rate) end
redis.call('HSET', KEYS[1], 'tokens', tokens, 'ts', now)
redis.call('EXPIRE', KEYS[1], math.ceil(capacity / rate) + 1)
if wait > 0 then return {1, wait} end

-- 2. daily budget (KEYS[2])
local used = tonumber(redis.call('GET', KEYS[2]) or '0')
if used + estimate > budget then return {2, 0} end
redis.call('INCRBY', KEYS[2], estimate)
redis.call('EXPIRE', KEYS[2], 172800)
return {0, budget - used - estimate}
"""


def check_key(authorization: str = Header("")) -> dict:
    team = TEAMS.get(authorization.removeprefix("Bearer "))
    if team is None:
        REJECTED.labels("auth").inc()
        raise HTTPException(401, "missing or invalid API key")
    return team


async def admit(redis, team: dict, estimate: int):
    """Return (usage key, tokens left), or refuse the request."""
    day = datetime.now(timezone.utc).date()  # budgets reset at 00:00 UTC
    key = f"usage:{team['name']}:{day}"
    try:
        status, value = await redis.eval(
            ADMIT, 2, f"bucket:{team['name']}", key,
            team["capacity"], team["rate"], estimate, team["daily_tokens"],
        )
    except RedisError:
        # Fail closed: without Redis we can't enforce limits.
        raise HTTPException(503, "rate limiter unavailable")

    if status == 1:
        REJECTED.labels("rate_limit").inc()
        raise HTTPException(429, "rate limit exceeded", {"Retry-After": str(value)})
    if status == 2:
        REJECTED.labels("budget").inc()
        raise HTTPException(429, "daily token budget exceeded")
    return key, value