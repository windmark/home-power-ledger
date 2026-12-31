"""Keeps the runs of large devices, because the recorder deletes the readings."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Collection, Mapping
from datetime import datetime, timedelta
from math import nan
from typing import Any

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.history import state_changes_during_period
from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.const import UnitOfPower
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import PowerConverter

from .const import (
    CONF_HOUSE_POWER,
    CONF_PHASE,
    CONF_PHASE_CURRENT,
    CONF_SHAPES,
    DOMAIN,
    SUBENTRY_PATTERN,
)
from .coordinator import LedgerConfigEntry, LedgerCoordinator, by_phase
from .core.catalogue import Suggestion, suggest
from .core.patterns import Known, Pattern, Shape, find_patterns, hours, look
from .core.runs import LONGEST, Run, Step, find_runs
from .core.switching import Samples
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
# Less is not worth a question.
ASK_FROM_KWH = 0.05
LAST_RUNS = 5


def run_store(hass: HomeAssistant, entry: ConfigEntry) -> Store[dict[str, Any]]:
    return Store(hass, 1, f"{DOMAIN}.{entry.entry_id}")


def named_patterns(entry: ConfigEntry) -> list[ConfigSubentry]:
    return [s for s in entry.subentries.values() if s.subentry_type == SUBENTRY_PATTERN]


def _known(named: ConfigSubentry) -> Known:
    shapes = tuple(
        Shape(tuple(s["watts"]), s["seconds"], s["cycles"])
        for s in named.data[CONF_SHAPES]
    )
    return Known(named.subentry_id, shapes, named.data[CONF_PHASE])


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
        self._busy = asyncio.Lock()
        self.runs: list[Run] = []
        # The time that was looked at
        self.since: datetime | None = None
        self.until: datetime | None = None
        # Metered devices whose runs cannot be taken off
        self.without_power: list[str] = []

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
        entry = self.config_entry
        plugs = await power_sensors(self.hass, tuple(self._ledger.devices))
        self.without_power = [energy for energy, power in plugs.items() if not power]
        house = entry.options[CONF_HOUSE_POWER]
        currents = by_phase(entry, CONF_PHASE_CURRENT)
        measured = sorted({p for p in plugs.values() if p and p != house})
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
        return await self.hass.async_add_executor_job(
            find_patterns,
            self.runs,
            [_known(n) for n in named_patterns(entry)],
            dt_util.get_default_time_zone(),
        )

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

        def read(entity_id: str) -> Samples:
            return self._samples(entity_id, first, end)

        def read_all() -> tuple[Samples, list[Samples], dict[str, Samples]]:
            return (
                read(house),
                [read(p) for p in plugs],
                {name: read(e) for name, e in currents.items()},
            )

        recorder = get_instance(self.hass)
        power, metered, amps = await recorder.async_add_executor_job(read_all)
        self.until = end - SETTLED
        if not power:
            return
        if self.since is None:
            begin = max(start.timestamp(), power[0][0])
            self.since = dt_util.utc_from_timestamp(begin)
        found = await self.hass.async_add_executor_job(
            find_runs, power, metered, amps, first.timestamp(), end.timestamp()
        )
        self.runs += [
            r
            for r in found
            if start.timestamp() < r.start + r.seconds <= self.until.timestamp()
        ]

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

    def to_name(self) -> list[Pattern]:
        """What has no name and uses enough to ask."""
        return [
            p
            for p in self.data or []
            if not p.known and self.per_day(p.runs) >= ASK_FROM_KWH
        ]

    def suggestions(self, pattern: Pattern) -> list[Suggestion]:
        names = self._ledger.devices.values()
        return suggest(look(pattern, max(self.days, 1.0)), tuple(names))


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
    "and is still part of 'unmapped'. Ask about habits, not about single times. A run "
    "is written as: start, phase, watts/seconds of each step."
)


def patterns_report(history: RunHistory, with_runs: bool = False) -> dict[str, Any]:
    """The patterns for a language model, or anybody who wants to know more."""
    patterns = history.data or []
    zone = dt_util.get_default_time_zone()
    names = {n.subentry_id: n.title for n in named_patterns(history.config_entry)}
    grouped = [r for p in patterns for r in p.runs]
    found = []
    for pattern in patterns:
        runs = pattern.runs
        details: dict[str, Any] = {
            "name": names.get(pattern.known or ""),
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
        "patterns": found,
    }
    if with_runs:
        report["all_runs"] = [
            run_as_text(r) for r in sorted(history.runs, key=lambda r: r.start)
        ]
    return report
