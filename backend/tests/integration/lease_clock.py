"""Test scheduler for a single heartbeat, with a real timeout on stuck I/O."""

import asyncio
from types import SimpleNamespace

from app.services import evaluation


def lease_clock(monkeypatch, *, first_wakeup=None):
    """Advance only the heartbeat's clock. The outer real-time guard stays live."""
    now = 0.0

    async def advance(delay):
        nonlocal now
        if now == 0 and first_wakeup is not None:
            delay = max(delay, first_wakeup)
        now += delay
        await asyncio.sleep(0)

    # Rebase each remaining lease budget onto the real loop. A stuck checkout
    # still times out even if it never calls the simulated sleep again.
    clock = SimpleNamespace(time=lambda: now)
    scheduler = SimpleNamespace(
        get_running_loop=lambda: clock,
        sleep=advance,
        timeout_at=lambda deadline: asyncio.timeout(deadline - now),
    )
    monkeypatch.setattr(evaluation, "asyncio", scheduler)
    return clock.time
