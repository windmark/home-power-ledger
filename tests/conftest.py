"""Home Assistant with the recorder and the made-up home."""

from __future__ import annotations

import logging
from datetime import date, datetime
from unittest.mock import patch

import pytest
from homeassistant.components.energy.data import async_get_manager
from homeassistant.components.recorder.db_schema import Statistics
from homeassistant.components.recorder.models import (
    StatisticMeanType,
    StatisticMetaData,
)
from homeassistant.components.recorder.statistics import async_import_statistics
from homeassistant.core import HomeAssistant
from homeassistant.helpers.recorder import get_instance, session_scope
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    mock_component,
)
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)
from sqlalchemy import insert

from custom_components.home_power_ledger.const import DOMAIN
from tests.home import ZONE, freezer, hours, house, phases

logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)

NOW = datetime(2026, 12, 31, 22, 0, tzinfo=ZONE)
HOUSE_ENERGY = "sensor.inverter_house_total"
HOUSE_POWER = "sensor.inverter_house_power"
FREEZER = "sensor.freezer_energy"
PHASE_POWER = [f"sensor.meter_l{n}_power" for n in (1, 2, 3)]
PHASE_CURRENT = [f"sensor.inverter_current_l{n}" for n in (1, 2, 3)]
OPTIONS = {
    "house_energy": HOUSE_ENERGY,
    "house_power": HOUSE_POWER,
    "phases": {"phase_power": PHASE_POWER, "phase_current": PHASE_CURRENT},
    "devices": {"from_energy_dashboard": True},
    "advanced": {"days": 14, "hold": 90},
}


@pytest.fixture
def panels():
    """The pages in the sidebar. The real frontend is large, and not installed."""
    found: dict = {}

    async def add(_hass, path, element, **details):
        found[path] = {"element": element, **details}

    where = "custom_components.home_power_ledger.panel."
    with (
        patch(where + "async_register_panel", add),
        patch(where + "async_remove_panel", lambda _hass, path: found.pop(path)),
    ):
        yield found


@pytest.fixture
async def home(
    recorder_mock,  # noqa: ARG001 - must be set up before hass
    enable_custom_integrations,  # noqa: ARG001
    panels,  # noqa: ARG001
    hass,
    freezer,
):
    """A home in Augsburg on New Year's Eve."""
    for page in ("frontend", "panel_custom"):
        mock_component(hass, page)
    await hass.config.async_set_time_zone("Europe/Berlin")
    freezer.move_to(NOW)
    yield hass
    await hass.async_block_till_done(wait_background_tasks=True)


async def record(
    hass: HomeAssistant, statistic: str, unit: str, values: dict[int, float]
):
    """Record hours of a counter in kWh, or the means of a power in W."""
    is_energy = unit == "kWh"
    metadata: StatisticMetaData = {
        "mean_type": (
            StatisticMeanType.NONE if is_energy else StatisticMeanType.ARITHMETIC
        ),
        "has_sum": is_energy,
        "name": None,
        "source": "recorder",
        "statistic_id": statistic,
        "unit_class": "energy" if is_energy else "power",
        "unit_of_measurement": unit,
    }
    total, rows = 0.0, []
    for hour, value in values.items():
        total += value
        rows.append(
            {"start_ts": hour, "state": total, "sum": total}
            if is_energy
            else {"start_ts": hour, "mean": value}
        )
    async_import_statistics(hass, metadata, [])
    await async_wait_recording_done(hass)
    recorder = get_instance(hass)

    def insert_rows():
        with session_scope(hass=hass) as session:
            known = recorder.statistics_meta_manager.get(session, statistic)
            assert known
            metadata_id = known[0]
            session.execute(
                insert(Statistics), [{"metadata_id": metadata_id, **r} for r in rows]
            )

    await recorder.async_add_executor_job(insert_rows)


async def set_energy_dashboard(hass: HomeAssistant, devices: list, sources=()):
    """The settings as they are stored. Newer versions know more than this one."""
    (await async_get_manager(hass)).data = {
        "energy_sources": list(sources),
        "device_consumption": devices,
        "device_consumption_water": [],
    }


async def record_home(hass: HomeAssistant, days: int = 20):
    """The last days of the made-up home, up to midnight."""
    times = hours(date(2026, 12, 31 - days), days)
    await record(hass, HOUSE_ENERGY, "kWh", house(times))
    power = {h: kwh * 1000 for h, kwh in house(times).items()}
    await record(hass, HOUSE_POWER, "W", power)
    await record(hass, FREEZER, "kWh", freezer(times))
    for entity_id, values in zip(PHASE_POWER, phases(times).values(), strict=True):
        await record(hass, entity_id, "W", values)
    await set_energy_dashboard(hass, [{"stat_consumption": FREEZER, "name": "Freezer"}])


async def set_up(hass: HomeAssistant, options=OPTIONS, subentries=()):
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Home Power Ledger",
        options=options,
        subentries_data=[
            {
                "subentry_type": "circuit",
                "subentry_id": name.lower(),
                "title": name,
                "unique_id": None,
                "data": {"error": 2.0, "phase": "L2", "tested": "2026-12-30", **data},
            }
            for name, data in subentries
        ],
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry
