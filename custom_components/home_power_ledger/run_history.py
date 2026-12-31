"""Keeps the runs of large devices, because the recorder deletes the readings."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Collection, Mapping, Sequence
from dataclasses import replace
from datetime import datetime, timedelta
from math import ceil, isnan, nan
from statistics import fmean
from typing import Any

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.history import state_changes_during_period
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfPower
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import PowerConverter

from .const import (
    CONF_HOUSE_POWER,
    CONF_PHASE_CURRENT,
    DOMAIN,
)
from .coordinator import LedgerConfigEntry, LedgerCoordinator, by_phase
from .core.catalogue import Suggestion, suggest
from .core.devices import Device, Refused, each_use, questions
from .core.patterns import Pattern, Shape, find_patterns, hours, look, watts_of
from .core.runs import GRID, LONGEST, Run, Step, find_runs, without_plugs
from .core.switching import Samples
from .device_energy import DeviceEnergy, statistic_id
from .discovery import power_sensors

_LOGGER = logging.getLogger(__name__)

# Of the recorder, the first time
LOOK_BACK = timedelta(days=14)
KEEP = timedelta(days=60)
# The last readings can still be on their way, and an end needs some time after it.
SETTLED = timedelta(minutes=2)
PART = timedelta(days=1)
# A higher number finds all runs again, for a better method.
METHOD = 3
# How long "not sure" lasts
LATER = timedelta(days=3)
# Curves that are kept of each device, because the recorder deletes the readings
CURVES = 3
CURVE_POINTS = 200
LAST_RUNS = 5


def run_store(hass: HomeAssistant, entry: ConfigEntry) -> Store[dict[str, Any]]:
    return Store(hass, 1, f"{DOMAIN}.{entry.entry_id}")


def device_store(hass: HomeAssistant, entry: ConfigEntry) -> Store[dict[str, Any]]:
    return Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.devices")


def shapes_as_dicts(shapes: Collection[Shape]) -> list[dict[str, Any]]:
    return [
        {
            "watts": [round(w) for w in s.watts],
            "seconds": round(s.seconds),
            "cycles": s.cycles,
        }
        for s in shapes
    ]


class RunHistory(DataUpdateCoordinator[list[Pattern] | None]):
    """All runs, and the patterns in them, or None until the history was read.
    Named patterns come first."""

    config_entry: LedgerConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: LedgerConfigEntry,
        ledger: LedgerCoordinator,
    ) -> None:
        super().__init__(hass, _LOGGER, config_entry=entry, name=f"{DOMAIN} runs")
        self._ledger = ledger
        self._store = run_store(hass, entry)
        self._device_store = device_store(hass, entry)
        self.devices: dict[str, Device] = {}
        # Of each device: the start of a run, and its curve
        self._curves: dict[str, dict[str, dict[str, Any]]] = {}
        self._live: list[Run] = []
        self._energy = DeviceEnergy(hass)
        self._busy = asyncio.Lock()
        self.runs: list[Run] = []
        # The time that was looked at
        self.since: datetime | None = None
        self.until: datetime | None = None
        # Metered devices whose runs cannot be taken off
        self.without_power: list[str] = []

    @property
    def metered_names(self) -> tuple[str, ...]:
        return tuple(self._ledger.devices.values())

    @property
    def days(self) -> float:
        if not self.since or not self.until:
            return 0.0
        return (self.until - self.since) / timedelta(days=1)

    async def _async_update_data(self) -> list[Pattern]:
        # A screen and the clock can both ask for it.
        async with self._busy:
            return await self._update()

    async def _update(self) -> list[Pattern]:
        house, measured, currents = await self._sensors()
        # With other sensors, there are other runs.
        sources = [METHOD, house, *measured, *currents.values()]
        if self.until is None:
            self._restore(await self._store.async_load(), sources)

        now = dt_util.utcnow()
        start = max(self.until or now - LOOK_BACK, now - KEEP)
        while start < now - SETTLED:
            end = min(start + PART, now)
            await self._add(house, measured, currents, start, end)
            start = end - SETTLED if end < now else end
        oldest = now - KEEP
        self.since = max(self.since, oldest) if self.since else None
        self.runs = [r for r in self.runs if r.start >= oldest.timestamp()]
        await self._store.async_save(self._stored(sources))
        return await self._patterns()

    async def async_load_devices(self) -> None:
        self._restore_devices(await self._device_store.async_load())

    async def _sensors(self) -> tuple[str, list[str], dict[str, str]]:
        """The house, the plugs and the currents."""
        plugs = await power_sensors(self.hass, tuple(self._ledger.devices))
        self.without_power = [energy for energy, power in plugs.items() if not power]
        house = self.config_entry.options[CONF_HOUSE_POWER]
        measured = sorted({p for p in plugs.values() if p and p != house})
        return house, measured, by_phase(self.config_entry, CONF_PHASE_CURRENT)

    async def _patterns(self) -> list[Pattern]:
        found = await self.hass.async_add_executor_job(
            find_patterns,
            tuple(self.runs),
            [known for d in self.devices.values() if (known := d.known)],
            dt_util.get_default_time_zone(),
        )
        if self.since and self.until:
            for pattern in found:
                if pattern.known:
                    await self._energy.async_write(
                        pattern.known, pattern.runs, self.since, self.until
                    )
        return found

    async def _add(
        self,
        house: str,
        plugs: Collection[str],
        currents: Mapping[str, str],
        start: datetime,
        end: datetime,
    ) -> None:
        """The runs that ended in this time. They can have started before."""
        first = start - timedelta(seconds=LONGEST)
        power, metered, amps = await self._read(house, plugs, currents, first, end)
        self.until = end - SETTLED
        if not power:
            return
        if self.since is None:
            begin = max(start.timestamp(), power[0][0])
            self.since = dt_util.utc_from_timestamp(begin)
        found = await self.hass.async_add_executor_job(
            find_runs, power, metered, amps, first.timestamp(), end.timestamp()
        )
        # As it is stored, so that a run is still the same one after a restart.
        self.runs += [
            replace(r, start=round(r.start, 1))
            for r in found
            if start.timestamp() < r.start + r.seconds <= self.until.timestamp()
        ]

    async def _read(
        self,
        house: str,
        plugs: Collection[str],
        currents: Mapping[str, str],
        start: datetime,
        end: datetime,
    ) -> tuple[Samples, list[Samples], dict[str, Samples]]:
        def read(entity_id: str) -> Samples:
            return self._samples(entity_id, start, end)

        def read_all() -> tuple[Samples, list[Samples], dict[str, Samples]]:
            return (
                read(house),
                [read(p) for p in plugs],
                {name: read(e) for name, e in currents.items()},
            )

        return await get_instance(self.hass).async_add_executor_job(read_all)

    def _samples(self, entity_id: str, start: datetime, end: datetime) -> Samples:
        """A gap is NaN, as other devices can have runs on both sides of it."""
        states = state_changes_during_period(
            self.hass, start, end, entity_id, no_attributes=True
        ).get(entity_id, [])
        now = self.hass.states.get(entity_id)
        unit = now.attributes.get("unit_of_measurement") if now else None
        factor = (
            PowerConverter.convert(1, unit, UnitOfPower.WATT)
            if unit in PowerConverter.VALID_UNITS
            else 1.0
        )
        samples = []
        for state in states:
            try:
                value = float(state.state) * factor
            except ValueError:
                value = nan
            samples.append((state.last_updated.timestamp(), value))
        return samples

    def _restore(self, stored: dict[str, Any] | None, sources: list[Any]) -> None:
        if not stored or stored["sources"] != sources:
            return
        self.since = dt_util.parse_datetime(stored["since"] or "")
        self.until = dt_util.parse_datetime(stored["until"] or "")
        self.runs = [
            Run(start, tuple(Step(w, s) for w, s in steps), phase)
            for start, phase, steps in stored["runs"]
        ]

    def _stored(self, sources: list[Any]) -> dict[str, Any]:
        return {
            "sources": sources,
            "since": self.since and self.since.isoformat(),
            "until": self.until and self.until.isoformat(),
            "runs": [
                [
                    round(r.start, 1),
                    r.phase,
                    [[round(s.watts, 1), round(s.seconds, 1)] for s in r.steps],
                ]
                for r in self.runs
            ],
        }

    def per_day(self, runs: Collection[Run]) -> float:
        """kWh"""
        return sum(r.kwh for r in runs) / max(self.days, 1.0)

    def pattern_of(self, name: str) -> Pattern | None:
        return next((p for p in self.data or [] if p.known == name), None)

    def questions(self) -> dict[str, Pattern]:
        """What to ask, by the name of the device."""
        return questions(
            self.devices.values(),
            self.data or [],
            max(self.days, 1.0),
            dt_util.utcnow().timestamp(),
        )

    async def async_own(self, names: Collection[str]) -> None:
        """All devices that somebody has. The others are forgotten."""
        before = self.devices
        # Two names that only differ in signs would share their statistics.
        by_id = {statistic_id(n): n for n in reversed(tuple(names))}
        self.devices = {
            n: before.get(n) or Device(n) for n in names if n in by_id.values()
        }
        self._energy.forget(
            [n for n, d in before.items() if d.shapes and n not in self.devices]
        )
        self._curves = {n: c for n, c in self._curves.items() if n in self.devices}
        await self._changed()

    async def async_answer(self, name: str, start: float, answer: str) -> bool:
        """start: of any run of the pattern, to be sure that it is still the same."""
        device, pattern = self.devices.get(name), self.questions().get(name)
        if not device or not pattern or start not in {r.start for r in pattern.runs}:
            return False
        if answer == "yes":
            phases = {*device.phases, *([pattern.phase] if pattern.phase else [])}
            device = replace(
                device,
                shapes=(*device.shapes, *pattern.shapes),
                phases=tuple(sorted(phases)),
            )
            for begin, seconds in each_use(pattern)[-CURVES:]:
                await self._keep_curve(name, begin, seconds)
        elif answer == "no":
            refused = Refused(pattern.shapes[0], pattern.phase)
            device = replace(device, refused=(*device.refused, refused))
        else:
            later = dt_util.utcnow() + LATER
            device = replace(device, later=later.timestamp())
        self.devices[name] = device
        await self._changed()
        return True

    async def async_learn(self, name: str, start: float) -> bool:
        """Somebody has just used it."""
        run = next((r for r in self._live if abs(r.start - start) < GRID), None)
        if not run or not (device := self.devices.get(name)):
            return False
        phases = {*device.phases, *([run.phase] if run.phase else [])}
        shape = Shape(watts_of(run), run.seconds, None)
        self.devices[name] = replace(
            device, shapes=(*device.shapes, shape), phases=tuple(sorted(phases))
        )
        await self._keep_curve(name, run.start, run.seconds)
        await self._changed()
        return True

    async def async_move(
        self, start: float, seconds: float, source: str | None, target: str | None
    ) -> bool:
        """A use was another device. None is something that is not in the list."""
        named = [self.devices.get(n) for n in (source, target) if n]
        if source == target or not all(d and d.shapes for d in named):
            return False
        # The stored times are rounded.
        starts = frozenset(
            r.start for r in self.runs if start - 1 <= r.start <= start + seconds
        )
        if source:
            pattern = self.pattern_of(source)
            starts &= {r.start for r in pattern.runs} if pattern else set()
        elif target:
            starts &= self.devices[target].removed
        if not starts:
            return False
        for name, device in self.devices.items():
            self.devices[name] = replace(
                device,
                added=device.added | starts
                if name == target
                else device.added - starts,
                removed=(
                    device.removed | starts
                    if name == source
                    else device.removed - starts
                    if name == target
                    else device.removed
                ),
            )
        await self._changed()
        return True

    async def async_reset(self, name: str) -> bool:
        """Forgets all answers about a device, so that it is asked about again."""
        if name not in self.devices:
            return False
        if self.devices[name].shapes:
            self._energy.forget([name])
        self.devices[name] = Device(name)
        self._curves.pop(name, None)
        await self._changed()
        return True

    async def _changed(self) -> None:
        await self._device_store.async_save(self._stored_devices())
        if self.data is not None:
            self.async_set_updated_data(await self._patterns())

    async def async_live(self, since: datetime) -> tuple[dict[str, Any], list[Run]]:
        """The power until now, and the runs that started after this time."""
        end = dt_util.utcnow()
        house, plugs, currents = await self._sensors()
        first = since - timedelta(minutes=20)
        power, metered, amps = await self._read(house, plugs, currents, first, end)
        begin, stop = first.timestamp(), end.timestamp()

        def find() -> tuple[list[float], list[Run]]:
            rest, _ = without_plugs(power, metered, begin, stop)
            return rest, find_runs(power, metered, amps, begin, stop)

        rest, found = await self.hass.async_add_executor_job(find)
        self._live = [r for r in found if r.start >= since.timestamp()]
        shown = max(0, len(rest) - 10 * 60 // GRID)
        return _curve(begin + shown * GRID, rest[shown:]), self._live

    async def async_curve(self, start: float, seconds: float) -> dict[str, Any] | None:
        """The power around a use, from the recorder or from what was kept."""
        around = max(60.0, seconds / 4)
        begin, stop = start - around, start + seconds + around
        house, plugs, _ = await self._sensors()
        power, metered, _ = await self._read(
            house,
            plugs,
            {},
            dt_util.utc_from_timestamp(begin),
            dt_util.utc_from_timestamp(stop),
        )
        # The recorder gives the state at the start too, so one is not a history.
        if len(power) > 1:
            rest, _ = await self.hass.async_add_executor_job(
                without_plugs, power, metered, begin, stop
            )
            return _curve(begin, rest)
        return next(
            (c[key] for c in self._curves.values() if (key := f"{start:.0f}") in c),
            None,
        )

    async def _keep_curve(self, name: str, start: float, seconds: float) -> None:
        if curve := await self.async_curve(start, seconds):
            kept = {**self._curves.get(name, {}), f"{start:.0f}": curve}
            self._curves[name] = dict(sorted(kept.items())[-CURVES:])

    def _restore_devices(self, stored: dict[str, Any] | None) -> None:
        for found in (stored or {}).get("devices", []):
            self.devices[found["name"]] = Device(
                found["name"],
                tuple(_shape(s) for s in found["shapes"]),
                tuple(found["phases"]),
                tuple(Refused(_shape(r), r["phase"]) for r in found["refused"]),
                found["later"],
                frozenset(found.get("added", ())),
                frozenset(found.get("removed", ())),
            )
            self._curves[found["name"]] = found["curves"]

    def _stored_devices(self) -> dict[str, Any]:
        return {
            "devices": [
                {
                    "name": d.name,
                    "shapes": shapes_as_dicts(d.shapes),
                    "phases": list(d.phases),
                    "refused": [
                        {**shapes_as_dicts([r.shape])[0], "phase": r.phase}
                        for r in d.refused
                    ],
                    "later": d.later,
                    "added": sorted(d.added),
                    "removed": sorted(d.removed),
                    "curves": self._curves.get(d.name, {}),
                }
                for d in self.devices.values()
            ]
        }

    def suggestions(self, pattern: Pattern) -> list[Suggestion]:
        return suggest(look(pattern, max(self.days, 1.0)), self.metered_names)


def _shape(stored: Mapping[str, Any]) -> Shape:
    return Shape(tuple(stored["watts"]), stored["seconds"], stored["cycles"])


def _curve(start: float, values: Sequence[float]) -> dict[str, Any]:
    """Few enough points for a small graph. A gap is None."""
    size = max(1, ceil(len(values) / CURVE_POINTS))
    points = []
    for i in range(0, len(values), size):
        known = [v for v in values[i : i + size] if not isnan(v)]
        points.append(round(fmean(known)) if known else None)
    return {"start": round(start, 1), "step": GRID * size, "watts": points}


def _length(seconds: float) -> str:
    return f"{seconds:.0f} s" if seconds < 100 else f"{seconds / 60:.0f} min"


def summary(pattern: Pattern) -> str:
    """One line for a person, for example "1.6 kW, then 1.0 kW, on L3 for 4 min"."""
    shape = pattern.shapes[0]
    watts = ", then ".join(
        f"{w / 1000:.1f} kW" if w >= 1000 else f"{w:.0f} W" for w in shape.watts
    )
    phase = f" on {pattern.phase}" if pattern.phase else ""
    again = ", on and off in turns" if shape.cycles else ""
    return f"{watts}{phase} for {_length(shape.seconds)}{again}"


def _local(timestamp: float) -> str:
    time = datetime.fromtimestamp(timestamp, dt_util.get_default_time_zone())
    return time.isoformat(timespec="seconds")


def run_as_text(run: Run) -> str:
    steps = " ".join(f"{s.watts:.0f}W/{s.seconds:.0f}s" for s in run.steps)
    return f"{_local(run.start)} {run.phase or '?'} {steps}"


HOW_TO_READ = (
    "Runs of large loads that no plug measures. A pattern is a group of runs that "
    "look alike, probably of one device. 'shapes' are the ways in which it runs: the "
    "watts of each step, the typical length, and if it switches on and off in turns. "
    "A second shape can be the same device while it is still warm. 'suggestions' come "
    "from a catalogue of common devices and are guesses, the best first. Phases can "
    "be missing. Overlapping devices can give wrong runs. The energy is an estimate "
    "and is still part of 'unmapped'. 'device' is what the user confirmed, and "
    "'asked_about' the device that the page asks about. 'devices' is all that the "
    "user owns, without those that have a plug. Each exists once. Ask about habits, "
    "not about single times. A run "
    "is written as: start, phase, watts/seconds of each step."
)


def patterns_report(history: RunHistory, with_runs: bool = False) -> dict[str, Any]:
    """The patterns for a language model, or anybody who wants to know more."""
    patterns = history.data or []
    zone = dt_util.get_default_time_zone()
    asked = {id(p): name for name, p in history.questions().items()}
    grouped = [r for p in patterns for r in p.runs]
    found = []
    for pattern in patterns:
        runs = pattern.runs
        details: dict[str, Any] = {
            "device": pattern.known,
            "asked_about": asked.get(id(pattern)),
            "summary": summary(pattern),
            "phase": pattern.phase,
            "shapes": shapes_as_dicts(pattern.shapes),
            "runs": len(runs),
            "kwh_per_day": round(history.per_day(runs), 3),
        }
        if runs:
            seen = look(pattern, max(history.days, 1.0))
            lengths = sorted(r.seconds for r in runs)
            tenth = len(lengths) // 10
            details |= {
                "days_seen": len(
                    {datetime.fromtimestamp(r.start, zone).date() for r in runs}
                ),
                "seconds_range": [round(lengths[tenth]), round(lengths[-1 - tenth])],
                "runs_in_a_row": seen.in_a_row,
                "minutes_of_a_use": round(seen.minutes, 1),
                "lasts_round_times": seen.timer,
                "heats_up_first": seen.heats_up,
                "starts_by_hour": {str(h): n for h, n in hours(pattern, zone).items()},
                "last_runs": [run_as_text(r) for r in runs[-LAST_RUNS:]],
            }
            if not pattern.known:
                details["suggestions"] = [
                    {"kind": s.kind, "fits": s.reasons, "does_not_fit": s.doubts}
                    for s in history.suggestions(pattern)
                ]
        found.append(details)
    report: dict[str, Any] = {
        "how_to_read": HOW_TO_READ,
        "ready": history.data is not None,
        "from": history.since and _local(history.since.timestamp()),
        "to": history.until and _local(history.until.timestamp()),
        "kwh_per_day": {
            "all_runs": round(history.per_day(history.runs), 2),
            "in_patterns": round(history.per_day(grouped), 2),
        },
        "devices_without_a_power_sensor": history.without_power,
        "devices": [
            {
                "name": d.name,
                "known": bool(d.shapes),
                "phases": list(d.phases),
                "energy_statistic": statistic_id(d.name) if d.shapes else None,
            }
            for d in history.devices.values()
        ],
        "patterns": found,
    }
    if with_runs:
        report["all_runs"] = [
            run_as_text(r) for r in sorted(history.runs, key=lambda r: r.start)
        ]
    return report
