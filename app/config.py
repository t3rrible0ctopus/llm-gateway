# Demo keys for local use only. Don't commit real keys.
# capacity = largest burst, rate = requests refilled per second
# daily_tokens = LLM tokens allowed per day
TEAMS = {
    "sk-alpha-local": {"name": "alpha", "capacity": 5, "rate": 0.2, "daily_tokens": 2000},
    "sk-beta-local": {"name": "beta", "capacity": 20, "rate": 1.0, "daily_tokens": 50000},
    # for loadtest/run.py: limits high enough to never get in the way
    "sk-load-local": {"name": "load", "capacity": 1_000_000, "rate": 1_000_000, "daily_tokens": 1_000_000_000},
}