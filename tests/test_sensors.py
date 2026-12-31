"""The ledger in Home Assistant, from recorded statistics to sensors."""

from __future__ import annotations

from datetime import timedelta

import pytest
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import async_fire_time_changed
from pytest_homeassistant_custom_component.components.diagnostics import (
    get_diagnostics_for_config_entry,
)

from tests.conftest import (
    FREEZER,
    NOW,
    OPTIONS,
    PHASE_POWER,
    record_home,
    set_energy_dashboard,
    set_up,
)

PREFIX = "sensor.home_power_ledger_"


def value(hass, name):
    return float(hass.states.get(PREFIX + name).state)


async def test_sensors(home):
    await record_home(home)
    await set_up(home)
    assert value(home, "unmapped_energy") == pytest.approx(8 - 1.2)
    assert value(home, "unmapped_share") == pytest.approx(85)
    assert value(home, "always_on_without_a_plug") == pytest.approx(200)
    assert value(home, "always_on_l2") == pytest.approx(200)
    status = home.states.get(PREFIX + "status")
    assert status.state == "ready"
    # Today is not over, and the setting is 14 days.
    assert status.attributes["days"] == 14
    assert status.attributes["last_day"] == "2026-12-30"


async def test_circuits_explain_the_always_on_load(home):
    await record_home(home)
    await set_up(
        home,
        subentries=[
            ("Office", {"watts": 120.0}),
            ("PC", {"watts": 40.0, "part_of": "office"}),
            ("Cellar", {"watts": 90.0, "metered_devices": [FREEZER]}),
        ],
    )
    assert value(home, "always_on_and_unexplained") == pytest.approx(200 - 120 - 40)
    assert value(home, "office") == 120
    cellar = home.states.get(PREFIX + "cellar")
    assert float(cellar.state) == 90
    assert cellar.attributes["without_plugs"] == pytest.approx(40)


async def test_waits_for_days(home):
    await record_home(home, days=2)
    await set_up(home)
    assert home.states.get(PREFIX + "status").state == "collecting"
    assert home.states.get(PREFIX + "unmapped_energy").state == "unknown"


async def test_a_new_day_brings_new_numbers(home, freezer):
    await record_home(home)
    await set_up(home)
    await set_energy_dashboard(home, [])
    freezer.move_to(NOW + timedelta(hours=2, minutes=31))
    async_fire_time_changed(home)
    await home.async_block_till_done(wait_background_tasks=True)
    assert value(home, "always_on_without_a_plug") == pytest.approx(250)


@pytest.mark.parametrize(
    ("devices", "expected"),
    (
        # The dashboard counts the freezer as a part of the cellar.
        (
            {"from_energy_dashboard": True},
            0.0,
        ),
        ({"from_energy_dashboard": False}, 0.0),
        ({"from_energy_dashboard": False, "more_devices": [FREEZER]}, 1.2),
        ({"more_devices": [FREEZER], "ignored_devices": [FREEZER]}, 0.0),
    ),
)
async def test_which_devices_count(home, devices, expected):
    await record_home(home)
    await set_energy_dashboard(
        home,
        [
            {"stat_consumption": "sensor.cellar_energy"},
            {
                "stat_consumption": FREEZER,
                "included_in_stat": "sensor.cellar_energy",
            },
        ],
    )
    await set_up(home, OPTIONS | {"devices": devices})
    state = home.states.get(PREFIX + "unmapped_energy")
    assert state.attributes["measured_by_plugs"] == pytest.approx(expected)


async def test_only_the_energy_meter_is_necessary(home):
    await record_home(home)
    await set_up(home, {"house_energy": OPTIONS["house_energy"]})
    assert value(home, "always_on_without_a_plug") == pytest.approx(200)
    assert home.states.get(PREFIX + "always_on_l1") is None


async def test_sensors_of_removed_circuits_go_away(home):
    await record_home(home)
    entry = await set_up(home, subentries=[("Office", {"watts": 120.0})])
    home.config_entries.async_remove_subentry(entry, "office")
    await home.async_block_till_done()
    assert er.async_get(home).async_get(PREFIX + "office") is None
    assert value(home, "always_on_and_unexplained") == pytest.approx(200)


async def test_diagnostics(home, hass_client):
    await record_home(home)
    entry = await set_up(home, subentries=[("Office", {"watts": 120.0})])
    found = await get_diagnostics_for_config_entry(home, hass_client, entry)
    assert found["options"]["phases"]["phase_power"] == PHASE_POWER
    assert found["report"]["kwh_per_day"]["house"] == 8
    assert found["report"]["devices"][0]["name"] == "Freezer"
    assert found["report"]["circuits"][0]["watts"] == 120


async def test_unload(home):
    await record_home(home)
    entry = await set_up(home)
    assert await home.config_entries.async_unload(entry.entry_id)
