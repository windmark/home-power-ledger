"""Large loads in Home Assistant, from the recorder to a name."""

from __future__ import annotations

from datetime import datetime

import pytest
from homeassistant.components.recorder.statistics import statistics_during_period
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.recorder import get_instance
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)
from pytest_homeassistant_custom_component.components.diagnostics import (
    get_diagnostics_for_config_entry,
)
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from custom_components.home_power_ledger.const import DOMAIN
from custom_components.home_power_ledger.device_energy import DeviceEnergy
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

SENSOR = "sensor.home_power_ledger_questions_about_devices"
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


@pytest.fixture
async def ask(home, kitchen, hass_ws_client):  # noqa: ARG001
    """Ask what the page asks."""
    client = await hass_ws_client(home)

    async def send(command, **data):
        await client.send_json_auto_id({"type": f"{DOMAIN}/{command}", **data})
        answer = await client.receive_json()
        await home.async_block_till_done()
        return answer.get("result") or answer["error"]["code"]

    return send


def device(overview, name):
    return next(d for d in overview["devices"] if d["name"] == name)


OWNED = ["Kettle", "Filter coffee machine", "Raclette"]


@pytest.mark.usefixtures("kitchen")
async def test_finds_the_patterns(home):
    assert home.states.get(SENSOR).state == "0"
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


async def test_other_sensors_find_the_runs_again(home, kitchen, hass_storage):
    stored = hass_storage[f"{DOMAIN}.{kitchen.entry_id}"]["data"]
    assert len(stored["runs"]) == 8
    options: dict = OPTIONS | {"phases": {}}
    home.config_entries.async_update_entry(kitchen, options=options)
    await home.async_block_till_done(wait_background_tasks=True)
    runs = kitchen.runtime_data.runs.runs
    assert len(runs) == 8
    assert {r.phase for r in runs} == {None}


async def test_the_page(home, kitchen, panels):
    page = panels["power-ledger"]
    assert page["sidebar_title"] == "Power Ledger"
    assert "/panel.js?v=" in page["module_url"]
    await home.config_entries.async_unload(kitchen.entry_id)
    assert not panels


async def test_the_file_of_the_page(home, kitchen, panels, hass_client):  # noqa: ARG001
    page = panels["power-ledger"]
    answer = await (await hass_client()).get(page["module_url"])
    assert answer.status == 200
    assert f'customElements.define("{page["element"]}"' in await answer.text()


async def test_questions(home, ask):
    overview = await ask("overview", refresh=True)
    assert overview["ready"]
    assert overview["devices"] == []
    assert "Kettle" in overview["kinds"]
    overview = await ask("own", names=OWNED)
    assert home.states.get(SENSOR).state == "2"
    assert home.states.get(SENSOR).attributes["devices"] == OWNED[:2]
    raclette = device(overview, "Raclette")
    assert not raclette["listed"]
    assert raclette["question"] is None

    question = device(overview, "Kettle")["question"]
    assert question["count"] == len(question["uses"]) == 4
    assert question["habit"].startswith("Runs for about 3 minutes in one go")
    overview = await ask("answer", name="Kettle", start=question["start"], answer="yes")
    kettle = device(overview, "Kettle")
    assert kettle["question"] is None
    assert len(kettle["found"]["uses"]) == 4
    assert overview["unknown"] < overview["large_loads"]
    large = (await results(home))["large_loads"]
    assert large["patterns"][0]["device"] == "Kettle"
    assert large["patterns"][1]["asked_about"] == "Filter coffee machine"
    assert large["devices"][0] == {
        "name": "Kettle",
        "known": True,
        "phases": ["L3"],
        "energy_statistic": KETTLE_ENERGY,
    }


@pytest.mark.parametrize(("answer", "later"), (("no", False), ("later", True)))
async def test_not_yes(home, ask, answer, later):
    overview = await ask("own", names=["Kettle"])
    start = device(overview, "Kettle")["question"]["start"]
    overview = await ask("answer", name="Kettle", start=start, answer=answer)
    kettle = device(overview, "Kettle")
    assert kettle["found"] is None
    assert kettle["question"] is None
    assert kettle["later"] is later
    # The question is gone, so a second tap does nothing.
    assert await ask("answer", name="Kettle", start=start, answer="yes") == "not_found"
    assert home.states.get(SENSOR).state == "0"


async def test_the_power_of_a_use(ask, monkeypatch):
    overview = await ask("own", names=["Kettle"])
    question = device(overview, "Kettle")["question"]
    use = question["uses"][-1]
    start, seconds = use["start"], use["seconds"]
    # Only the kettle, without the 300 W of everything else
    ((after, lasts, watts),) = use["power"]
    assert after == 0
    assert (lasts, watts) == pytest.approx((200, 2000), rel=0.03)
    curve = await ask("curve", start=start, seconds=seconds)
    assert max(curve["watts"]) == 2300
    assert curve["watts"][0] == 300
    assert await ask("curve", start=at(1, "08:00"), seconds=60) == "not_found"
    # Some curves stay after the recorder has deleted the readings.
    await ask("answer", name="Kettle", start=question["start"], answer="yes")
    monkeypatch.setattr(
        "custom_components.home_power_ledger.run_history.state_changes_during_period",
        lambda *_args, **_kwargs: {},
    )
    assert await ask("curve", start=start, seconds=seconds) == curve
    first = question["uses"][0]
    assert (
        await ask("curve", start=first["start"], seconds=first["seconds"])
        == "not_found"
    )


async def test_i_am_using_it_now(home, ask, freezer):
    await ask("own", names=["Raclette"])
    begin = at(31, "22:10")
    uses = [(begin, ((1200.0, 300.0),), "L1")]
    for time, watts in power(uses, at(31, "22:05")):
        freezer.move_to(datetime.fromtimestamp(time, ZONE))
        home.states.async_set(HOUSE_POWER, watts, {"unit_of_measurement": "W"})
    freezer.move_to(datetime.fromtimestamp(begin + 330, ZONE))
    await async_wait_recording_done(home)
    live = await ask("live", since=begin - 60)
    ((start, seconds),) = live["runs"]
    assert start == pytest.approx(begin, abs=3)
    assert seconds == pytest.approx(300, abs=3)
    assert max(live["curve"]["watts"]) == 1500
    assert await ask("learn", name="Raclette", start=begin - 900) == "not_found"
    await ask("learn", name="Raclette", start=start)
    freezer.move_to(datetime.fromtimestamp(begin + 900, ZONE))
    overview = await ask("overview", refresh=True)
    assert len(device(overview, "Raclette")["found"]["uses"]) == 1


async def test_a_use_was_another_device(home, kitchen, ask):
    overview = await ask("own", names=OWNED)
    for name in OWNED[:2]:
        start = device(overview, name)["question"]["start"]
        overview = await ask("answer", name=name, start=start, answer="yes")

    def count(overview, name):
        return len(device(overview, name)["found"]["uses"])

    use = device(overview, "Kettle")["found"]["uses"][-1]
    when = {"start": use["start"], "seconds": use["seconds"]}
    there = {**when, "source": "Kettle", "target": "Filter coffee machine"}
    overview = await ask("move", **there)
    assert [count(overview, n) for n in OWNED[:2]] == [3, 5]
    assert list(await energy(home)) == ["28 08", "29 08", "30 08"]
    assert await ask("move", **there) == "not_found"
    # It is still so after a restart.
    await home.config_entries.async_reload(kitchen.entry_id)
    await home.async_block_till_done(wait_background_tasks=True)
    assert await ask("overview") == overview
    back = {**when, "source": "Filter coffee machine", "target": "Kettle"}
    overview = await ask("move", **back)
    assert [count(overview, n) for n in OWNED[:2]] == [4, 4]
    # Away, and back again
    overview = await ask("move", **when, source="Kettle", target=None)
    assert [count(overview, n) for n in OWNED[:2]] == [3, 4]
    overview = await ask("move", **when, source=None, target="Kettle")
    assert [count(overview, n) for n in OWNED[:2]] == [4, 4]
    # Only between devices that are known
    assert await ask("move", **{**there, "target": "Raclette"}) == "not_found"


async def test_ask_again(home, ask):
    await confirm(ask)
    assert await energy(home)
    overview = await ask("reset", name="Kettle")
    kettle = device(overview, "Kettle")
    assert not kettle["answered"]
    assert kettle["found"] is None
    assert kettle["question"]
    assert await energy(home) == {}
    assert await ask("reset", name="Toaster") == "not_found"


async def test_devices_stay_after_a_restart(home, kitchen, ask):
    overview = await ask("own", names=OWNED)
    question = device(overview, "Kettle")["question"]
    await ask("answer", name="Kettle", start=question["start"], answer="yes")
    question = device(overview, "Filter coffee machine")["question"]
    await ask(
        "answer",
        name="Filter coffee machine",
        start=question["start"],
        answer="no",
    )
    before = await ask("overview")
    await home.config_entries.async_reload(kitchen.entry_id)
    await home.async_block_till_done(wait_background_tasks=True)
    assert await ask("overview") == before
    # A device that is not there any more is forgotten.
    overview = await ask("own", names=["Raclette"])
    assert [d["name"] for d in overview["devices"]] == ["Raclette"]


KETTLE_KWH = 2000 * 200 / 3.6e6
KETTLE_ENERGY = f"{DOMAIN}:kettle"
KETTLE_TODAY = "sensor.home_power_ledger_kettle_today"


async def energy(hass, statistic=KETTLE_ENERGY):
    """kWh in each hour that has some."""
    await async_wait_recording_done(hass)
    rows = await get_instance(hass).async_add_executor_job(
        statistics_during_period,
        hass,
        datetime(2026, 12, 1, tzinfo=ZONE),
        None,
        {statistic},
        "hour",
        None,
        {"change"},
    )
    return {
        datetime.fromtimestamp(r["start"], ZONE).strftime("%d %H"): r["change"]
        for r in rows.get(statistic, [])
        if (r["change"] or 0) > 0.001
    }


async def confirm(ask, name="Kettle"):
    overview = await ask("own", names=[name])
    question = device(overview, name)["question"]
    await ask("answer", name=name, start=question["start"], answer="yes")


async def test_energy_for_the_dashboard(home, kitchen, ask):
    await confirm(ask)
    found = await energy(home)
    assert list(found) == [f"{day} 08" for day in (28, 29, 30, 31)]
    assert list(found.values()) == pytest.approx([KETTLE_KWH] * 4, rel=0.03)
    # The sum goes on after a restart, and nothing is counted twice.
    await home.config_entries.async_reload(kitchen.entry_id)
    await home.async_block_till_done(wait_background_tasks=True)
    assert await energy(home) == pytest.approx(found)


async def test_the_sum_goes_on_when_old_runs_are_gone(home, kitchen, ask):
    await confirm(ask)
    found = await energy(home)
    runs = kitchen.runtime_data.runs
    runs.since = datetime(2026, 12, 30, tzinfo=ZONE)
    runs.runs = [r for r in runs.runs if r.start >= at(30, "00:00")]
    # As after a restart: only the database knows the sum.
    runs._energy = DeviceEnergy(home)
    await results(home)
    assert await energy(home) == pytest.approx(found)


async def test_forgetting_a_device_removes_its_energy(home, ask):
    await confirm(ask)
    assert await energy(home)
    assert home.states.get(KETTLE_TODAY)
    await ask("own", names=["Raclette"])
    assert await energy(home) == {}
    assert home.states.get(KETTLE_TODAY) is None
    assert er.async_get(home).async_get(KETTLE_TODAY) is None


async def test_a_sensor_for_each_device(home, kitchen, ask):
    await ask("own", names=["Kettle"])
    assert home.states.get(KETTLE_TODAY) is None
    await confirm(ask)
    state = home.states.get(KETTLE_TODAY)
    assert float(state.state) == pytest.approx(KETTLE_KWH, rel=0.03)
    assert state.attributes["uses_today"] == 1
    assert state.attributes["last_used"].startswith("2026-12-31T08:00:0")
    # What the user has changed about the sensor stays.
    er.async_get(home).async_update_entity(KETTLE_TODAY, name="Tea")
    await home.config_entries.async_reload(kitchen.entry_id)
    await home.async_block_till_done(wait_background_tasks=True)
    assert home.states.get(KETTLE_TODAY).attributes["friendly_name"].endswith("Tea")


async def test_an_estimate_does_not_count_as_measured(home, kitchen, ask):
    await confirm(ask)
    await set_energy_dashboard(home, [{"stat_consumption": KETTLE_ENERGY}])
    await home.config_entries.async_reload(kitchen.entry_id)
    await home.async_block_till_done(wait_background_tasks=True)
    assert kitchen.runtime_data.devices == {}
    assert "Kettle" in (await ask("overview"))["kinds"]


async def test_new_runs_are_found_during_the_day(home, kitchen, freezer):
    begin = at(31, "22:05")
    for time, watts in power([(begin, KETTLE, "L3")], at(31, "22:01")):
        freezer.move_to(datetime.fromtimestamp(time, ZONE))
        home.states.async_set(HOUSE_POWER, watts, {"unit_of_measurement": "W"})
    await async_wait_recording_done(home)
    freezer.move_to(datetime.fromtimestamp(at(31, "22:18") + 1, ZONE))
    async_fire_time_changed(home)
    await home.async_block_till_done(wait_background_tasks=True)
    assert len(kitchen.runtime_data.runs.runs) == 9


async def test_names_that_only_differ_in_signs(ask):
    overview = await ask("own", names=["PC", "P.C.", "pc"])
    assert [d["name"] for d in overview["devices"]] == ["PC", "P.C."]


async def test_not_running(home, kitchen, ask):
    await home.config_entries.async_unload(kitchen.entry_id)
    assert await ask("overview") == "not_loaded"


async def test_nothing_to_look_for(home, panels):
    await record_home(home)
    await set_up(home, {"house_energy": OPTIONS["house_energy"]})
    assert home.states.get(SENSOR) is None
    assert not panels
    assert "large_loads" not in await results(home)


async def test_removing_it_removes_the_runs(home, kitchen, hass_storage):
    await home.config_entries.async_remove(kitchen.entry_id)
    assert not [key for key in hass_storage if key.startswith(DOMAIN)]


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
