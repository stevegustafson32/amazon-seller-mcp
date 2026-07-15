"""Token-bucket limiter behavior with a controllable fake clock."""

from __future__ import annotations

from amazon_seller_mcp.ingestion.ratelimit import TokenBucket


class FakeClock:
    def __init__(self):
        self.t = 0.0
        self.slept = 0.0

    def now(self):
        return self.t

    def sleep(self, s):
        self.slept += s
        self.t += s


def test_burst_then_block():
    clk = FakeClock()
    tb = TokenBucket(rate=1.0, burst=3.0, clock=clk.now, sleep=clk.sleep)
    # 3 immediate tokens (burst), 4th must wait ~1s at rate=1/s.
    for _ in range(3):
        assert tb.try_acquire()
    assert not tb.try_acquire()
    tb.acquire()  # blocks via fake sleep
    assert clk.slept >= 1.0


def test_refill_over_time():
    clk = FakeClock()
    tb = TokenBucket(rate=2.0, burst=2.0, clock=clk.now, sleep=clk.sleep)
    assert tb.try_acquire(2)
    assert not tb.try_acquire()
    clk.t += 1.0  # 1s -> +2 tokens
    assert tb.try_acquire(2)
