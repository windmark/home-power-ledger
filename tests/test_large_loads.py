"""Large loads in Home Assistant, from the recorder to a name."""

from __future__ import annotations

from datetime import datetime

import pytest
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.components.diagnostics import (
    get_diagnostics_for_config_entry,
)
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from custom_components.home_power_ledger.const import DOMAIN
from custom_components.home_power_ledger.discovery import power_sensors
from tests.conftest import (
    HOUSE_POWER,
    NOW,
    OPTIONS,
    PHASE_CURRENT,
    record_home,
    set_energy_dashboard,
    set_up,
)
from tests.home import ZONE
from tests.kitchen import COFFEE_COLD, KETTLE, at, currents, power

SENSOR = "sensor.home_power_ledger_large_loads_to_name"
USES = [
    use
    for day in (28, 29, 30, 31)
    for use in (
        (at(day, "08:00"), KETTLE, "L3"),
        (at(day, "09:00"), COFFEE_COLD, "L3"),
    )
]


async def record_power(hass, freezer, uses=USES):
    """The readings of a few days, as if the sensors had just sent them."""
    start = at(27, "12:00")
    changes = [(t, HOUSE_POWER, w, "W") for t, w in power(uses, start)]
    for entity_id, samples in zip(
        PHASE_CURRENT, currents(uses, start).values(), strict=True
    ):
        changes += [(t, entity_id, a, "A") for t, a in samples]
    for time, entity_id, value, unit in sorted(changes):
        freezer.move_to(datetime.fromtimestamp(time, ZONE))
        hass.states.async_set(entity_id, value, {"unit_of_measurement": unit})
    await async_wait_recording_done(hass)
    freezer.move_to(NOW)


@pytest.fixture
async def kitchen(home, freezer):
    await record_home(home)
    await record_power(home, freezer)
    entry = await set_up(home)
    await home.async_block_till_done(wait_background_tasks=True)
    return entry


async def results(hass, **data):
    return await hass.services.async_call(
        DOMAIN, "get_results", data, blocking=True, return_response=True
    )


async def start(hass, entry):
    return await hass.config_entries.subentries.async_init(
        (entry.entry_id, "pattern"), context={"source": "user"}
    )


async def give_name(hass, entry, option, name):
    form = await start(hass, entry)
    step = hass.config_entries.subentries.async_configure
    form = await step(form["flow_id"], {"pattern": option})
    assert form["step_id"] == "name"
    done = await step(form["flow_id"], {"name": name})
    await hass.async_block_till_done(wait_background_tasks=True)
    return form, done


@pytest.mark.usefixtures("kitchen")
async def test_finds_the_patterns(home):
    state = home.states.get(SENSOR)
    assert state.state == "2"
    assert state.attributes["patterns"] == [
        "2.0 kW on L3 for 3 min",
        "1.6 kW, then 1.0 kW on L3 for 4 min",
    ]
    found = (await results(home, all_runs=True))["large_loads"]
    assert found["ready"]
    kettle, coffee = found["patterns"]
    assert kettle["suggestions"][0]["kind"] == "Kettle"
    assert kettle["runs"] == kettle["days_seen"] == 4
    assert kettle["starts_by_hour"] == {"8": 4}
    assert coffee["suggestions"][0]["kind"] == "Filter coffee machine"
    assert coffee["heats_up_first"]
    assert len(found["all_runs"]) == 8
    assert found["all_runs"][0].startswith("2026-12-28T08:00:00+01:00 L3 2000W/")


async def test_runs_are_not_found_twice(home, kitchen):
    for _ in range(2):
        await results(home)
    assert len(kitchen.runtime_data.runs.runs) == 8


async def test_runs_stay_after_the_recorder_deleted_the_readings(
    home, kitchen, monkeypatch
):
    monkeypatch.setattr(
        "custom_components.home_power_ledger.run_history.state_changes_during_period",
        lambda *_args, **_kwargs: {},
    )
    await home.config_entries.async_reload(kitchen.entry_id)
    await home.async_block_till_done(wait_background_tasks=True)
    assert len(kitchen.runtime_data.runs.runs) == 8
    assert home.states.get(SENSOR).state == "2"


async def test_other_sensors_find_the_runs_again(home, kitchen, hass_storage):
    stored = hass_storage[f"{DOMAIN}.{kitchen.entry_id}"]["data"]
    assert len(stored["runs"]) == 8
    options: dict = OPTIONS | {"phases": {}}
    home.config_entries.async_update_entry(kitchen, options=options)
    await home.async_block_till_done(wait_background_tasks=True)
    runs = kitchen.runtime_data.runs.runs
    assert len(runs) == 8
    assert {r.phase for r in runs} == {None}


async def test_give_a_name(home, kitchen):
    form = await start(home, kitchen)
    labels = form["data_schema"].schema["pattern"].config["options"]
    assert "Kettle" in labels[0]["label"]
    form, done = await give_name(home, kitchen, "0", "Kettle")
    texts = form["description_placeholders"]
    assert texts["runs"] == "4"
    assert "8:00–9:00" in texts["hours"]
    assert "31.12. 08:00" in texts["last"]
    assert done["title"] == "Kettle"
    assert done["data"]["shapes"][0]["watts"] == [2000]
    assert home.states.get(SENSOR).state == "1"
    first = (await results(home))["large_loads"]["patterns"][0]
    assert first["name"] == "Kettle"
    assert first["runs"] == 4


async def test_two_patterns_of_one_device(home, kitchen):
    await give_name(home, kitchen, "0", "Kitchen")
    _, done = await give_name(home, kitchen, "0", "Kitchen")
    assert done["reason"] == "added"
    (named,) = kitchen.subentries.values()
    assert len(named.data["shapes"]) == 2
    assert home.states.get(SENSOR).state == "0"
    assert (await start(home, kitchen))["reason"] == "no_patterns"


async def test_change_a_name(home, kitchen):
    await give_name(home, kitchen, "0", "Kettle")
    (named,) = kitchen.subentries.values()
    form = await kitchen.start_subentry_reconfigure_flow(home, named.subentry_id)
    await home.config_entries.subentries.async_configure(
        form["flow_id"], {"name": "Water boiler"}
    )
    await home.async_block_till_done(wait_background_tasks=True)
    (named,) = kitchen.subentries.values()
    assert named.title == "Water boiler"


async def test_nothing_to_look_for(home):
    await record_home(home)
    entry = await set_up(home, {"house_energy": OPTIONS["house_energy"]})
    assert home.states.get(SENSOR) is None
    assert (await start(home, entry))["reason"] == "no_power_sensor"
    assert "large_loads" not in await results(home)


async def test_removing_it_removes_the_runs(home, kitchen, hass_storage):
    await home.config_entries.async_remove(kitchen.entry_id)
    assert f"{DOMAIN}.{kitchen.entry_id}" not in hass_storage


async def test_diagnostics(home, kitchen, hass_client):
    found = await get_diagnostics_for_config_entry(home, hass_client, kitchen)
    assert len(found["large_loads"]["all_runs"]) == 8


async def test_the_power_of_a_plug(home):
    """The dashboard knows it, or it is on the same device."""
    entry = MockConfigEntry(domain="test")
    entry.add_to_hass(home)
    registry = er.async_get(home)
    device = dr.async_get(home).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("test", "plug")}
    )
    energy, power_sensor = (
        registry.async_get_or_create(
            "sensor",
            "test",
            kind,
            suggested_object_id=f"plug_{kind}",
            device_id=device.id,
            config_entry=entry,
            original_device_class=kind,
        ).entity_id
        for kind in ("energy", "power")
    )
    await set_energy_dashboard(
        home, [{"stat_consumption": "sensor.a", "stat_rate": "sensor.b"}]
    )
    assert await power_sensors(home, ["sensor.a", energy, "sensor.c"]) == {
        "sensor.a": "sensor.b",
        energy: power_sensor,
        "sensor.c": None,
    }
