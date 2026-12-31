"""Groups runs that look alike, so that one name fits all of them."""

from __future__ import annotations

from collections import Counter
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, tzinfo
from itertools import pairwise
from math import hypot, inf, log, sqrt
from statistics import median

from .catalogue import Look
from .runs import Run

# How far the watts of two runs of one device may differ
SAME_WATTS = 0.07
# The same device can run for 30 seconds or for 2 minutes, but rarely for 10.
SAME_LENGTH = 4.0
# A step that is shorter does not tell much.
SHORT_STEP = 15
MIN_RUNS = 4
MIN_DAYS = 2
# With a longer break it is another use.
BREAK = 20 * 60
# A hob or an oven switches on and off by itself: this often, with these breaks
CYCLES = 4
CYCLE_BREAK = 12 * 60
# A device that is still warm does its last step only. It lasts about as long.
WARM = 60 * 60
WARM_LENGTH = 2.0
# Part of the short runs that has to come soon after a full one. By chance, it is
# only a few in a hundred.
WARM_SHARE = 1 / 3
# A timer switches at multiples of this. What is measured is a little shorter.
TIMER = 30
TIMER_EARLY = 5
TIMER_LATE = 2
TIMER_LONGEST = 200
# By chance, this share of all lengths is round.
TIMER_CHANCE = (TIMER_EARLY + TIMER_LATE + 1) / TIMER


@dataclass(frozen=True)
class Shape:
    """One way in which a device runs."""

    # Of each step
    watts: tuple[float, ...]
    seconds: float
    # On and off in turns. A single use cannot tell, so it can be unknown.
    cycles: bool | None = False


@dataclass(frozen=True)
class Known:
    """What was named."""

    key: str
    shapes: tuple[Shape, ...]
    phase: str | None
    # The starts of runs that somebody has corrected by hand
    added: frozenset[float] = frozenset()
    removed: frozenset[float] = frozenset()


@dataclass(frozen=True)
class Pattern:
    shapes: tuple[Shape, ...]
    phase: str | None
    # In the order of time
    runs: tuple[Run, ...]
    # The key of what was named
    known: str | None = None

    @property
    def kwh(self) -> float:
        return sum(r.kwh for r in self.runs)


type _Item = tuple[Run, Shape]


def watts_of(run: Run) -> tuple[float, ...]:
    """Of each step, without the short ones."""
    steps = [s.watts for s in run.steps if s.seconds >= SHORT_STEP]
    return tuple(steps or [max(s.watts for s in run.steps)])


def _off(a: Sequence[float], b: Sequence[float]) -> float:
    """How far the watts are apart. 1 is just the same device."""
    if len(a) != len(b):
        return inf
    return max(abs(x / y - 1) for x, y in zip(a, b, strict=True)) / SAME_WATTS


def distance(a: Shape, b: Shape) -> float:
    watts = _off(a.watts, b.watts)
    length = abs(log(a.seconds / b.seconds)) / log(SAME_LENGTH)
    cycles = None in (a.cycles, b.cycles) or a.cycles == b.cycles
    if not cycles or max(watts, length) > 1:
        return inf
    return hypot(watts, length)


def same_phase(a: str | None, b: str | None) -> bool:
    """Not every run shows its phase."""
    return a is None or b is None or a == b


def _with_shapes(runs: Sequence[Run]) -> list[_Item]:
    """Whether a run is one of many in a row can only be seen with the others."""
    watts = [watts_of(r) for r in runs]
    row = [1] * len(runs)
    chain: list[list[int]] = []
    for i, run in enumerate(runs):
        chain = [
            c
            for c in chain
            if run.start - runs[c[-1]].start - runs[c[-1]].seconds <= CYCLE_BREAK
        ]
        for c in chain:
            last = runs[c[-1]]
            if (
                _off(watts[i], watts[c[-1]]) <= 1
                and same_phase(run.phase, last.phase)
                and run.start >= last.start + last.seconds
            ):
                c.append(i)
                break
        else:
            chain.append(c := [i])
        for j in c:
            row[j] = len(c)
    return [
        (r, Shape(w, r.seconds, n >= CYCLES))
        for r, w, n in zip(runs, watts, row, strict=True)
    ]


def _middle(items: Collection[_Item]) -> Shape:
    shapes = [s for _, s in items]
    return Shape(
        tuple(median(x) for x in zip(*(s.watts for s in shapes), strict=True)),
        median(s.seconds for s in shapes),
        shapes[0].cycles,
    )


def _days(runs: Collection[Run], zone: tzinfo) -> int:
    return len({datetime.fromtimestamp(r.start, zone).date() for r in runs})


@dataclass
class _Group:
    shapes: tuple[Shape, ...]
    phase: str | None
    items: list[_Item]
    added: frozenset[float] = frozenset()
    removed: frozenset[float] = frozenset()

    def distance(self, item: _Item) -> float:
        # What somebody said counts more than what it looks like.
        if item[0].start in self.added:
            return -1.0
        if item[0].start in self.removed:
            return inf
        if not same_phase(item[0].phase, self.phase):
            return inf
        return min(distance(item[1], s) for s in self.shapes)


def _nearest(item: _Item, groups: Sequence[_Group]) -> _Group | None:
    best = min(groups, key=lambda g: g.distance(item), default=None)
    return best if best and best.distance(item) < inf else None


def find_patterns(
    runs: Sequence[Run], known: Collection[Known], zone: tzinfo
) -> list[Pattern]:
    """What was named comes first. The others are sorted by their energy."""
    items = _with_shapes(sorted(runs, key=lambda r: r.start))
    named = {k.key: _Group(k.shapes, k.phase, [], k.added, k.removed) for k in known}
    left = []
    for item in items:
        if group := _nearest(item, list(named.values())):
            group.items.append(item)
        else:
            left.append(item)

    def patterns(groups: Mapping[str | None, Sequence[_Group]]) -> list[Pattern]:
        return [
            Pattern(
                g.shapes,
                g.phase,
                tuple(sorted((r for r, _ in g.items), key=lambda r: r.start)),
                key,
            )
            for key, of_key in groups.items()
            for g in of_key
        ]

    # A run without a phase joins what is there. It must not connect two phases.
    groups = _group([i for i in left if i[0].phase], zone)
    without = []
    for item in left:
        if not item[0].phase:
            if group := _nearest(item, groups):
                group.items.append(item)
            else:
                without.append(item)
    groups = _merge_variants([*groups, *_group(without, zone)])
    found = [
        p
        for p in patterns({None: groups})
        if len(p.runs) >= MIN_RUNS and _days(p.runs, zone) >= MIN_DAYS
    ]
    found.sort(key=lambda p: p.kwh, reverse=True)
    return patterns({key: [g] for key, g in named.items()}) + found


def _group(items: Collection[_Item], zone: tzinfo) -> list[_Group]:
    """Always takes next what comes back on the most days, and uses the most."""
    left = list(items)
    groups = []

    def alike(shape: Shape, phase: str | None) -> list[_Item]:
        return [i for i in left if i[0].phase == phase and distance(i[1], shape) < inf]

    def weight(group: Collection[_Item]) -> float:
        runs = [r for r, _ in group]
        return _days(runs, zone) * sqrt(sum(r.kwh for r in runs))

    while left:
        best = max((alike(s, r.phase) for r, s in left), key=weight)
        # Its middle is a better start than any single run.
        phase = best[0][0].phase
        best = max(best, alike(_middle(best), phase), key=weight)
        groups.append(_Group((_middle(best),), phase, best))
        left = [i for i in left if i not in best]
    return groups


def _merge_variants(groups: Collection[_Group]) -> list[_Group]:
    """A warm device leaves out its first steps."""
    merged = sorted(groups, key=lambda g: len(g.shapes[0].watts), reverse=True)
    for group in merged:
        full = group.shapes[0].watts
        if len(group.items) < MIN_DAYS:
            continue
        for other in merged[merged.index(group) + 1 :]:
            warm = other.shapes[0]
            size = len(warm.watts)
            if size >= len(full) or not same_phase(group.phase, other.phase):
                continue
            lasts = median(_tail(r, size) for r, _ in group.items)
            after = [
                any(0 < r.start - full_run.start <= WARM for full_run, _ in group.items)
                for r, _ in other.items
            ]
            if (
                _off(warm.watts, full[-size:]) <= 1
                and sum(after) >= max(MIN_DAYS, WARM_SHARE * len(after))
                and 1 / WARM_LENGTH <= lasts / warm.seconds <= WARM_LENGTH
            ):
                group.shapes = (*group.shapes, warm)
                group.items += other.items
                merged.remove(other)
    return merged


def _tail(run: Run, size: int) -> float:
    return sum(s.seconds for s in run.steps[-size:])


def uses(runs: Sequence[Run], longest: float = BREAK) -> list[list[Run]]:
    """Runs with only a short break between them are one use."""
    uses = [[runs[0]]]
    for a, b in pairwise(runs):
        if b.start - a.start - a.seconds <= longest:
            uses[-1].append(b)
        else:
            uses.append([b])
    return uses


def look(pattern: Pattern, days: float) -> Look:
    """The numbers that the catalogue compares."""
    runs = pattern.runs
    each = uses(runs)
    main = [max(r.steps, key=lambda s: s.watts * s.seconds).watts for r in runs]
    first = pattern.shapes[0].watts
    return Look(
        watts=median(main),
        seconds=median(r.seconds for r in runs),
        in_a_row=median(len(u) for u in each),
        minutes=median((u[-1].start + u[-1].seconds - u[0].start) / 60 for u in each),
        per_day=len(runs) / days,
        timer=_is_timed(runs),
        heats_up=len(first) > 1 and first[0] > first[-1] * (1 + 2 * SAME_WATTS),
    )


def _is_timed(runs: Collection[Run]) -> bool:
    """Whether the runs last round times."""
    early = [
        r.seconds - round((r.seconds + 1) / TIMER) * TIMER
        for r in runs
        if TIMER / 2 < r.seconds <= TIMER_LONGEST
    ]
    round_ones = sum(-TIMER_EARLY <= s <= TIMER_LATE for s in early)
    size = len(runs)
    # Clearly more than chance: 2.5 standard deviations
    by_chance = size * TIMER_CHANCE
    clear = by_chance + 2.5 * sqrt(by_chance * (1 - TIMER_CHANCE))
    return round_ones >= max(MIN_RUNS, clear)


def hours(pattern: Pattern, zone: tzinfo) -> Mapping[int, int]:
    """How many runs started in each hour of the day."""
    found = Counter(datetime.fromtimestamp(r.start, zone).hour for r in pattern.runs)
    return dict(sorted(found.items()))
