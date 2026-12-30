from fastapi import Header, HTTPException, Request
from redis.exceptions import RedisError

from .config import TEAMS
from .metrics import REJECTED

# Runs inside Redis as one atomic step, so two requests can't take the same token.
TOKEN_BUCKET = """
local capacity, rate = tonumber(ARGV[1]), tonumber(ARGV[2])
local t = redis.call('TIME')
local now = t[1] + t[2] / 1000000
local saved = redis.call('HMGET', KEYS[1], 'tokens', 'ts')
local tokens = tonumber(saved[1]) or capacity
local ts = tonumber(saved[2]) or now

-- refill for the time that has passed, up to the capacity
tokens = math.min(capacity, tokens + math.max(0, now - ts) * rate)

local allowed, wait = 0, 0
if tokens >= 1 then
  tokens, allowed = tokens - 1, 1
else
  wait = math.ceil((1 - tokens) / rate)
end

redis.call('HSET', KEYS[1], 'tokens', tokens, 'ts', now)
redis.call('EXPIRE', KEYS[1], math.ceil(capacity / rate) + 1)
return {allowed, wait}
"""


async def check_limit(request: Request, authorization: str = Header("")):
    team = TEAMS.get(authorization.removeprefix("Bearer "))
    if team is None:
        REJECTED.labels("auth").inc()
        raise HTTPException(401, "missing or invalid API key")

    try:
        allowed, wait = await request.app.state.redis.eval(
            TOKEN_BUCKET, 1, f"bucket:{team['name']}", team["capacity"], team["rate"]
        )
    except RedisError:
        # Fail closed: without Redis we can't enforce limits.
        raise HTTPException(503, "rate limiter unavailable")

    if not allowed:
        REJECTED.labels("rate_limit").inc()
        raise HTTPException(429, "rate limit exceeded", {"Retry-After": str(wait)})
    return team