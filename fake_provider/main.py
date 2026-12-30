import asyncio
import json
import random

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

app = FastAPI()


class Faults(BaseModel):
    delay: float = Field(0, ge=0)              # seconds before replying
    error_rate: float = Field(0, ge=0, le=1)   # share of requests that fail
    error_status: int = 500                    # e.g. 500 or 429
    die_after: int | None = None               # drop a stream after N words


faults = Faults()
WORDS = ["Hello", " from", " the", " fake", " provider", "."]
USAGE = {"prompt_tokens": 9, "completion_tokens": 6, "total_tokens": 15}


@app.post("/config")
def configure(new: Faults):
    # Each call replaces all settings; {} resets to healthy.
    global faults
    faults = new
    return faults


@app.post("/v1/chat/completions")
async def chat(request: Request):
    body = await request.json()
    f = faults
    await asyncio.sleep(f.delay)

    if random.random() < f.error_rate:
        return JSONResponse({"error": {"message": "injected failure"}}, f.error_status)

    if not body.get("stream"):
        message = {"role": "assistant", "content": "".join(WORDS)}
        return {"choices": [{"index": 0, "message": message, "finish_reason": "stop"}], "usage": USAGE}

    async def events():
        for i, word in enumerate(WORDS):
            if f.die_after is not None and i >= f.die_after:
                raise RuntimeError("injected mid-stream crash")
            chunk = {"choices": [{"index": 0, "delta": {"content": word}}]}
            yield f"data: {json.dumps(chunk)}\n\n"
            await asyncio.sleep(0.05)
        yield f"data: {json.dumps({'choices': [], 'usage': USAGE})}\n\n"
        yield "data: [DONE]\n\n"

    return StreamingResponse(events(), media_type="text/event-stream")