"""Deadlines as the event loop sees them.

A wall-clock bound in the gateway is a ``time.monotonic()`` value. Two places read it: timers
(``asyncio.wait_for``) and plain comparisons (``now >= deadline``). They do not agree to the last tick:
the event loop runs a timer as soon as the clock is within one clock resolution of it, so a timeout that
ends a wait *at* a deadline can fire slightly *before* ``time.monotonic()`` reaches that deadline. The
resolution is about a nanosecond on Linux and macOS and 15.6 ms on Windows.

Code that asked "has the deadline passed?" with a plain comparison right after such a timeout got "no" on
Windows — and then started the next piece of work with a few milliseconds of budget: a model call that
was dispatched only to be cut at once, leaving an uncertain slot hold behind. Every such question goes
through this module instead, where the last tick before a deadline counts as the deadline.
"""

from __future__ import annotations

import time

# One tick of the clock the event loop uses (the loop reads the same value at start-up).
TICK = time.get_clock_info("monotonic").resolution


def time_left(deadline: float) -> float:
    """Seconds until ``deadline`` (a ``time.monotonic()`` value); exactly 0.0 once it is reached — which
    includes the last clock tick before it, when the event loop already treats its timers as due."""
    left = deadline - time.monotonic()
    return 0.0 if left <= TICK else left


def expired(deadline: float | None) -> bool:
    """True when ``deadline`` is set and reached (see ``time_left``). ``None`` never expires."""
    return deadline is not None and time_left(deadline) <= 0.0
