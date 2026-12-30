import asyncio
import statistics
import time

import httpx

GATEWAY = "http://127.0.0.1:8000/v1/chat/completions"
FAKE = "http://127.0.0.1:9000"
HEADERS = {"Authorization": "Bearer sk-load-local"}
BODY = {"model": "fake", "messages": [{"role": "user", "content": "hi"}]}
N = 1000  # requests per run


async def run(url, users, n=N):
    """Send n requests, with `users` of them in flight at any moment."""
    times, ok, backup, left = [], 0, 0, n

    async def user(client):
        nonlocal ok, backup, left
        while left > 0:
            left -= 1
            start = time.perf_counter()
            try:
                r = await client.post(url, json=BODY, headers=HEADERS)
            except httpx.RequestError:
                continue  # counts as a failure
            times.append((time.perf_counter() - start) * 1000)
            ok += r.status_code == 200
            backup += r.headers.get("x-provider") == "backup"

    async with httpx.AsyncClient(timeout=30) as client:
        began = time.perf_counter()
        await asyncio.gather(*(user(client) for _ in range(users)))
        elapsed = time.perf_counter() - began

    q = statistics.quantiles(times, n=100) if len(times) > 1 else [0] * 99
    return {"rps": n / elapsed, "p50": q[49], "p95": q[94],
            "ok": 100 * ok / n, "backup": 100 * backup / n}


async def main():
    rows = ["| Run | Users | Req/s | p50 ms | p95 ms | Success % | Backup % |",
            "|---|---|---|---|---|---|---|"]

    def add(name, users, r):
        rows.append(f"| {name} | {users} | {r['rps']:.0f} | {r['p50']:.1f} | "
                    f"{r['p95']:.1f} | {r['ok']:.1f} | {r['backup']:.1f} |")
        print(rows[-1])

    async with httpx.AsyncClient() as admin:
        await admin.post(f"{FAKE}/config", json={})
        await run(GATEWAY, 10, 100)  # warm-up, not recorded
        try:
            for users in (1, 10, 50):
                add("direct", users, await run(f"{FAKE}/v1/chat/completions", users))
                add("gateway", users, await run(GATEWAY, users))
            await admin.post(f"{FAKE}/config", json={"error_rate": 1})
            add("primary down", 10, await run(GATEWAY, 10))
        finally:
            await admin.post(f"{FAKE}/config", json={})

    with open("loadtest/results.md", "w") as f:
        f.write("\n".join(rows) + "\n")


asyncio.run(main())