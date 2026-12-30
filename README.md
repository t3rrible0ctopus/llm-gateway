# LLM Gateway with Smart Fallbacks

A small FastAPI proxy that sits between your app and LLM providers. If the primary provider fails, requests go to a backup.

```
client → gateway (:8000) → primary (:9000, fake provider by default)
                             ↓ on failure
                           backup  (:11434, Ollama)
```

## Load test results

Measured on one Windows laptop, with the gateway, fake providers and load generator sharing its CPU and Redis in Docker. 1,000 requests per run; values are from two runs.

| Users | Direct p50 | Gateway p50 | Gateway p95 | Gateway req/s |
|---|---|---|---|---|
| 1 | 5 ms | 18 ms | 24–28 ms | 49–53 |
| 10 | 35–42 ms | 104–126 ms | 179–238 ms | 70–89 |
| 50 | 363–366 ms | 698–783 ms | 1.7–1.9 s | 54–60 |

**With the primary provider failing every request, 100% of requests still succeeded** through the backup (10 users, both runs).

These use an instant fake provider and non-streaming requests, so they show gateway overhead, not model speed. Run `python loadtest/run.py` to reproduce; it needs a second fake on port 9001 set as `BACKUP_URL`.

## Features

- Per-team API keys and token bucket rate limits in Redis
- Daily token budgets: reserve an estimate, then settle with real usage
- Prometheus metrics at `/metrics`: requests, latency, failures, rejections, tokens, circuit state
- OpenAI-style `/v1/chat/completions`, with and without streaming
- Fallback on connection errors, timeouts, 429 and 5xx
- Circuit breaker per provider: opens after 3 failures in a row, sends a test request after 30 s
- Broken or cut-off streams count as failures and end with an error event
- `x-provider` response header shows who answered
- Fake provider that injects delays, errors and mid-stream crashes

## Setup (Windows PowerShell)

Needs Python 3.10+ [Ollama](https://ollama.com) and Docker.

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
ollama pull qwen2.5:7b
docker compose up -d   # Redis, Prometheus, Grafana
```

## Run

Use one terminal each, with the virtual environment activated:

```powershell
uvicorn fake_provider.main:app --port 9000   # terminal 1
uvicorn app.main:app --reload                # terminal 2
```

Send a request from a third:

```powershell
$body = '{"model":"qwen2.5:7b","messages":[{"role":"user","content":"hi"}]}'
irm http://localhost:8000/v1/chat/completions -Method Post -ContentType application/json -Body $body -Headers @{Authorization='Bearer sk-alpha-local'}
```

The fake primary answers. To get a real reply from Ollama, make the primary fail as shown below.

## Dashboard

Open http://localhost:3000 (login `admin` / `admin`), then Dashboards → LLM Gateway.

## Break things on purpose

```powershell
irm http://localhost:9000/config -Method Post -ContentType application/json -Body '{"error_rate":1,"error_status":429}'
```

| Setting | Effect |
|---|---|
| `delay` | Seconds to wait before replying |
| `error_rate` | Share of requests that fail, from 0 to 1 |
| `error_status` | Status code for failures |
| `die_after` | Crash a stream after this many words |

Each call replaces all settings. Send `{}` to reset.

## Configuration

| Variable | Default |
|---|---|
| `UPSTREAM_URL` (primary) | `http://localhost:9000` |
| `BACKUP_URL` | `http://localhost:11434` |
| `REDIS_URL` | `redis://localhost:6379` |

Teams, demo keys and limits are in `app/config.py`.

## Limitations

- Demo API keys are hardcoded, so run it locally only
- Breaker state is in memory and resets on restart
- Both providers receive the same request body, including the model name
- No failover once a stream has started
- Token estimates are rough; replies are capped at 512 tokens unless `max_tokens` is set
- Interrupted streams are charged the full estimate
- `/metrics` needs no API key

## Planned

- [ ] OpenAI and Anthropic adapters
- [ ] OpenTelemetry tracing
- [ ] Automated tests
- [ ] Lower gateway overhead