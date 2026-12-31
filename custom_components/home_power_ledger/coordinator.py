"""Reads the statistics and turns them into one ledger."""

from __future__ import annotations

import logging
from collections.abc import Collection
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.history import state_changes_during_period
from homeassistant.components.recorder.statistics import statistics_during_period
from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.const import UnitOfEnergy, UnitOfPower
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import PowerConverter

from .const import (
    CONF_ADVANCED,
    CONF_ALWAYS_ON,
    CONF_CIRCUIT_DEVICES,
    CONF_DAYS,
    CONF_DEVICES,
    CONF_HOLD,
    CONF_HOUSE_ENERGY,
    CONF_HOUSE_POWER,
    CONF_PART_OF,
    CONF_PHASE_CURRENT,
    CONF_PHASE_POWER,
    CONF_PHASES,
    CONF_WATTS,
    DEFAULT_DAYS,
    DEFAULT_HOLD,
    DOMAIN,
    PHASES,
    SUBENTRY_CIRCUIT,
)
from .core.ledger import Circuit, Ledger, Series, make_ledger
from .core.switching import Problem, Result, Samples, measure, shortest_wait
from .discovery import device_name, metered_devices

if TYPE_CHECKING:
    from .run_history import RunHistory

_LOGGER = logging.getLogger(__name__)

type LedgerConfigEntry = ConfigEntry[LedgerCoordinator]


def circuits(entry: ConfigEntry) -> list[ConfigSubentry]:
    return [s for s in entry.subentries.values() if s.subentry_type == SUBENTRY_CIRCUIT]


def hold_seconds(entry: ConfigEntry) -> int:
    """How long each state of a test lasts."""
    chosen = entry.options.get(CONF_ADVANCED, {}).get(CONF_HOLD, DEFAULT_HOLD)
    return max(int(chosen), shortest_wait())


def by_phase(entry: ConfigEntry, key: str) -> dict[str, str]:
    sensors = entry.options.get(CONF_PHASES, {}).get(key, [])
    return dict(zip(PHASES, sensors, strict=False))


class LedgerCoordinator(DataUpdateCoordinator[Ledger]):
    config_entry: LedgerConfigEntry

    def __init__(self, hass: HomeAssistant, entry: LedgerConfigEntry) -> None:
        super().__init__(hass, _LOGGER, config_entry=entry, name=DOMAIN)
        # The energy series of each metered device, with the name from the settings
        self._devices: dict[str, str] = {}
        # Without the power of the house, there is nothing to look for.
        self.runs: RunHistory | None = None

    @property
    def devices(self) -> dict[str, str]:
        """The name of each metered device, by its energy series. Not stored, as a
        device can start later than this integration."""
        return {
            s: name or device_name(self.hass, s) for s, name in self._devices.items()
        }

    async def async_scheduled_refresh(self, _now: datetime) -> None:
        await self.async_refresh()
        if self.runs:
            await self.runs.async_refresh()

    async def _async_update_data(self) -> Ledger:
        options = self.config_entry.options
        self._devices = await metered_devices(
            self.hass, options.get(CONF_DEVICES, {}), options[CONF_HOUSE_ENERGY]
        )
        return await get_instance(self.hass).async_add_executor_job(
            self._ledger, tuple(self._devices)
        )

    def _ledger(self, devices: Collection[str]) -> Ledger:
        options = self.config_entry.options
        days = int(options.get(CONF_ADVANCED, {}).get(CONF_DAYS, DEFAULT_DAYS))
        today = dt_util.start_of_local_day()
        start = dt_util.start_of_local_day(today.date() - timedelta(days=days))
        house = options[CONF_HOUSE_ENERGY]
        energy = self._hourly({house, *devices}, start, today, "change")
        phases = by_phase(self.config_entry, CONF_PHASE_POWER)
        house_power = options.get(CONF_HOUSE_POWER, "")
        power = self._hourly(
            {*phases.values(), house_power} - {""}, start, today, "mean"
        )
        return make_ledger(
            energy.get(house, {}),
            {name: energy.get(name, {}) for name in devices},
            dt_util.get_default_time_zone(),
            power.get(house_power),
            {name: power.get(entity_id, {}) for name, entity_id in phases.items()},
            [
                Circuit(
                    s.subentry_id,
                    s.title,
                    s.data[CONF_WATTS],
                    s.data.get(CONF_CIRCUIT_DEVICES, ()),
                    s.data.get(CONF_PART_OF),
                    s.data.get(CONF_ALWAYS_ON, True),
                )
                for s in circuits(self.config_entry)
            ],
        )

    def _hourly(
        self,
        statistics: Collection[str],
        start: datetime,
        end: datetime,
        kind: Literal["change", "mean"],
    ) -> dict[str, Series]:
        if not statistics:
            return {}
        rows = statistics_during_period(
            self.hass,
            start,
            end,
            set(statistics),
            "hour",
            {"energy": UnitOfEnergy.KILO_WATT_HOUR, "power": UnitOfPower.WATT},
            {kind},
        )
        return {
            statistic: {
                int(row["start"]): value
                for row in found
                if (value := row.get(kind)) is not None
            }
            for statistic, found in rows.items()
        }

    async def async_measure(
        self, off: datetime, on: datetime | None
    ) -> Result | Problem:
        """What was switched off at one time and on at the other, or not yet."""
        end = dt_util.utcnow()
        recorder = get_instance(self.hass)
        # The last readings can still be on their way to the database.
        await recorder.async_block_till_done()
        return await recorder.async_add_executor_job(self._measure, off, on, end)

    def _measure(
        self, off: datetime, on: datetime | None, end: datetime
    ) -> Result | Problem:
        hold = hold_seconds(self.config_entry)
        start = off - timedelta(seconds=hold)
        end = min(end, (on or off) + timedelta(seconds=hold))
        currents = by_phase(self.config_entry, CONF_PHASE_CURRENT)
        return measure(
            self._samples(self.config_entry.options[CONF_HOUSE_POWER], start, end),
            off.timestamp(),
            on.timestamp() if on else None,
            end.timestamp(),
            {
                name: self._samples(entity_id, start, end)
                for name, entity_id in currents.items()
            },
            hold,
        )

    def _samples(self, entity_id: str, start: datetime, end: datetime) -> Samples:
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
            value = _value(state)
            if value is None:
                # A gap: the levels on both sides cannot be compared.
                return []
            samples.append((state.last_updated.timestamp(), value * factor))
        return samples


def _value(state: State) -> float | None:
    try:
        return float(state.state)
    except ValueError:
        return None


def report(coordinator: LedgerCoordinator) -> dict[str, Any]:
    """Everything in one answer, for an agent or a diagnostics download."""
    ledger = coordinator.data
    names = coordinator.devices
    return {
        "days": ledger.days,
        "first_day": ledger.first_day,
        "last_day": ledger.last_day,
        "kwh_per_day": {
            "house": _round(ledger.house),
            "measured": _round(ledger.measured),
            "tested": _round(ledger.tested),
            "unmapped": _round(ledger.unmapped),
        },
        "unmapped_share": _round(ledger.unmapped_share),
        "always_on_watts": {
            "without_plug": _round(ledger.always_on, 0),
            "measured": _round(ledger.always_on_measured, 0),
            "tested": _round(ledger.always_on_tested, 0),
            "unexplained": _round(ledger.always_on_unexplained, 0),
        },
        "phases_always_on_watts": {k: round(v) for k, v in ledger.phases.items()},
        "phase_days": ledger.phase_days,
        "devices": [
            {
                "name": names.get(statistic, statistic),
                "statistic": statistic,
                "kwh_per_day": round(energy, 2),
                "always_on_watts": round(ledger.devices_always_on[statistic], 1),
            }
            for statistic, energy in sorted(
                ledger.devices.items(), key=lambda x: x[1], reverse=True
            )
        ],
        "circuits": [
            {
                "id": s.subentry_id,
                "name": s.title,
                **s.data,
                "always_on_without_plugs_watts": _round(
                    ledger.circuits.get(s.subentry_id), 0
                ),
                "not_found_yet_watts": _round(
                    ledger.circuits_left.get(s.subentry_id), 0
                ),
            }
            for s in sorted(
                circuits(coordinator.config_entry),
                key=lambda s: s.data[CONF_WATTS],
                reverse=True,
            )
        ],
    }


def _round(value: float | None, digits: int = 2) -> float | None:
    return None if value is None else round(value, digits)
