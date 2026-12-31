"""The devices that somebody owns, and which patterns could be theirs.

A device exists once, so it gets one pattern and not several. Its phase is a hint:
a kettle stays where it is, but a vacuum cleaner is plugged in anywhere.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, tzinfo
from math import inf, log
from statistics import median

from .catalogue import Kind, fit, kind_of
from .patterns import (
    BREAK,
    Known,
    Pattern,
    Shape,
    distance,
    look,
    same_phase,
    uses,
)
from .runs import Run

# Less is not worth a question.
ASK_FROM_KWH = 0.01
# Another way to run has to matter more, or there are too many questions.
ASK_AGAIN_FROM_KWH = 0.02
# How far the watts of another way to run may be from a known one
RELATED_WATTS = 0.15
# With just the same watts, less is enough: a kettle that keeps water at 40 degrees
# only runs for moments.
SAME_WATTS = 0.05
SAME_WATTS_FROM_KWH = 0.005
# A kettle heats in a few bursts until the water has the right temperature.
BURSTS = 60
# Of two patterns that fit equally well, the one that uses more is more useful.
ENERGY_WEIGHT = 0.5


@dataclass(frozen=True)
class Refused:
    """A pattern that is not this device."""

    shape: Shape
    phase: str | None


@dataclass(frozen=True)
class Device:
    name: str
    # Confirmed, or learned from a use
    shapes: tuple[Shape, ...] = ()
    phases: tuple[str, ...] = ()
    refused: tuple[Refused, ...] = ()
    # Do not ask again before this time.
    later: float = 0.0
    # The starts of runs that somebody has corrected by hand
    added: frozenset[float] = frozenset()
    removed: frozenset[float] = frozenset()

    @property
    def kind(self) -> Kind | None:
        return kind_of(self.name)

    @property
    def moves(self) -> bool:
        """Nobody knows it for a device that is not in the catalogue."""
        kind = self.kind
        return kind is None or kind.moves or len(self.phases) > 1

    @property
    def known(self) -> Known | None:
        if not self.shapes:
            return None
        phase = self.phases[0] if self.phases and not self.moves else None
        return Known(self.name, self.shapes, phase, self.added, self.removed)


def questions(
    devices: Collection[Device], patterns: Collection[Pattern], days: float, now: float
) -> dict[str, Pattern]:
    """The pattern to ask about for each device. No pattern is asked about twice."""
    free = [
        p
        for p in patterns
        if not p.known and p.runs and p.kwh / days >= SAME_WATTS_FROM_KWH
    ]
    runs = {p.known: p.runs for p in patterns if p.known}
    found = []
    for device in devices:
        if device.later > now:
            continue
        for i, pattern in enumerate(free):
            if any(
                distance(pattern.shapes[0], r.shape) < inf
                and same_phase(pattern.phase, r.phase)
                for r in device.refused
            ):
                continue
            points = _points(device, pattern, runs.get(device.name, ()), days)
            if points is not None:
                # A device without any pattern comes first.
                found.append((not device.shapes, points, device.name, i))
    asked: dict[str, Pattern] = {}
    taken: set[int] = set()
    for _, _, name, i in sorted(found, reverse=True):
        if name not in asked and i not in taken:
            asked[name] = free[i]
            taken.add(i)
    return asked


def _points(
    device: Device, pattern: Pattern, runs: Sequence[Run], days: float
) -> float | None:
    kind = device.kind
    if device.shapes and not (kind and kind.several):
        points = _related(device, pattern, runs)
        same = points is not None and points >= -SAME_WATTS
        enough = SAME_WATTS_FROM_KWH if same else ASK_AGAIN_FROM_KWH
        return points if pattern.kwh / days >= enough else None
    if not kind or pattern.kwh / days < ASK_FROM_KWH:
        return None
    if not (found := fit(look(pattern, days), kind)):
        return None
    return found[0] + ENERGY_WEIGHT * log(pattern.kwh / days / ASK_FROM_KWH)


def _related(device: Device, pattern: Pattern, runs: Sequence[Run]) -> float | None:
    """The same device can run in another way, but not twice at the same time."""
    if not device.moves and not (pattern.phase and pattern.phase in device.phases):
        return None
    if any(
        a.start < b.start + b.seconds and b.start < a.start + a.seconds
        for a in pattern.runs
        for b in runs
    ):
        return None
    shape = pattern.shapes[0]
    size = len(shape.watts)
    away = [
        # A device that is still warm leaves out its first steps.
        max(abs(a / b - 1) for a, b in zip(shape.watts, s.watts[-size:], strict=True))
        for s in device.shapes
        if len(s.watts) >= size and (s.cycles is None or s.cycles == shape.cycles)
    ]
    nearest = min(away, default=inf)
    return -nearest if nearest <= RELATED_WATTS else None


def runs_of_uses(pattern: Pattern) -> list[list[Run]]:
    """An oven that switches on and off is one use."""
    if not pattern.runs:
        return []
    return uses(pattern.runs, BREAK if pattern.shapes[0].cycles else BURSTS)


def each_use(pattern: Pattern) -> list[tuple[float, float]]:
    """When it was used, and for how many seconds."""
    return [
        (u[0].start, u[-1].start + u[-1].seconds - u[0].start)
        for u in runs_of_uses(pattern)
    ]


def _duration(seconds: float) -> str:
    if seconds < 50:
        return f"{round(seconds / 5) * 5} seconds"
    minutes = round(seconds / 60)
    if minutes < 50:
        return "a minute" if minutes <= 1 else f"{minutes} minutes"
    hours = round(minutes / 30) / 2
    return "an hour" if hours <= 1 else f"{hours:g} hours"


PARTS_OF_DAY = (
    ("at night", range(5)),
    ("in the morning", range(5, 11)),
    ("around noon", range(11, 14)),
    ("in the afternoon", range(14, 18)),
    ("in the evening", range(18, 24)),
)


def habit(pattern: Pattern, days: float, zone: tzinfo) -> str:
    """What somebody would notice, without watts and phases."""
    times = each_use(pattern)
    if not times:
        return ""
    lasts = sorted(seconds for _, seconds in times)
    typical = median(lasts)
    shape = pattern.shapes[0]
    if shape.cycles:
        does = f"Switches on and off by itself for about {_duration(typical)}"
    elif len(shape.watts) > 1 and shape.watts[0] > shape.watts[-1]:
        first = median(r.steps[0].seconds for r in pattern.runs if len(r.steps) > 1)
        does = (
            f"Starts strong for about {_duration(first)}, then goes on with less, "
            f"for {_duration(typical)} in all"
        )
    else:
        tenth = len(lasts) // 10
        short, long = _duration(lasts[tenth]), _duration(lasts[-1 - tenth])
        if short.endswith("minutes") and long.endswith("minutes") and short != long:
            length = f"{short.removesuffix(' minutes')} to {long}"
        else:
            length = f"about {_duration(typical)}"
        does = f"Runs for {length} in one go"
    often = len(times) / days
    if often >= 1.5:
        rhythm = "about twice a day" if often < 2.5 else f"{round(often)} times a day"
    elif often >= 0.7:
        rhythm = "about once a day"
    elif often >= 0.2:
        times_a_week = round(often * 7)
        rhythm = {1: "about once a week", 2: "about twice a week"}.get(
            times_a_week, f"{times_a_week} times a week"
        )
    else:
        rhythm = "now and then"
    starts = [datetime.fromtimestamp(start, zone).hour for start, _ in times]
    counts: Mapping[str, int] = {
        name: sum(h in part for h in starts) for name, part in PARTS_OF_DAY
    }
    most = max(counts, key=lambda n: counts[n])
    when = f", mostly {most}" if counts[most] >= 0.6 * len(starts) else ""
    return f"{does}, {rhythm}{when}."
