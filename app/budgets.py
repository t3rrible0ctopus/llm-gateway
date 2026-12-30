import json
import logging
from datetime import datetime, timezone

from fastapi import HTTPException
from redis.exceptions import RedisError

from .metrics import REJECTED

log = logging.getLogger("uvicorn.error")
DEFAULT_MAX_TOKENS = 512

# Check and add in one atomic step. Returns tokens left, or -1 if it won't fit.
RESERVE = """
local used = tonumber(redis.call('GET', KEYS[1]) or '0')
local estimate, budget = tonumber(ARGV[1]), tonumber(ARGV[2])
if used + estimate > budget then return -1 end
redis.call('INCRBY', KEYS[1], estimate)
redis.call('EXPIRE', KEYS[1], 172800)
return budget - used - estimate
"""


def estimate_tokens(body: dict) -> int:
    """Rough upper guess. Also caps the output so the guess means something."""
    limit = body.pop("max_completion_tokens", None) or body.get("max_tokens", DEFAULT_MAX_TOKENS)
    if not isinstance(limit, int) or limit < 1:
        raise HTTPException(400, "max_tokens must be a positive integer")
    body["max_tokens"] = limit
    body.pop("n", None)  # several answers per call would multiply the cost
    prompt = len(json.dumps(body.get("messages", []))) // 4  # ~4 chars per token
    return prompt + limit


async def reserve(redis, team: dict, estimate: int):
    day = datetime.now(timezone.utc).date()  # budgets reset at 00:00 UTC
    key = f"usage:{team['name']}:{day}"
    try:
        left = await redis.eval(RESERVE, 1, key, estimate, team["daily_tokens"])
    except RedisError:
        raise HTTPException(503, "budget store unavailable")
    if left < 0:
        REJECTED.labels("budget").inc()
        raise HTTPException(429, "daily token budget exceeded")
    return key, left


async def settle(redis, key: str, estimate: int, actual: int | None):
    """Swap the estimate for the real number. Unknown usage keeps the estimate."""
    if actual is None:
        return
    try:
        await redis.incrby(key, actual - estimate)
    except RedisError:
        log.warning("could not settle %s", key)


def read_usage(data: bytes) -> int | None:
    """Find total_tokens in a JSON reply or in the last lines of a stream."""
    for line in reversed(data.splitlines()):
        try:
            return int(json.loads(line.removeprefix(b"data:"))["usage"]["total_tokens"])
        except (ValueError, KeyError, TypeError):
            continue
    return None