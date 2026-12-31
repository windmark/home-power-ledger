"""The power of a made-up kitchen, as a sensor shows it: only the changes."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from tests.home import ZONE

BASE_W = 300.0
VOLTS = 230.0
# Watts and seconds of each step
MICROWAVE = ((1500.0, 28.0),)
COFFEE_COLD = ((1600.0, 70.0), (1000.0, 150.0))
COFFEE_WARM = ((1000.0, 150.0),)
KETTLE = ((2000.0, 200.0),)

type Use = tuple[float, tuple[tuple[float, float], ...], str]


def at(day: int, time: str) -> float:
    hour, minute = map(int, time.split(":"))
    return datetime(2026, 12, day, hour, minute, tzinfo=ZONE).timestamp()


def power(uses: Sequence[Use], start: float, base: float = BASE_W):
    """The samples of the house or of a phase."""
    changes = []
    for begin, steps, _ in uses:
        time = begin
        for watts, seconds in steps:
            changes += [(time, watts), (time + seconds, -watts)]
            time += seconds
    level, samples = base, [(start, base)]
    for time, watts in sorted(changes):
        level += watts
        if samples[-1][0] == time:
            samples.pop()
        samples.append((time, level))
    return samples


def currents(uses: Sequence[Use], start: float):
    return {
        phase: [
            (time, watts / VOLTS)
            for time, watts in power([u for u in uses if u[2] == phase], start)
        ]
        for phase in ("L1", "L2", "L3")
    }
