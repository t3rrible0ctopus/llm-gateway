from prometheus_client import Counter, Gauge, Histogram

# Counter only goes up, Gauge goes up and down, Histogram groups timings into buckets.
REQUESTS = Counter("gateway_requests_total", "Requests that reached routing", ["team", "provider", "outcome"])
LATENCY = Histogram("gateway_request_seconds", "Time until the reply finished", ["provider"],
                    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60, 120))
FAILURES = Counter("gateway_provider_failures_total", "Failed or skipped provider attempts", ["provider", "reason"])
REJECTED = Counter("gateway_rejected_total", "Requests refused by the gateway", ["reason"])
TOKENS = Counter("gateway_tokens_total", "Tokens reported by providers", ["team"])
CIRCUIT_OPEN = Gauge("gateway_circuit_open", "1 while a provider's circuit is not closed", ["provider"])