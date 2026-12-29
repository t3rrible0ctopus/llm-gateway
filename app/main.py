import os
from contextlib import asynccontextmanager

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import Response, StreamingResponse
from redis.asyncio import Redis

from .limits import check_limit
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


@app.post("/v1/chat/completions", dependencies=[Depends(check_limit)])
async def chat(request: Request):
    try:
        body = await request.json()
    except ValueError:
        raise HTTPException(400, "body must be JSON")
    if not isinstance(body, dict):
        raise HTTPException(400, "body must be a JSON object")

    result = await send_with_fallback(request.app.state.client, body)
    if result is None:
        raise HTTPException(502, "no provider available")

    name, upstream = result
    media_type = upstream.headers.get("content-type", "application/json")
    headers = {"x-provider": name}  # shows who answered

    if body.get("stream") and upstream.status_code == 200:
        async def relay():
            breaker = BREAKERS[name]
            tail = b""  # last few bytes, to check the stream really finished
            try:
                async for chunk in upstream.aiter_bytes():
                    tail = (tail + chunk)[-64:]
                    yield chunk
                if b"[DONE]" not in tail:
                    raise httpx.RemoteProtocolError("stream ended early")
                breaker.success()
            except httpx.RequestError:
                breaker.failure()
                # Too late to switch providers, so tell the client clearly.
                yield b'\n\ndata: {"error": {"message": "provider stream interrupted"}}\n\n'
            finally:
                breaker.probing = False  # also covers a client that disconnects
                await upstream.aclose()

        return StreamingResponse(relay(), media_type=media_type, headers=headers)

    return Response(upstream.content, upstream.status_code, headers, media_type)