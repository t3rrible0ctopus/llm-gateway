import os
import time
from contextlib import asynccontextmanager

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import Response, StreamingResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from starlette.background import BackgroundTask
from redis.asyncio import Redis

from .budgets import estimate_tokens, read_usage, settle
from .limits import admit, check_key
from .metrics import LATENCY, REQUESTS, TOKENS
from .router import BREAKERS, send_with_fallback


@asynccontextmanager
async def lifespan(app: FastAPI):
    # One shared client, so connections are reused across requests.
    # read=120 is the longest silent gap allowed, not a cap on the whole answer.
    timeout = httpx.Timeout(connect=3, read=120, write=10, pool=5)
    async with httpx.AsyncClient(timeout=timeout) as client:
        app.state.client = client
        url = os.getenv("REDIS_URL", "redis://localhost:6379")
        app.state.redis = Redis.from_url(url, socket_timeout=1)
        yield
        await app.state.redis.aclose()


app = FastAPI(lifespan=lifespan)


def record(team: dict, provider: str, outcome, start: float, tokens: int | None = None):
    REQUESTS.labels(team["name"], provider, str(outcome)).inc()
    LATENCY.labels(provider).observe(time.perf_counter() - start)
    if tokens:
        TOKENS.labels(team["name"]).inc(tokens)


@app.get("/metrics")
def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.post("/v1/chat/completions")
async def chat(request: Request, team: dict = Depends(check_key)):
    try:
        body = await request.json()
    except ValueError:
        raise HTTPException(400, "body must be JSON")
    if not isinstance(body, dict):
        raise HTTPException(400, "body must be a JSON object")

    estimate = estimate_tokens(body)
    if body.get("stream"):
        body["stream_options"] = {"include_usage": True}  # usage in the last chunk
    redis = request.app.state.redis
    key, left = await admit(redis, team, estimate)

    start = time.perf_counter()
    result = await send_with_fallback(request.app.state.client, body)
    if result is None:
        await settle(redis, key, estimate, 0)  # nothing ran, so refund
        record(team, "none", 502, start)
        raise HTTPException(502, "no provider available")

    name, upstream = result
    media_type = upstream.headers.get("content-type", "application/json")
    headers = {"x-provider": name, "x-budget-remaining": str(left)}

    if body.get("stream") and upstream.status_code == 200:
        async def relay():
            breaker = BREAKERS[name]
            tail = b""  # end of the stream: holds usage and [DONE]
            outcome = "cancelled"  # stays this way if the client leaves
            try:
                async for chunk in upstream.aiter_bytes():
                    tail = (tail + chunk)[-4096:]
                    yield chunk
                if b"[DONE]" not in tail:
                    raise httpx.RemoteProtocolError("stream ended early")
                breaker.success()
                outcome = 200
            except httpx.RequestError:
                breaker.failure()
                outcome = "interrupted"
                # Too late to switch providers, so tell the client clearly.
                yield b'\n\ndata: {"error": {"message": "provider stream interrupted"}}\n\n'
            finally:
                breaker.probing = False  # also covers a client that disconnects
                await upstream.aclose()
                used = read_usage(tail)
                record(team, name, outcome, start, used)
                await settle(redis, key, estimate, used)

        return StreamingResponse(relay(), media_type=media_type, headers=headers)

    actual = read_usage(upstream.content) if upstream.status_code == 200 else 0
    record(team, name, upstream.status_code, start, actual)
    return Response(
        upstream.content, upstream.status_code, headers, media_type,
        background=BackgroundTask(settle, redis, key, estimate, actual),  # after sending
    )