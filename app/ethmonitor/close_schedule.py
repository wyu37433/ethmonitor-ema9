"""Bounded REST polling aligned to closed-candle boundaries.

Scheduling is only a wake-up hint; market.checked_rows remains authoritative.
No websocket payload or local clock alone may authorize a signal.
"""
import math

PERIOD_SECONDS = {'5m': 300, '30m': 1800}


def wait_seconds(now, elapsed, poll_seconds, periods, offset_seconds=0.0, boundary_retry=False):
    """Keep the existing cadence, but wake 750 ms after the next boundary.

    The offset is exchange time minus local time. A missing offset is safe:
    it may delay detection but never bypasses the exchange-time validation.
    No tight retry loop is added at the boundary.
    """
    values = (now, elapsed, poll_seconds, offset_seconds)
    if not all(math.isfinite(v) for v in values) or poll_seconds <= 0:
        raise ValueError('Invalid scheduler timing')
    normal = max(0.1, poll_seconds - max(0.0, elapsed))
    exchange_now = now + offset_seconds
    deadlines = []
    for period in periods:
        step = PERIOD_SECONDS[period]
        phase = math.floor((exchange_now - .75) / step)
        started_phase = math.floor((exchange_now - max(0.0, elapsed) - .75) / step)
        if phase > started_phase:
            # A request started before close can finish after the scheduled wake.
            # Recheck promptly instead of missing this boundary for another poll.
            deadlines.append(.1)
        deadline = phase * step + step + .75
        deadlines.append(max(.1, deadline - exchange_now))
        if boundary_retry:
            base=math.floor(exchange_now/step)*step
            for phase_offset in (3.0,7.0):
                if base+phase_offset>exchange_now:
                    deadlines.append(max(.1,base+phase_offset-exchange_now))
    return min([normal] + deadlines)
