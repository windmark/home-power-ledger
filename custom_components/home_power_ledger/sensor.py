"""The ledger as sensors. They change once a day."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigSubentry
from homeassistant.const import (
    PERCENTAGE,
    EntityCategory,
    UnitOfEnergy,
    UnitOfPower,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util
from homeassistant.util import slugify

from .const import (
    CONF_AFTER,
    CONF_CONFIRMED,
    CONF_ERROR,
    CONF_GROUP,
    CONF_NOTE,
    CONF_PART_OF,
    CONF_PHASE,
    CONF_PHASE_POWER,
    CONF_PHASES,
    CONF_TESTED,
    CONF_WATTS,
    DOMAIN,
    PHASES,
)
from .coordinator import LedgerConfigEntry, LedgerCoordinator, circuits
from .core.devices import each_use
from .core.energy import by_hour
from .core.ledger import Ledger
from .run_history import RunHistory


@dataclass(frozen=True, kw_only=True)
class LedgerDescription(SensorEntityDescription):
    value: Callable[[Ledger], float | str | None]
    details: Callable[[Ledger], Mapping[str, Any]] = lambda _: {}


def _round(value: float | None, digits: int = 1) -> float | None:
    return None if value is None else round(value, digits)


def _watts(key: str) -> dict[str, Any]:
    return {
        "key": key,
        "translation_key": key,
        "device_class": SensorDeviceClass.POWER,
        "native_unit_of_measurement": UnitOfPower.WATT,
        "state_class": SensorStateClass.MEASUREMENT,
        "suggested_display_precision": 0,
    }


HOUSE = (
    LedgerDescription(
        key="unmapped_energy",
        translation_key="unmapped_energy",
        native_unit_of_measurement="kWh/d",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        value=lambda x: x.unmapped,
        details=lambda x: {
            "house": _round(x.house, 2),
            "measured_by_plugs": _round(x.measured, 2),
            "found_by_tests": _round(x.tested, 2),
        },
    ),
    LedgerDescription(
        key="unmapped_share",
        translation_key="unmapped_share",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        value=lambda x: None if x.unmapped_share is None else x.unmapped_share * 100,
    ),
    LedgerDescription(
        **_watts("always_on"),
        value=lambda x: x.always_on,
        details=lambda x: {"measured_by_plugs": _round(x.always_on_measured)},
    ),
    LedgerDescription(
        key="status",
        translation_key="status",
        device_class=SensorDeviceClass.ENUM,
        options=["ready", "collecting", "too_much_tested"],
        entity_category=EntityCategory.DIAGNOSTIC,
        value=lambda x: (
            "too_much_tested"
            if x.too_much_tested
            else "ready"
            if x.ready
            else "collecting"
        ),
        details=lambda x: {
            "days": x.days,
            "first_day": x.first_day,
            "last_day": x.last_day,
            "phase_days": x.phase_days,
        },
    ),
)

UNEXPLAINED = LedgerDescription(
    **_watts("always_on_unexplained"),
    value=lambda x: x.always_on_unexplained,
    details=lambda x: {"found_by_tests": _round(x.always_on_tested)},
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LedgerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    has_phases = entry.options.get(CONF_PHASES, {}).get(CONF_PHASE_POWER)
    sensors: list[LedgerEntity | PatternsSensor] = [
        *(LedgerSensor(coordinator, d) for d in HOUSE),
        UnexplainedSensor(coordinator, UNEXPLAINED),
        *(PhaseSensor(coordinator, name) for name in PHASES if has_phases),
        *(CircuitSensor(coordinator, circuit) for circuit in circuits(entry)),
    ]
    if coordinator.runs:
        sensors.append(PatternsSensor(coordinator, coordinator.runs))
    registry = er.async_get(hass)
    current = {sensor.unique_id for sensor in sensors}
    if coordinator.runs:
        devices = coordinator.runs.devices.values()
        current |= {_device_key(entry, d.name) for d in devices if d.shapes}
    # Of circuits that were removed, and of phases that are no longer set
    for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
        if entity.unique_id not in current:
            registry.async_remove(entity.entity_id)
    async_add_entities(sensors)
    if coordinator.runs:
        _follow_devices(entry, coordinator.runs, async_add_entities)


def _device_key(entry: LedgerConfigEntry, name: str) -> str:
    return f"{entry.entry_id}_device_{slugify(name)}"


def _follow_devices(
    entry: LedgerConfigEntry,
    runs: RunHistory,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """A sensor for each device that is known, also for those that come later."""
    added: set[str] = set()

    @callback
    def update() -> None:
        known = {d.name for d in runs.devices.values() if d.shapes}
        async_add_entities(DeviceSensor(runs, name) for name in known - added)
        registry = er.async_get(runs.hass)
        for name in added - known:
            key = _device_key(entry, name)
            if entity_id := registry.async_get_entity_id("sensor", DOMAIN, key):
                registry.async_remove(entity_id)
        added.clear()
        added.update(known)

    update()
    entry.async_on_unload(runs.async_add_listener(update))


class LedgerEntity(CoordinatorEntity[LedgerCoordinator], SensorEntity):
    _attr_has_entity_name = True

    def __init__(self, coordinator: LedgerCoordinator, key: str) -> None:
        super().__init__(coordinator)
        entry_id = coordinator.config_entry.entry_id
        self._attr_unique_id = f"{entry_id}_{key}"
        self._attr_device_info = _device(entry_id)


def _device(entry_id: str) -> DeviceInfo:
    return DeviceInfo(
        identifiers={(DOMAIN, entry_id)},
        name="Home Power Ledger",
        entry_type=DeviceEntryType.SERVICE,
    )


class DeviceSensor(CoordinatorEntity[RunHistory], SensorEntity):
    """What a device used today. It has no statistics of its own, because those for
    the Energy dashboard have the right hours."""

    _attr_has_entity_name = True
    entity_description = SensorEntityDescription(
        key="device_today",
        translation_key="device_today",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=2,
    )

    def __init__(self, runs: RunHistory, name: str) -> None:
        super().__init__(runs)
        entry = runs.config_entry
        self._name = name
        self._attr_unique_id = _device_key(entry, name)
        self._attr_device_info = _device(entry.entry_id)
        self._attr_translation_placeholders = {"device": name}

    @property
    def _uses(self) -> list[tuple[float, float]] | None:
        pattern = self.coordinator.pattern_of(self._name)
        return each_use(pattern) if pattern else None

    @property
    def native_value(self) -> float | None:
        pattern = self.coordinator.pattern_of(self._name)
        if not pattern:
            return None
        today = dt_util.start_of_local_day().timestamp()
        hours = by_hour(pattern.runs)
        return round(sum(kwh for hour, kwh in hours.items() if hour >= today), 3)

    @property
    def extra_state_attributes(self) -> Mapping[str, Any]:
        if not (uses := self._uses):
            return {}
        today = dt_util.start_of_local_day().timestamp()
        last = dt_util.as_local(dt_util.utc_from_timestamp(uses[-1][0]))
        return {
            "last_used": last.isoformat(timespec="seconds"),
            "uses_today": sum(start >= today for start, _ in uses),
        }


class PatternsSensor(CoordinatorEntity[RunHistory], SensorEntity):
    """How many questions about the devices are open."""

    _attr_has_entity_name = True
    entity_description = SensorEntityDescription(
        key="patterns_to_name",
        translation_key="patterns_to_name",
        state_class=SensorStateClass.MEASUREMENT,
    )
    _unrecorded_attributes = frozenset({"devices"})

    def __init__(self, ledger: LedgerCoordinator, runs: RunHistory) -> None:
        super().__init__(runs)
        entry_id = ledger.config_entry.entry_id
        self._attr_unique_id = f"{entry_id}_patterns_to_name"
        self._attr_device_info = _device(entry_id)

    @property
    def native_value(self) -> int | None:
        found = self.coordinator.data
        return None if found is None else len(self.coordinator.questions())

    @property
    def extra_state_attributes(self) -> Mapping[str, Any]:
        history = self.coordinator
        return {
            "large_loads": round(history.per_day(history.runs), 2),
            "devices": list(history.questions()),
        }


class LedgerSensor(LedgerEntity):
    """One number of the ledger."""

    entity_description: LedgerDescription

    def __init__(
        self, coordinator: LedgerCoordinator, description: LedgerDescription
    ) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> float | str | None:
        return self.entity_description.value(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> Mapping[str, Any]:
        return self.entity_description.details(self.coordinator.data)


class UnexplainedSensor(LedgerSensor):
    """What the tests leave of the always-on load, with what they found."""

    @property
    def extra_state_attributes(self) -> Mapping[str, Any]:
        found = self.coordinator.data.circuits
        ranked = sorted(
            circuits(self.coordinator.config_entry),
            key=lambda c: found.get(c.subentry_id, 0.0),
            reverse=True,
        )
        return {
            **super().extra_state_attributes,
            "circuits": {
                c.title: round(found.get(c.subentry_id, 0.0))
                for c in ranked
                if not c.data.get(CONF_PART_OF)
            },
        }


class PhaseSensor(LedgerEntity):
    """What a phase draws all the time, with the metered devices."""

    entity_description = SensorEntityDescription(**_watts("phase_always_on"))

    def __init__(self, coordinator: LedgerCoordinator, phase: str) -> None:
        super().__init__(coordinator, f"always_on_{phase.lower()}")
        self._phase = phase
        self._attr_translation_placeholders = {"phase": phase}

    @property
    def native_value(self) -> float | None:
        return self.coordinator.data.phases.get(self._phase)


class CircuitSensor(LedgerEntity):
    """What a circuit or a device drew when it was tested."""

    entity_description = SensorEntityDescription(**_watts("circuit"))

    def __init__(self, coordinator: LedgerCoordinator, circuit: ConfigSubentry) -> None:
        super().__init__(coordinator, circuit.subentry_id)
        self._circuit = circuit
        self._attr_translation_placeholders = {"circuit": circuit.title}

    @property
    def native_value(self) -> float:
        return float(self._circuit.data[CONF_WATTS])

    @property
    def extra_state_attributes(self) -> Mapping[str, Any]:
        ledger, circuit = self.coordinator.data, self._circuit
        details = {
            "error": circuit.data[CONF_ERROR],
            "phase": circuit.data[CONF_PHASE],
            "tested": circuit.data[CONF_TESTED],
            "without_plugs": _round(ledger.circuits.get(circuit.subentry_id)),
            "not_found_yet": _round(ledger.circuits_left.get(circuit.subentry_id)),
            **{
                key: circuit.data.get(key)
                for key in (CONF_CONFIRMED, CONF_AFTER, CONF_GROUP, CONF_NOTE)
            },
        }
        return {key: value for key, value in details.items() if value not in (None, "")}
