"""The setup and the settings."""

from __future__ import annotations

import pytest
from homeassistant.data_entry_flow import FlowResultType

from custom_components.home_power_ledger.const import DOMAIN
from tests.conftest import (
    HOUSE_ENERGY,
    HOUSE_POWER,
    OPTIONS,
    PHASE_POWER,
    record_home,
    set_energy_dashboard,
    set_up,
)


async def start(hass):
    return await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})


def suggested(result):
    return {
        str(key): key.description["suggested_value"]
        for key in result["data_schema"].schema
        if key.description and "suggested_value" in key.description
    }


async def test_setup(home):
    await record_home(home)
    await set_energy_dashboard(
        home,
        [],
        [{"type": "home", "stat_energy_to": HOUSE_ENERGY, "stat_rate": HOUSE_POWER}],
    )
    result = await start(home)
    assert result["type"] is FlowResultType.FORM
    found = suggested(result)
    assert found["house_energy"] == HOUSE_ENERGY
    assert found["house_power"] == HOUSE_POWER

    result = await home.config_entries.flow.async_configure(result["flow_id"], OPTIONS)
    await home.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["options"] == OPTIONS
    assert home.states.get("sensor.home_power_ledger_status").state == "ready"

    assert (await start(home))["reason"] == "single_instance_allowed"


@pytest.mark.parametrize(
    ("change", "errors"),
    (
        ({"house_energy": "sensor.unknown"}, {"house_energy": "no_statistics"}),
        # It has a mean, and no total.
        ({"house_energy": PHASE_POWER[0]}, {"house_energy": "no_statistics"}),
        ({"phases": {"phase_power": PHASE_POWER[:2]}}, {"base": "three_phases"}),
        ({"phases": {"phase_power": PHASE_POWER[:1] * 3}}, {"base": "three_phases"}),
    ),
)
async def test_wrong_settings(home, change, errors):
    await record_home(home)
    entry = await set_up(home)
    flows = home.config_entries.options
    result = await flows.async_init(entry.entry_id)
    result = await flows.async_configure(
        result["flow_id"], {"next_step_id": "settings"}
    )
    result = await flows.async_configure(result["flow_id"], OPTIONS | change)
    assert result["errors"] == errors


async def test_wrong_sensor_at_the_setup(home):
    result = await start(home)
    result = await home.config_entries.flow.async_configure(result["flow_id"], OPTIONS)
    assert result["errors"] == {"house_energy": "no_statistics"}
    # What was entered stays.
    assert suggested(result)["house_power"] == HOUSE_POWER


async def test_new_settings_are_used_at_once(home):
    await record_home(home)
    entry = await set_up(home)
    flows = home.config_entries.options
    result = await flows.async_init(entry.entry_id)
    result = await flows.async_configure(
        result["flow_id"], {"next_step_id": "settings"}
    )
    result = await flows.async_configure(
        result["flow_id"], OPTIONS | {"advanced": {"days": 5, "hold": 120}}
    )
    await home.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    status = home.states.get("sensor.home_power_ledger_status")
    assert status.attributes["days"] == 5
