"""Finds the runs of large devices in the power that no plug measures.

A run starts when the power jumps, and ends when it falls back by about as much.
What happens in between is kept as steps, because two devices with the same watts
often differ there: a coffee machine heats up, and then goes on with less.
"""

from __future__ import annotations

from collections.abc import Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from itertools import pairwise
from math import ceil, isnan, nan
from statistics import fmean, median

from .switching import VOLTS, Samples

GRID = 5
# A smaller jump can be anything.
MIN_WATTS = 250.0
# Two values next to each other are on the same level if they differ by less.
SAME_W = 60.0
SAME = 0.05
# A device does not draw exactly the same when it stops as when it started.
FIT_W = 100.0
FIT = 0.12
# A shorter run is a motor that starts, or two sensors that do not agree.
SHORTEST = 10
# After this time, it is not a run but something that was left on.
LONGEST = 6 * 3600
# How late a plug can report a change that the house shows already
PLUG_DELAY = 40
PLUG_SHARE = 0.6
# The share of the watts that has to be on one phase, and its lead on the next.
# It is less than for a test, because more happens at the same time.
PHASE_SHARE = 0.4
PHASE_LEAD = 1.4
PHASE_WINDOW = 60


@dataclass(frozen=True)
class Step:
    watts: float
    seconds: float


@dataclass(frozen=True)
class Run:
    # In seconds since 1970
    start: float
    steps: tuple[Step, ...]
    phase: str | None = None

    @property
    def seconds(self) -> float:
        return sum(s.seconds for s in self.steps)

    @property
    def kwh(self) -> float:
        return sum(s.watts * s.seconds for s in self.steps) / 3.6e6


@dataclass
class _Open:
    """A device that is on. Each step is its start and what was seen in it."""

    watts: float
    steps: list[tuple[float, list[float]]] = field(default_factory=list)


@dataclass(frozen=True)
class _Level:
    first: int
    last: int
    # At its start, over all of it, and at its end
    begins: float
    middle: float
    ends: float


def on_grid(samples: Samples, start: float, end: float) -> list[float]:
    """The mean of each part of the grid. A mean keeps the energy. A gap is NaN."""
    size = ceil((end - start) / GRID)
    total, covered = [0.0] * size, [0.0] * size
    for (a, value), (b, _) in pairwise([*samples, (end, nan)]):
        if isnan(value):
            continue
        at, until = max(a, start), min(b, end)
        while at < until:
            i = int((at - start) // GRID)
            to = min(until, start + (i + 1) * GRID)
            total[i] += value * (to - at)
            covered[i] += to - at
            at = to
    return [
        t / c if c >= GRID * 0.99 else nan for t, c in zip(total, covered, strict=True)
    ]


def _levels(power: Sequence[float]) -> Iterator[_Level | None]:
    """The parts in which nothing jumps. None is a gap."""
    i, size = 0, len(power)
    while i < size:
        if isnan(power[i]):
            yield None
            while i < size and isnan(power[i]):
                i += 1
            continue
        j = i
        while j + 1 < size and abs(power[j + 1] - power[j]) < max(
            SAME_W, SAME * abs(power[j])
        ):
            j += 1
        if j > i:
            part = power[i : j + 1]
            yield _Level(i, j, median(part[:3]), median(part), median(part[-3:]))
        i = j + 1


def _moment(power: Sequence[float], a: _Level, b: _Level) -> float:
    """When it changed, on the grid. The values between the levels tell it."""
    height = b.begins - a.ends
    between = power[a.last + 1 : b.first]
    share = sum(min(1.0, max(0.0, (x - a.ends) / height)) for x in between)
    return b.first - share


def _fits(difference: float, watts: float) -> bool:
    return abs(difference) <= max(FIT_W, FIT * watts)


def _runs(power: Sequence[float]) -> Iterator[tuple[float, float, _Open]]:
    """Each run with its start and end on the grid."""
    on: list[_Open] = []
    base = 0.0
    before: _Level | None = None
    for level in _levels(power):
        if level is None or before is None:
            on.clear()
            before = level
            base = level.ends if level else 0.0
            continue
        change = level.begins - before.ends
        jumps = abs(change) >= MIN_WATTS / 2
        at = _moment(power, before, level) if jumps else level.first
        if change >= MIN_WATTS:
            if not on:
                base = before.ends
            on.append(_Open(change, [(at, [])]))
        elif jumps and change < 0 and on:
            for closed in _closed(on, -change, level.begins - base):
                on.remove(closed)
                yield closed.steps[0][0], at, closed
            if on and not _fits(sum(o.watts for o in on) - level.begins + base, 0):
                last = on[-1]
                rest = level.begins - base - sum(o.watts for o in on[:-1])
                if 0 < rest < last.watts:
                    last.watts = rest
                    last.steps.append((at, []))
        if on:
            others = base + sum(o.watts for o in on[:-1])
            seen = level.middle - others
            if seen > 0:
                size = level.last - level.first + 1
                on[-1].steps[-1][1].extend([seen] * size)
            for old in [o for o in on if level.last - o.steps[0][0] > LONGEST / GRID]:
                on.remove(old)
        if not on:
            base = level.ends
        before = level


def _closed(on: Sequence[_Open], fall: float, left: float) -> Collection[_Open]:
    """What went off when the power fell. left: what is still on after it"""
    total = sum(o.watts for o in on)
    if left <= max(FIT_W, FIT * total):
        return list(on)
    fitting = [o for o in on if _fits(o.watts - fall, o.watts)]
    if fitting:
        return [min(reversed(fitting), key=lambda o: abs(o.watts - fall))]
    # It fell by less than the last device draws: that goes on with less.
    if fall < on[-1].watts:
        return []
    return [min(on, key=lambda o: abs(o.watts - fall))]


def find_runs(
    house: Samples,
    plugs: Collection[Samples],
    currents: Mapping[str, Samples],
    start: float,
    end: float,
) -> list[Run]:
    """The runs that start and end in this time."""
    power = on_grid(house, start, end)
    metered = [[0.0 if isnan(x) else x for x in on_grid(p, start, end)] for p in plugs]
    rest = [x - sum(p[i] for p in metered) for i, x in enumerate(power)]
    amps = {name: on_grid(samples, start, end) for name, samples in currents.items()}
    found = []
    for first, last, device in _runs(rest):
        steps = []
        times = [at for at, _ in device.steps]
        for (at, seen), to in zip(device.steps, [*times[1:], last], strict=True):
            watts = fmean(seen) if seen else device.watts
            steps.append(Step(watts, (to - at) * GRID))
        steps = _joined(steps)
        highest = max(s.watts for s in steps)
        short = (last - first) * GRID < SHORTEST
        if short or highest < MIN_WATTS or _is_late_plug(metered, first, last, highest):
            continue
        phase = _phase(amps, first, last, steps[0].watts)
        found.append(Run(start + first * GRID, tuple(steps), phase))
    return sorted(found, key=lambda r: r.start)


def _joined(steps: Collection[Step]) -> list[Step]:
    """Without steps so small that they are only the device warming up."""
    joined: list[Step] = []
    for step in steps:
        if joined and _fits(joined[-1].watts - step.watts, joined[-1].watts):
            last = joined.pop()
            seconds = last.seconds + step.seconds
            energy = last.watts * last.seconds + step.watts * step.seconds
            step = Step(energy / seconds, seconds)
        joined.append(step)
    return joined


def _is_late_plug(
    plugs: Collection[Sequence[float]], first: float, last: float, watts: float
) -> bool:
    """The house shows a metered device before its plug does."""
    if (last - first) * GRID > PLUG_DELAY:
        return False
    a = max(0, int(first) - PLUG_DELAY // GRID)
    b = int(last) + PLUG_DELAY // GRID + 1
    return any(max(p[a:b]) - min(p[a:b]) >= PLUG_SHARE * watts for p in plugs)


def _phase(
    amps: Mapping[str, Sequence[float]], first: float, last: float, watts: float
) -> str | None:
    window = PHASE_WINDOW // GRID
    a, b = int(first), ceil(last)
    during = slice(a + 1, max(a + 3, min(b, a + window)) + 1)
    before = slice(max(0, a - window // 2), max(1, a))

    def known(values: Sequence[float]) -> list[float]:
        return [x for x in values if not isnan(x)]

    rises = {}
    for name, values in amps.items():
        high, low = known(values[during]), known(values[before])
        if not high or not low:
            return None
        rises[name] = median(high) - fmean(low)
    if len(rises) < 2:
        return None
    phase, second = sorted(rises, key=lambda n: rises[n], reverse=True)[:2]
    share = rises[phase] * VOLTS / watts
    clear = rises[phase] >= PHASE_LEAD * abs(rises[second])
    return phase if clear and share >= PHASE_SHARE else None
