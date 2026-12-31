"""A made-up home with a known answer."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

ZONE = ZoneInfo("Europe/Berlin")
# The freezer has a plug, the network has none.
FREEZER_W = 50.0
NETWORK_W = 200.0
COOKING_KWH = 2.0


def hours(first: date, days: int) -> list[int]:
    """The start of each hour, also over a change of the clock."""
    start = datetime.combine(first, time(), ZONE)
    end = (start + timedelta(days=days)).timestamp()
    return list(range(int(start.timestamp()), int(end), 3600))


def is_cooking(hour: int) -> bool:
    return datetime.fromtimestamp(hour, ZONE).hour == 18


def house(times: list[int]) -> dict[int, float]:
    """kWh in each hour."""
    return {
        h: (FREEZER_W + NETWORK_W) / 1000 + (COOKING_KWH if is_cooking(h) else 0.0)
        for h in times
    }


def freezer(times: list[int]) -> dict[int, float]:
    return dict.fromkeys(times, FREEZER_W / 1000)


def phases(times: list[int]) -> dict[str, dict[int, float]]:
    """Mean W in each hour. The freezer is on L1, the network on L2."""
    return {
        "L1": dict.fromkeys(times, FREEZER_W),
        "L2": dict.fromkeys(times, NETWORK_W),
        "L3": {h: COOKING_KWH * 1000 if is_cooking(h) else 0.0 for h in times},
    }
