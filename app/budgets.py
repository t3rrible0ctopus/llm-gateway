import json
import logging

from fastapi import HTTPException
from redis.exceptions import RedisError

log = logging.getLogger("uvicorn.error")
DEFAULT_MAX_TOKENS = 512

def estimate_tokens(body: dict) -> int:
    """Rough upper guess. Also caps the output so the guess means something."""
    limit = body.pop("max_completion_tokens", None) or body.get("max_tokens", DEFAULT_MAX_TOKENS)
    if not isinstance(limit, int) or limit < 1:
        raise HTTPException(400, "max_tokens must be a positive integer")
    body["max_tokens"] = limit
    body.pop("n", None)  # several answers per call would multiply the cost
    prompt = len(json.dumps(body.get("messages", []))) // 4  # ~4 chars per token
    return prompt + limit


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