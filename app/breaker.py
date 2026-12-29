import time


class Breaker:
    """closed: use it. open: skip it. half-open: let one test request through."""

    def __init__(self, threshold: int = 3, cooldown: float = 30):
        self.threshold = threshold  # failures in a row before opening
        self.cooldown = cooldown    # seconds to wait before testing again
        self.failures = 0
        self.opened_at = None       # None means closed
        self.probing = False        # True while a test request is running

    def allow(self) -> bool:
        if self.opened_at is None:
            return True
        if self.probing or time.monotonic() - self.opened_at < self.cooldown:
            return False
        self.probing = True
        return True

    def success(self):
        self.failures, self.opened_at, self.probing = 0, None, False

    def failure(self):
        self.failures += 1
        if self.probing or self.failures >= self.threshold:
            self.opened_at = time.monotonic()
            self.probing = False