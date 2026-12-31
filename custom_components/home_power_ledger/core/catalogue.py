"""What common devices look like, to suggest a name for a pattern.

Each kind has ranges, not a trained model: they were written by hand and then
corrected with recordings of 74 appliances (tracebase). A suggestion is never more
than that, because some kinds look alike.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from math import log

type Span = tuple[float, float]

# How far outside a range a value may be, as a share. Watts are exact, habits not.
TOLERANCE_W = 0.12
TOLERANCE = 0.45
# Farther than this, nothing fits.
MISFIT = 3.0
# How much a hint counts. Round times come by chance in one of four cases.
HINT = 1.3


@dataclass(frozen=True)
class Look:
    """What a pattern looks like."""

    watts: float
    seconds: float
    in_a_row: float
    minutes: float
    per_day: float
    # The runs last 30, 60, 90 ... seconds
    timer: bool = False
    # It starts with more watts and goes on with less
    heats_up: bool = False


@dataclass(frozen=True)
class Kind:
    name: str
    watts: Span
    seconds: Span
    in_a_row: Span
    # From the first run to the last one
    minutes: Span
    per_day: Span = (0.1, 6)
    # 1: in some homes, 3: in most
    common: int = 3
    timer: bool = False
    heats_up: bool = False
    # A hob has zones, and each of them looks different.
    several: bool = False
    # It is plugged in where it is needed, so its phase can change.
    moves: bool = False
    # How the plug of one is probably called, if not by the whole name
    word: str = ""

    def is_called(self, name: str) -> bool:
        name = name.casefold().replace("_", " ")
        return (self.word or self.name).casefold() in name


@dataclass(frozen=True)
class Suggestion:
    kind: str
    reasons: tuple[str, ...]
    doubts: tuple[str, ...]


KINDS = (
    Kind("Kettle", (1700, 3000), (60, 360), (1, 2), (1, 8)),
    Kind("Oven", (1800, 3600), (60, 900), (3, 40), (20, 150), (0.5, 30)),
    Kind(
        "Ceramic hob",
        (1000, 2300),
        (5, 60),
        (5, 150),
        (5, 90),
        (1, 100),
        several=True,
    ),
    Kind(
        "Induction hob",
        (300, 3700),
        (30, 1800),
        (1, 6),
        (3, 90),
        common=2,
        several=True,
    ),
    Kind("Microwave", (900, 1700), (20, 300), (1, 3), (1, 10), timer=True),
    Kind("Capsule or pad coffee machine", (1100, 1700), (15, 90), (1, 5), (1, 10)),
    Kind(
        "Fully automatic coffee machine",
        (1100, 1600),
        (8, 60),
        (2, 10),
        (2, 60),
        (1, 30),
        common=2,
    ),
    Kind(
        "Filter coffee machine",
        (700, 1600),
        (130, 900),
        (1, 3),
        (3, 60),
        common=2,
        heats_up=True,
    ),
    Kind("Toaster", (650, 1200), (80, 260), (1, 4), (2, 15), moves=True),
    Kind("Washing machine", (1700, 2300), (200, 1500), (1, 8), (5, 180)),
    Kind("Dishwasher", (1700, 2900), (60, 1500), (1, 12), (15, 200), (0.3, 15)),
    Kind(
        "Heat pump dryer",
        (350, 1000),
        (1500, 9000),
        (1, 3),
        (40, 200),
        common=2,
        word="dryer",
    ),
    Kind(
        "Condenser dryer",
        (1700, 3000),
        (300, 4000),
        (1, 15),
        (30, 150),
        common=2,
        word="dryer",
    ),
    Kind(
        "Iron", (1700, 2800), (5, 60), (5, 80), (5, 120), (1, 80), common=2, moves=True
    ),
    Kind("Hair dryer", (900, 2300), (60, 900), (1, 4), (1, 20), moves=True),
    Kind("Vacuum cleaner", (450, 2000), (90, 2400), (1, 6), (2, 60), moves=True),
    Kind(
        "Fan heater",
        (900, 2300),
        (300, 10000),
        (1, 60),
        (15, 600),
        (0.3, 100),
        2,
        moves=True,
    ),
    Kind("Small water heater", (1800, 2300), (60, 1200), (1, 3), (1, 30), common=2),
    Kind(
        "Air fryer", (1200, 2000), (20, 600), (3, 40), (8, 45), (0.5, 40), 2, moves=True
    ),
    Kind(
        "Table grill",
        (900, 1600),
        (300, 5000),
        (1, 20),
        (20, 150),
        common=1,
        moves=True,
    ),
    Kind(
        "Bread maker",
        (400, 800),
        (20, 3000),
        (5, 60),
        (60, 240),
        (1, 60),
        1,
        moves=True,
    ),
    Kind(
        "Rice cooker", (350, 900), (500, 2400), (1, 4), (10, 50), common=1, moves=True
    ),
    Kind(
        "Dehumidifier",
        (250, 600),
        (600, 20000),
        (1, 20),
        (30, 1000),
        (1, 40),
        1,
        moves=True,
    ),
    Kind("Electric car", (1300, 3700), (3000, 40000), (1, 3), (50, 900), common=1),
    Kind(
        "Pressure washer",
        (1400, 2600),
        (20, 900),
        (1, 20),
        (3, 90),
        common=1,
        moves=True,
    ),
)


def _outside(value: float, span: Span) -> float:
    low, high = span
    value = max(value, 0.001)
    return max(0.0, log(low / value), log(value / high))


def fit(look: Look, kind: Kind) -> tuple[float, Suggestion] | None:
    """How well it fits, to compare kinds, or None if it does not fit."""
    parts = (
        ("watts", look.watts, kind.watts, TOLERANCE_W),
        ("length of a run", look.seconds, kind.seconds, TOLERANCE),
        ("runs in a row", look.in_a_row, kind.in_a_row, TOLERANCE),
        ("length of a use", look.minutes, kind.minutes, TOLERANCE),
        ("runs per day", look.per_day, kind.per_day, TOLERANCE),
    )
    off = {n: _outside(v, span) / t for n, v, span, t in parts}
    misfit = sum(x * x for x in off.values()) ** 0.5
    if misfit > MISFIT:
        return None
    # A wide range fits everything, so it has to count less.
    width = sum(log(log(b / a) + 2.5 * t) for _, _, (a, b), t in parts)
    points = log(kind.common / 3) - misfit * misfit / 2 - width
    reasons = [n for n, x in off.items() if x == 0]
    doubts = [n for n, x in off.items() if x > 0]
    for has, expected, hint in (
        (look.timer, kind.timer, "round times, like a timer"),
        (look.heats_up, kind.heats_up, "heats up first, then draws less"),
    ):
        if has:
            points += HINT if expected else -HINT
            (reasons if expected else doubts).append(hint)
    return points, Suggestion(kind.name, tuple(reasons), tuple(doubts))


def kinds_without_plug(measured: Collection[str]) -> list[Kind]:
    """measured: the names of the metered devices"""
    return [k for k in KINDS if not any(k.is_called(name) for name in measured)]


def kind_of(name: str) -> Kind | None:
    """What the user calls it can have more words, for example "Kettle upstairs"."""
    return next((k for k in KINDS if k.name.casefold() in name.casefold()), None)


def suggest(
    look: Look, measured: Collection[str] = (), most: int = 3
) -> list[Suggestion]:
    """The kinds that fit best, the best first."""
    found = [f for k in kinds_without_plug(measured) if (f := fit(look, k))]
    found.sort(key=lambda x: x[0], reverse=True)
    return [s for _, s in found[:most]]
