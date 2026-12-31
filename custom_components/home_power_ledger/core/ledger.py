"""Where the electricity of a home goes: measured, tested or unmapped.

Every number comes from hourly values. A series maps the start of each hour, in
seconds since 1970, to the energy of that hour in kWh or to the mean power in W.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, tzinfo
from statistics import fmean, median

type Series = Mapping[int, float]

# With fewer days, one unusual day decides the result.
MIN_DAYS = 3
# A day counts if it has this many hours. The day of the change to summer time
# has 23.
MIN_HOURS = 23
# The always-on load is read in the quietest hours in a row of each day. Fewer
# hours would let the slow cycle of a fridge decide.
QUIET_HOURS = 4
# The phases count only if together they show what the house uses. They do not
# while the sun or a battery feeds the house, as they measure the grid.
PHASE_TOLERANCE_W = 25.0
PHASE_TOLERANCE = 0.1
# How much more than the always-on load the tests may add up to.
TOO_MUCH_W = 20.0


@dataclass(frozen=True)
class Circuit:
    """A circuit or a device that was switched off to measure it."""

    id: str
    name: str
    watts: float
    # The energy series of the metered devices that were switched off with it
    devices: Collection[str] = ()
    # The circuit that it belongs to, if that one was tested too
    part_of: str | None = None
    # If not, a test tells the power, but not the energy of a day.
    always_on: bool = True


@dataclass(frozen=True)
class Ledger:
    """Energy in kWh a day, and the always-on load in W."""

    days: int = 0
    first_day: str | None = None
    last_day: str | None = None
    house: float | None = None
    measured: float | None = None
    tested: float | None = None
    unmapped: float | None = None
    # The always-on load that no plug measures, and what the tests leave of it
    always_on: float | None = None
    always_on_measured: float | None = None
    always_on_tested: float | None = None
    always_on_unexplained: float | None = None
    # With what the plugs measure
    phases: dict[str, float] = field(default_factory=dict)
    phase_days: int = 0
    # kWh a day, and W in the quietest hours
    devices: dict[str, float] = field(default_factory=dict)
    devices_always_on: dict[str, float] = field(default_factory=dict)
    # What each circuit draws all the time, without its metered devices
    circuits: dict[str, float] = field(default_factory=dict)
    # What the tested devices on a circuit leave of that
    circuits_left: dict[str, float] = field(default_factory=dict)

    @property
    def ready(self) -> bool:
        return self.house is not None

    @property
    def too_much_tested(self) -> bool:
        """Something was on in the tests that is not always on."""
        left = self.always_on_unexplained
        return left is not None and left < -TOO_MUCH_W

    @property
    def unmapped_share(self) -> float | None:
        if not self.house or self.unmapped is None:
            return None
        return self.unmapped / self.house


def full_days(house: Series, zone: tzinfo) -> dict[str, list[int]]:
    """The hours of each day that has all of them."""
    days: dict[str, list[int]] = defaultdict(list)
    for hour in sorted(house):
        days[datetime.fromtimestamp(hour, zone).date().isoformat()].append(hour)
    return {day: hours for day, hours in days.items() if len(hours) >= MIN_HOURS}


def _power(house: Series, power: Series, hours: Sequence[int]) -> Series:
    """The W of each hour of a day.

    The power sensor is the better source: an energy counter can report the
    energy of one hour in the next. Without it for the whole day, the counter
    has to do."""
    if all(h in power for h in hours):
        return power
    return {h: house[h] * 1000 for h in hours}


def quietest(house: Series, hours: Sequence[int]) -> Sequence[int]:
    """The hours in a row in which the house uses the least.

    The house decides, not the unmapped rest: a plug that reports late makes the
    rest of one hour too small and that of the next too large."""
    return min(
        (hours[i : i + QUIET_HOURS] for i in range(len(hours) - QUIET_HOURS + 1)),
        key=lambda window: sum(house[h] for h in window),
    )


def _device_nights(energy: Series, nights: Sequence[Sequence[int]]) -> list[float]:
    """The W of a device in each night. In a night before it had a plug, it drew as
    much as in the others."""
    known = [
        fmean(max(0.0, energy[h]) for h in night) * 1000
        if all(h in energy for h in night)
        else None
        for night in nights
    ]
    usual = median([w for w in known if w is not None] or [0.0])
    return [usual if w is None else w for w in known]


def _phase_night(
    phases: Mapping[str, Series], hours: Sequence[int], house_watts: float
) -> dict[str, float] | None:
    """The mean power of each phase, or nothing if they do not show the house."""
    if any(h not in series for series in phases.values() for h in hours):
        return None
    night = {name: fmean(series[h] for h in hours) for name, series in phases.items()}
    allowed = max(PHASE_TOLERANCE_W, PHASE_TOLERANCE * house_watts)
    return night if abs(sum(night.values()) - house_watts) <= allowed else None


def make_ledger(
    house: Series,
    devices: Mapping[str, Series],
    zone: tzinfo,
    power: Series | None = None,
    phases: Mapping[str, Series] | None = None,
    circuits: Sequence[Circuit] = (),
) -> Ledger:
    """house, devices: kWh in each hour. power, phases: mean W in each hour, of
    the house and of each phase."""
    # A counter that starts again gives a large negative hour.
    house = {h: max(0.0, kwh) for h, kwh in house.items()}
    days = full_days(house, zone)
    span = Ledger(
        days=len(days),
        first_day=min(days, default=None),
        last_day=max(days, default=None),
    )
    if len(days) < MIN_DAYS:
        return span

    hours = [h for day in days.values() for h in day]
    house_day = sum(house[h] for h in hours) / len(days)
    device_day = {
        name: sum(max(0.0, series.get(h, 0.0)) for h in hours) / len(days)
        for name, series in devices.items()
    }

    watts = [_power(house, power or {}, day) for day in days.values()]
    nights = [quietest(w, day) for w, day in zip(watts, days.values(), strict=True)]
    house_nights = [
        fmean(w[h] for h in night) for w, night in zip(watts, nights, strict=True)
    ]
    device_nights = {
        name: _device_nights(series, nights) for name, series in devices.items()
    }
    measured_nights = [sum(n) for n in zip(*device_nights.values(), strict=True)] or [
        0.0
    ] * len(nights)
    always_on = median(
        h - m for h, m in zip(house_nights, measured_nights, strict=True)
    )
    device_always_on = {name: median(w) for name, w in device_nights.items()}

    phase_nights = [
        found
        for night, total in zip(nights, house_nights, strict=True)
        if phases and (found := _phase_night(phases, night, total))
    ]

    parts: dict[str | None, list[Circuit]] = defaultdict(list)
    known = {c.id for c in circuits}
    for c in circuits:
        parts[c.part_of if c.part_of in known else None].append(c)
    own = {}
    for c in circuits:
        # A plug of a device on the circuit is on the circuit too.
        plugs = {d for part in (c, *parts[c.id]) for d in part.devices}
        measured_w = sum(device_always_on.get(d, 0.0) for d in plugs)
        own[c.id] = max(0.0, c.watts - measured_w) if c.always_on else 0.0
    # A device on a tested circuit is in the number of the circuit already.
    tested = sum(
        own[c.id] if c.always_on else sum(own[part.id] for part in parts[c.id])
        for c in parts[None]
    )
    measured = sum(device_day.values())
    return Ledger(
        days=span.days,
        first_day=span.first_day,
        last_day=span.last_day,
        house=house_day,
        measured=measured,
        tested=tested * 24 / 1000,
        unmapped=house_day - measured - tested * 24 / 1000,
        always_on=always_on,
        always_on_measured=median(measured_nights),
        always_on_tested=tested,
        always_on_unexplained=always_on - tested,
        phases={name: median(n[name] for n in phase_nights) for name in phase_nights[0]}
        if phase_nights
        else {},
        phase_days=len(phase_nights),
        devices=device_day,
        devices_always_on=device_always_on,
        circuits=own,
        circuits_left={
            c.id: own[c.id] - sum(own[part.id] for part in parts[c.id])
            for c in circuits
            if c.always_on and parts[c.id]
        },
    )
