"""What a circuit or a device draws, from switching it off and on again.

The power of the house gives the watts. The current of each phase only tells
which phase it is: many small devices take more current than their power needs,
so current times voltage is too high for them.
"""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from statistics import fmean, median

# Time in seconds since 1970 and the value from then on, in order
type Samples = Sequence[tuple[float, float]]

# The tap and the switch are not at the same moment, and a sensor can spread a
# step over a few readings.
BEFORE_SWITCH = 10
AFTER_SWITCH = 20
# The shortest time to look at each level
SHORTEST = 30
STEP = 5
# How much each level may move
SPREAD_W = 15.0
SPREAD = 0.25
# How far the two steps of a test may differ. More means that something did not
# come back as it was, or that something else changed.
DRIFT_W = 5.0
DRIFT = 0.1
# No result is more exact than this.
RESOLUTION_W = 2.0
# One phase must take most of the change, and clearly more than the others.
PHASE_LEAD = 2.0
VOLTS = 230.0
# Some meters change the current in steps of 0.1 A only, which is 23 W.
PHASE_AMPS = 0.1
PHASE_FROM_W = 10.0


class Problem(StrEnum):
    """Why a test has no result."""

    TOO_SHORT = "too_short"
    NO_DATA = "no_data"
    UNSTEADY = "unsteady"


@dataclass(frozen=True)
class Result:
    # What it drew when it was switched off
    watts: float
    error: float
    phase: str | None = None
    # Both steps agree. If not, a device came back different, or something else
    # changed at the same time.
    confirmed: bool = True
    # What it drew after it was switched on, if that differs and is known
    after: float | None = None
    # What the house drew while it was off
    rest: float = 0.0


@dataclass(frozen=True)
class _Level:
    middle: float
    # Between the values that leave out the lowest and the highest tenth
    spread: float


def _level(
    samples: Samples, start: float, end: float, longest_gap: float | None
) -> _Level | None:
    times = [t for t, _ in samples]
    values = []
    at = start
    while at <= end:
        i = bisect_right(times, at) - 1
        if i < 0 or (longest_gap and at - times[i] > longest_gap):
            return None
        values.append(samples[i][1])
        at += STEP
    if not values:
        return None
    values.sort()
    tenth = len(values) // 10
    return _Level(median(values), values[-1 - tenth] - values[tenth])


def shortest_wait() -> int:
    """The time that each state must last, in seconds."""
    return BEFORE_SWITCH + AFTER_SWITCH + SHORTEST


def spread(
    samples: Samples, start: float, end: float, longest_gap: float
) -> float | None:
    """How much the house moved, to see if it is quiet enough for a test."""
    level = _level(samples, start, end, longest_gap)
    return level.spread if level else None


def is_steady(watts: float, spread: float) -> bool:
    return spread <= max(SPREAD_W, SPREAD * abs(watts))


def measure(
    house: Samples,
    off: float,
    on: float | None,
    end: float,
    currents: Mapping[str, Samples] | None = None,
    hold: float = 90,
    longest_gap: float | None = None,
    took: tuple[float, float] = (0.0, 0.0),
) -> Result | Problem:
    """off, on: when it was switched. on is None if it stayed off.
    end: until when nothing else was switched after that.
    hold: how far from each switch to look, so it may be off for hours.
    longest_gap: how old a reading may be. Without it, a value counts until the
    next one, because a history has only the changes.
    took: how long it took to switch off and on, for several switches."""
    settled = off + took[0] + AFTER_SWITCH
    until = end if on is None else on - BEFORE_SWITCH
    going_off = (
        (off - hold, off - BEFORE_SWITCH),
        (settled, min(off + took[0] + hold, until)),
    )
    spans = [going_off]
    if on is not None:
        # The level before comes second, so that both steps are "with minus without".
        spans.append(
            (
                (on + took[1] + AFTER_SWITCH, min(end, on + took[1] + hold)),
                (max(on - hold, settled), on - BEFORE_SWITCH),
            )
        )
    if any(b - a < SHORTEST for step in spans for a, b in step):
        return Problem.TOO_SHORT

    def step(samples: Samples, at: _Step) -> tuple[_Level, _Level] | None:
        with_it, without = (_level(samples, a, b, longest_gap) for a, b in at)
        return (with_it, without) if with_it and without else None

    first = step(house, going_off)
    if first is None:
        return Problem.NO_DATA
    watts = first[0].middle - first[1].middle
    moved = max(x.spread for x in first)
    if not is_steady(watts, moved) or watts < -SPREAD_W:
        return Problem.UNSTEADY
    # Half of what the levels moved, as they are medians.
    error = max(RESOLUTION_W, moved / 2)
    result = Result(watts, error, confirmed=False, rest=first[1].middle)
    counted = [going_off]

    if on is not None and (second := step(house, spans[1])):
        after = second[0].middle - second[1].middle
        moved = max(moved, *(x.spread for x in second))
        if is_steady(after, moved):
            drift = abs(watts - after)
            if drift <= max(DRIFT_W, DRIFT * abs(watts)):
                error = max(RESOLUTION_W, drift, moved / 2)
                middle = (watts + after) / 2
                result = replace(result, watts=middle, error=error, confirmed=True)
                counted = spans
            else:
                result = replace(result, after=max(0.0, after))

    steps: dict[str, float | None] = {}
    for name, samples in (currents or {}).items():
        found = [step(samples, at) for at in counted]
        known = [a.middle - b.middle for a, b in filter(None, found)]
        steps[name] = fmean(known) if len(known) == len(found) else None
    return replace(
        result, watts=max(0.0, result.watts), phase=_phase(steps, result.watts)
    )


type _Step = tuple[tuple[float, float], tuple[float, float]]


def _phase(steps: Mapping[str, float | None], watts: float) -> str | None:
    known = {name: amps for name, amps in steps.items() if amps is not None}
    if len(known) < max(2, len(steps)) or watts < PHASE_FROM_W:
        return None
    first, second = sorted(known, key=lambda n: known[n], reverse=True)[:2]
    amps = known[first]
    # Medians of 0.1 A steps are a little less than 0.1.
    clear = amps >= 0.9 * PHASE_AMPS and amps >= PHASE_LEAD * abs(known[second])
    return first if clear and amps * VOLTS >= watts / 2 else None


def combine(tests: Sequence[Result | Problem]) -> Result | Problem:
    """One result from all tests of the same circuit, in order.

    The last confirmed one counts. But a device that does not start again by itself
    is gone in a repeat: then both steps agree on too little. So a first test that
    found clearly more stays, and is not confirmed. If the first test has no result,
    nobody knows, so a repeat is not confirmed either."""
    results = [t for t in tests if isinstance(t, Result)]
    if not results:
        return tests[-1]
    first = results[0]
    best = next((r for r in reversed(results) if r.confirmed), first)
    if not first.confirmed and first.watts - best.watts > max(
        DRIFT_W, DRIFT * first.watts
    ):
        best = replace(first, after=best.watts)
    if best.confirmed and tests[0] not in results:
        # What it drew before the first switch is not known.
        best = replace(best, confirmed=False)
    phase = best.phase or next((r.phase for r in results if r.phase), None)
    return replace(best, phase=phase)
