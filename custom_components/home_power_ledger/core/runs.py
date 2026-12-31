"""Finds the runs of large devices in the power that no plug measures.

A run starts when the power jumps, and ends when it falls back by about as much.
What happens in between is kept as steps, because two devices with the same watts
often differ there: a coffee machine heats up, and then goes on with less.
"""

from __future__ import annotations

from bisect import bisect_left, insort
from collections.abc import Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from itertools import pairwise
from math import ceil, inf, isnan, nan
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
# If this share of the smallest device is missing, one of them is off.
GONE = 0.5
# A shorter run is a motor that starts, or two sensors that do not agree.
SHORTEST = 10
# A run that lasts longer has to stay above what was there before.
LONG = 30 * 60
# After this time, it is not a run but something that was left on.
LONGEST = 6 * 3600
# A sensor that is gone for a moment has probably not changed.
SHORT_GAP = 30
# How late a plug can report a change that the house shows already
PLUG_DELAY = 40
PLUG_SHARE = 0.6
# What the house draws for most of this time, before and after, is always on. It does
# not stop for a moment. Less than that means that a plug and the house do not agree.
BASE_TIME = 15 * 60
BASE_SHARE = 0.3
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
        while on and (missing := _missing(on, level.middle - base)):
            # Something went off and nothing showed it, because the power fell slowly
            # or something else started at the same moment.
            gone = min(reversed(on), key=lambda o: abs(o.watts - missing))
            on.remove(gone)
            yield gone.steps[0][0], at, gone
        if on:
            seen = level.middle - base - sum(o.watts for o in on[:-1])
            size = level.last - level.first + 1
            on[-1].steps[-1][1].extend([max(0.0, seen)] * size)
            for old in [o for o in on if level.last - o.steps[0][0] > LONGEST / GRID]:
                on.remove(old)
        if not on:
            base = level.ends
        before = level


def _missing(on: Sequence[_Open], left: float) -> float:
    """What the devices should draw more than the house does, if it is much."""
    missing = sum(o.watts for o in on) - left
    return missing if missing > max(FIT_W, GONE * min(o.watts for o in on)) else 0.0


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


def without_plugs(
    house: Samples, plugs: Collection[Samples], start: float, end: float
) -> tuple[list[float], list[list[float]]]:
    """What no plug measures, and each plug, on the grid."""
    power = _filled(on_grid(house, start, end), SHORT_GAP // GRID)
    metered = [_of_plug(on_grid(_in_time(p, power, start), start, end)) for p in plugs]
    left = [x - sum(p[i] for p in metered) for i, x in enumerate(power)]
    return _without_dips(left, metered), metered


def find_runs(
    house: Samples,
    plugs: Collection[Samples],
    currents: Mapping[str, Samples],
    start: float,
    end: float,
) -> list[Run]:
    """The runs that start and end in this time."""
    rest, metered = without_plugs(house, plugs, start, end)
    amps = {name: on_grid(samples, start, end) for name, samples in currents.items()}
    low = _low(rest)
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
        if (last - first) * GRID > LONG and not _is_higher(
            rest[int(first) + 1 : int(last)], low[int(first)], steps[0].watts
        ):
            continue
        phase = _phase(amps, first, last, steps[0].watts)
        found.append(Run(start + first * GRID, tuple(steps), phase))
    return sorted(found, key=lambda r: r.start)


def _is_higher(during: Sequence[float], before: float, watts: float) -> bool:
    """A long run can be a mistake: something went off for a moment, and came back."""
    known = [x for x in during if not isnan(x)]
    return bool(known) and median(known) - before >= watts / 2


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


def _filled(values: Sequence[float], longest: float) -> list[float]:
    """Goes on with the last value in gaps up to this long."""
    filled: list[float] = []
    last, gap = nan, 0
    for x in values:
        gap = gap + 1 if isnan(x) else 0
        last = x if gap == 0 else last
        filled.append(last if gap <= longest else nan)
    return filled


def _low(power: Sequence[float]) -> list[float]:
    """What the house drew most of the time before each moment."""
    window = BASE_TIME // GRID
    low: list[float] = []
    ordered: list[float] = []
    for i, x in enumerate(power):
        if not isnan(x):
            insort(ordered, x)
        if i >= window and not isnan(old := power[i - window]):
            del ordered[bisect_left(ordered, old)]
        low.append(ordered[int(len(ordered) * BASE_SHARE)] if ordered else 0.0)
    return low


def _without_dips(
    power: Sequence[float], plugs: Collection[Sequence[float]]
) -> list[float]:
    """Lifts the power to the base where a plug has just changed. Elsewhere, a pause
    of a device is real."""
    delay = PLUG_DELAY // GRID
    changing = {
        j
        for p in plugs
        for i, (a, b) in enumerate(pairwise(p), 1)
        if abs(b - a) >= MIN_WATTS / 4
        for j in range(i - delay, i + delay + 1)
    }
    window = BASE_TIME // GRID
    low = _low(power)
    last = len(power) - 1
    return [
        max(x, 0.0, min(low[i], low[min(last, i + window - 1)])) if i in changing else x
        for i, x in enumerate(power)
    ]


def _of_plug(values: Sequence[float]) -> list[float]:
    """In a long gap, a plug that was off stays off. If it was on, nobody knows."""
    held = _filled(values, inf)
    short = _filled(values, SHORT_GAP // GRID)
    return [
        0.0 if isnan(h) else h if h < MIN_WATTS / 2 else s
        for h, s in zip(held, short, strict=True)
    ]


def _in_time(plug: Samples, house: Sequence[float], start: float) -> Samples:
    """Moves each jump of a plug to the moment when the house shows it.

    Otherwise the plug is taken off too late, and the rest shows a run that was
    not there, or falls below nothing."""
    moved: list[tuple[float, float]] = []
    before = 0.0
    for time, value in plug:
        jump = value - before
        if moved and abs(jump) >= MIN_WATTS / 2:
            now = int((time - start) // GRID)
            first = max(1, now - PLUG_DELAY // GRID)
            best, seen = 0, PLUG_SHARE * abs(jump)
            for i in range(first, min(now + 2, len(house) - 1)):
                change = (house[i + 1] - house[i - 1]) * (1 if jump > 0 else -1)
                if change > seen:
                    best, seen = i, change
            if best:
                time = max(moved[-1][0], min(time, start + best * GRID))
        moved.append((time, value))
        before = 0.0 if isnan(value) else value
    return moved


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
