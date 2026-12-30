# Demo keys for local use only. Don't commit real keys.
# capacity = largest burst, rate = requests refilled per second
# daily_tokens = LLM tokens allowed per day
TEAMS = {
    "sk-alpha-local": {"name": "alpha", "capacity": 5, "rate": 0.2, "daily_tokens": 2000},
    "sk-beta-local": {"name": "beta", "capacity": 20, "rate": 1.0, "daily_tokens": 50000},
}