"""How much energy runs used in each hour."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable

from .runs import Run

HOUR = 3600


def by_hour(runs: Iterable[Run]) -> dict[int, float]:
    """kWh, by the start of the hour. A run over a full hour is divided."""
    found: dict[int, float] = defaultdict(float)
    for run in runs:
        at = run.start
        for step in run.steps:
            end = at + step.seconds
            while at < end:
                hour = int(at // HOUR) * HOUR
                until = min(end, hour + HOUR)
                found[hour] += step.watts * (until - at) / 3.6e6
                at = until
            at = end
    return dict(found)
