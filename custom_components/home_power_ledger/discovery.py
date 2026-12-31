"""Finds the sensors of the house, so that nobody has to pick them from a long
list. Each suggestion becomes a setting that the user sees and can change."""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Collection, Iterator, Mapping
from typing import Any

from homeassistant.components.energy.data import async_get_manager
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import entity_registry as er

from .const import (
    CONF_FROM_ENERGY,
    CONF_HOUSE_ENERGY,
    CONF_HOUSE_POWER,
    CONF_IGNORED_DEVICES,
    CONF_MORE_DEVICES,
    CONF_PHASE_CURRENT,
    CONF_PHASE_POWER,
    DOMAIN,
    PHASES,
)

# The use of the whole house, as inverters and meters name it
HOUSE = re.compile(r"\b(house|home|haus|load)", re.IGNORECASE)
CONSUMPTION = re.compile(r"consum|load|verbrauch|energy|power|leistung", re.IGNORECASE)
# Counters of a day or a month start again, and the statistics handle that, but
# the one that never does is the better choice.
PERIOD = re.compile(r"today|daily|month|week|year|heute|tag", re.IGNORECASE)
PHASE = re.compile(
    r"(?<![a-z0-9])(?:l(?=[123])|phase[ _]?)([123abc])(?![a-z0-9])", re.IGNORECASE
)
PHASE_INDEX = {"1": 0, "2": 1, "3": 2, "a": 0, "b": 1, "c": 2}


def _number(state: State | None) -> float | None:
    try:
        return float(state.state) if state else None
    except ValueError:
        return None


def _name(entry: er.RegistryEntry | None, state: State) -> str:
    """What the integration calls it: a user can rename the rest."""
    return (entry and entry.original_name) or state.name


def _sensors(
    hass: HomeAssistant, device_class: SensorDeviceClass
) -> Iterator[tuple[State, er.RegistryEntry | None]]:
    registry = er.async_get(hass)
    for state in hass.states.async_all(Platform.SENSOR):
        entry = registry.async_get(state.entity_id)
        if (
            state.attributes.get("device_class") == device_class
            # Without it, there are no long-term statistics.
            and state.attributes.get("state_class")
            and not (entry and entry.platform == DOMAIN)
        ):
            yield state, entry


async def _energy_settings(hass: HomeAssistant) -> Mapping[str, Any]:
    return (await async_get_manager(hass)).data or {}


def _from_dashboard(settings: Mapping[str, Any]) -> dict[str, str]:
    """The meter of the house in the Energy dashboard, which newer versions of
    Home Assistant have."""
    for source in settings.get("energy_sources", []):
        if source.get("type") == "home":
            found = {
                CONF_HOUSE_ENERGY: source.get("stat_energy_to")
                or source.get("stat_energy_from"),
                CONF_HOUSE_POWER: source.get("stat_rate"),
            }
            return {k: v for k, v in found.items() if v}
    return {}


def _find_house(hass: HomeAssistant, device_class: SensorDeviceClass) -> str | None:
    found = [
        state.entity_id
        for state, entry in _sensors(hass, device_class)
        if HOUSE.search(name := _name(entry, state)) and CONSUMPTION.search(name)
    ]
    return min(found, key=lambda e: (bool(PERIOD.search(e)), len(e), e), default=None)


def _find_phases(
    hass: HomeAssistant,
    device_class: SensorDeviceClass,
    beside: str | None,
    expected: list[float],
) -> list[str]:
    """Three sensors with the same name but for the phase.

    Only the integration that has the house sensor counts. Another one can measure
    at other times, or in the cloud. Those on the device of the house sensor come
    first, then those with the sum that is nearest to what the house or the grid shows
    now."""
    registry = er.async_get(hass)
    house = registry.async_get(beside) if beside else None
    groups: dict[tuple[str | None, str], dict[int, State]] = defaultdict(dict)
    for state, entry in _sensors(hass, device_class):
        if house and (not entry or entry.platform != house.platform):
            continue
        name = _name(entry, state)
        if match := PHASE.search(name):
            key = (entry.device_id if entry else None, PHASE.sub("*", name))
            groups[key][PHASE_INDEX[match[1].lower()]] = state

    def rank(item: tuple[tuple[str | None, str], dict[int, State]]) -> tuple[Any, ...]:
        (device, name), states = item
        values = [_number(s) for s in states.values()]
        total = sum(v for v in values if v is not None)
        return (
            not (house and device and device == house.device_id),
            min((abs(total - e) for e in expected), default=0.0),
            name,
        )

    full = [g for g in groups.items() if len(g[1]) == len(PHASES)]
    if not full:
        return []
    states = min(full, key=rank)[1]
    return [states[i].entity_id for i in range(len(PHASES))]


async def suggest(hass: HomeAssistant) -> dict[str, Any]:
    """The settings that can be found."""
    settings = await _energy_settings(hass)
    found: dict[str, Any] = _from_dashboard(settings)
    for key, device_class in (
        (CONF_HOUSE_ENERGY, SensorDeviceClass.ENERGY),
        (CONF_HOUSE_POWER, SensorDeviceClass.POWER),
    ):
        if key not in found and (house := _find_house(hass, device_class)):
            found[key] = house
    power = found.get(CONF_HOUSE_POWER)
    rates = [power] + [
        source.get("stat_rate")
        for source in settings.get("energy_sources", [])
        if source.get("type") == "grid"
    ]
    expected = [
        value
        for entity_id in rates
        if entity_id and (value := _number(hass.states.get(entity_id))) is not None
    ]
    if phases := _find_phases(hass, SensorDeviceClass.POWER, power, expected):
        found[CONF_PHASE_POWER] = phases
    # Current is not compared: its sum says little about the power.
    if phases := _find_phases(hass, SensorDeviceClass.CURRENT, power, []):
        found[CONF_PHASE_CURRENT] = phases
    return found


async def metered_devices(
    hass: HomeAssistant, settings: Mapping[str, Any], house: str
) -> dict[str, str]:
    """The energy series of each metered device, with its name in the settings.

    A device that the Energy dashboard counts as a part of another one is left
    out, because the other one has its energy already."""
    found: dict[str, str] = {}
    if settings.get(CONF_FROM_ENERGY, True):
        for device in (await _energy_settings(hass)).get("device_consumption", []):
            if not device.get("included_in_stat"):
                found[device["stat_consumption"]] = device.get("name") or ""
    for entity_id in settings.get(CONF_MORE_DEVICES, []):
        found.setdefault(entity_id, "")
    ignored = {house, *settings.get(CONF_IGNORED_DEVICES, [])}
    # What this integration found is an estimate, and no plug measures it.
    return {
        s: name
        for s, name in found.items()
        if s not in ignored and not s.startswith(f"{DOMAIN}:")
    }


def device_name(hass: HomeAssistant, statistic: str) -> str:
    state = hass.states.get(statistic)
    if not state:
        return statistic
    return re.sub(r"\s+(total\s+)?energy$", "", state.name, flags=re.IGNORECASE)


async def power_sensors(
    hass: HomeAssistant, devices: Collection[str]
) -> dict[str, str | None]:
    """The power of each metered device, by its energy series. The Energy dashboard
    can know it. If not, it is on the same device."""
    rates = {
        device["stat_consumption"]: device.get("stat_rate")
        for device in (await _energy_settings(hass)).get("device_consumption", [])
    }
    # The registry knows a sensor before its integration has started.
    registry = er.async_get(hass)
    found = {}
    for energy in devices:
        entry = registry.async_get(energy)
        beside = [
            e.entity_id
            for e in er.async_entries_for_device(
                registry, (entry and entry.device_id) or ""
            )
            if e.domain == Platform.SENSOR
            and (e.device_class or e.original_device_class) == SensorDeviceClass.POWER
        ]
        # A device with several sensors has the main one with the shortest name.
        found[energy] = rates.get(energy) or min(
            beside, key=lambda s: (len(s), s), default=None
        )
    return found
