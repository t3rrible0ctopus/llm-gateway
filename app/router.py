import logging
import os

import httpx

from .breaker import Breaker
from .metrics import CIRCUIT_OPEN, FAILURES

log = logging.getLogger("uvicorn.error")

# Tried in this order.
PROVIDERS = [
    ("primary", os.getenv("UPSTREAM_URL", "http://localhost:9000")),
    ("backup", os.getenv("BACKUP_URL", "http://localhost:11434")),
]

# One breaker per provider. Kept in memory, so a restart resets them.
BREAKERS = {name: Breaker() for name, _ in PROVIDERS}
for _name, _breaker in BREAKERS.items():
    # read at scrape time, so it is always current
    CIRCUIT_OPEN.labels(_name).set_function(lambda b=_breaker: int(b.opened_at is not None))


def should_fall_back(status: int) -> bool:
    # 429 = rate limited, 5xx = provider broken.
    return status == 429 or status >= 500


async def send_with_fallback(client: httpx.AsyncClient, body: dict):
    """Return (provider name, response) from the first provider that works."""
    last = None  # most recent error reply, in case every provider fails
    for name, url in PROVIDERS:
        breaker = BREAKERS[name]
        if not breaker.allow():
            log.warning("%s skipped: circuit open", name)
            FAILURES.labels(name, "circuit_open").inc()
            continue
        req = client.build_request("POST", f"{url}/v1/chat/completions", json=body)
        try:
            res = await client.send(req, stream=True)
            # Read the whole body now unless we're going to relay a stream,
            # so a connection that drops halfway can still fall back.
            if not (body.get("stream") and res.status_code == 200):
                try:
                    await res.aread()
                finally:
                    await res.aclose()
        except httpx.RequestError as e:  # refused, timed out, dropped
            log.warning("%s failed: %s", name, type(e).__name__)
            breaker.failure()
            FAILURES.labels(name, type(e).__name__).inc()
            continue
        except BaseException:  # e.g. the request was cancelled
            breaker.probing = False  # don't leave the test slot stuck
            raise

        if not should_fall_back(res.status_code):
            # A 200 stream isn't a success yet; main.py reports how it ends.
            if not (body.get("stream") and res.status_code == 200):
                breaker.success()
            return name, res
        log.warning("%s returned %s", name, res.status_code)
        breaker.failure()
        FAILURES.labels(name, str(res.status_code)).inc()
        last = (name, res)

    return last  # None if nothing replied or all were skipped