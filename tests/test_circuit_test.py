"""Testing a circuit, step by step and with times, as the user sees it."""

from __future__ import annotations

from datetime import timedelta

import pytest
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from homeassistant.util import dt as dt_util

from custom_components.home_power_ledger.const import DOMAIN
from tests.conftest import (
    FREEZER,
    HOUSE_POWER,
    NOW,
    OPTIONS,
    PHASE_CURRENT,
    record_home,
    set_up,
)

OFFICE = {"name": "Office"}


class House:
    """The house while somebody walks to the breaker."""

    def __init__(self, hass, freezer, entry):
        self.hass, self.freezer, self.entry = hass, freezer, entry
        self.load, self.base = 80.0, 300.0
        self.unit = 1.0

    async def wait(self, seconds):
        """The sensors report every 5 seconds."""
        for _ in range(int(seconds) // 5):
            self.freezer.tick(timedelta(seconds=5))
            # A value that never changes is not recorded.
            flicker = self.freezer().second % 2 / 5
            power = (self.base + self.load + flicker) / self.unit
            self.hass.states.async_set(
                HOUSE_POWER,
                str(power),
                {"unit_of_measurement": "W" if self.unit == 1 else "kW"},
            )
            for phase, entity_id in enumerate(PHASE_CURRENT):
                amps = 0.5 + (self.load / 150 if phase == 1 else 0) + flicker / 20
                self.hass.states.async_set(entity_id, f"{amps:.2f}")
        await self.hass.async_block_till_done()


@pytest.fixture
async def running(home, freezer):
    await record_home(home)
    house = House(home, freezer, await set_up(home))
    await house.wait(120)
    return house


class Flow:
    def __init__(self, hass, entry, circuit=None):
        self.flows = hass.config_entries.subentries
        self.key = (entry.entry_id, "circuit")
        self.context = (
            {"source": "reconfigure", "subentry_id": circuit}
            if circuit
            else {"source": "user"}
        )

    async def start(self):
        self.result = await self.flows.async_init(self.key, context=self.context)
        return self.result

    async def submit(self, data=None):
        self.result = await self.flows.async_configure(
            self.result["flow_id"], data or {}
        )
        return self.result

    async def choose(self, step):
        return await self.submit({"next_step_id": step})


async def test_step_by_step(home, running):
    flow = Flow(home, running.entry)
    assert (await flow.start())["step_id"] == "user"
    assert (await flow.submit(OFFICE))["type"] is FlowResultType.MENU
    assert (await flow.choose("switch_off"))["step_id"] == "switch_off"

    load, running.load = running.load, 0
    result = await flow.submit()
    assert result["step_id"] == "switch_on"
    until = dt_util.as_local(dt_util.utcnow() + timedelta(seconds=90))
    assert result["description_placeholders"]["until"] == f"{until:%H:%M:%S}"

    await running.wait(90)
    running.load = load
    assert (await flow.submit())["step_id"] == "wait"

    await running.wait(20)
    result = await flow.submit()
    assert result["errors"] == {"base": "wait_longer"}

    await running.wait(70)
    result = await flow.submit()
    assert result["step_id"] == "result"
    assert result["description_placeholders"]["watts"] == "80"
    assert result["description_placeholders"]["phase"] == "L2"

    assert (await flow.submit())["type"] is FlowResultType.CREATE_ENTRY
    await home.async_block_till_done()
    (circuit,) = running.entry.subentries.values()
    assert circuit.title == "Office"
    assert circuit.data["watts"] == pytest.approx(80, abs=2)
    assert circuit.data["tested"].startswith("2026-12-31T22:02:00")
    state = home.states.get("sensor.home_power_ledger_office")
    assert float(state.state) == circuit.data["watts"]


async def test_switched_on_too_early_starts_again(home, running):
    flow = Flow(home, running.entry)
    await flow.start()
    await flow.submit(OFFICE)
    await flow.choose("switch_off")
    await flow.submit()
    await running.wait(30)
    result = await flow.submit()
    assert (result["step_id"], result["errors"]) == (
        "switch_off",
        {"base": "too_short"},
    )


async def test_something_else_switched(home, running):
    flow = Flow(home, running.entry)
    await flow.start()
    await flow.submit(OFFICE)
    await flow.choose("switch_off")
    await flow.submit()
    running.load = 0
    await running.wait(45)
    running.base = 2300
    await running.wait(45)
    running.load = 80
    await flow.submit()
    await running.wait(90)
    result = await flow.submit()
    assert result["step_id"] == "switch_off"
    assert result["errors"] == {"base": "unsteady"}


async def test_a_device_that_does_not_start_again(home, running):
    flow = Flow(home, running.entry)
    await flow.start()
    await flow.submit(OFFICE)
    await flow.choose("switch_off")
    await flow.submit()
    running.load = 0
    await running.wait(90)
    running.load = 20
    await flow.submit()
    await running.wait(90)
    result = await flow.submit()
    assert result["step_id"] == "not_confirmed"
    assert result["description_placeholders"]["after"] == "20"
    assert (await flow.submit())["type"] is FlowResultType.CREATE_ENTRY
    (circuit,) = running.entry.subentries.values()
    assert circuit.data["watts"] == pytest.approx(80, abs=2)
    assert circuit.data["after"] == pytest.approx(20, abs=2)
    assert not circuit.data["confirmed"]


async def switch(running, seconds=90):
    """Switch something without telling anybody."""
    off = dt_util.now()
    load, running.load = running.load, 0
    await running.wait(seconds)
    on = dt_util.now()
    running.load = load
    await running.wait(120)
    return {
        "switched_off": f"{off:%Y-%m-%d %H:%M:%S}",
        "switched_on": f"{on:%Y-%m-%d %H:%M:%S}",
    }


async def test_with_times(home, running):
    times = await switch(running, seconds=300)
    flow = Flow(home, running.entry)
    await flow.start()
    await flow.submit(OFFICE | {"metered_devices": [FREEZER]})
    await flow.choose("times")
    late = dt_util.now() + timedelta(hours=1)
    result = await flow.submit(times | {"switched_on": f"{late:%Y-%m-%d %H:%M:%S}"})
    assert result["errors"] == {"base": "in_the_future"}
    result = await flow.submit(times | {"switched_on": times["switched_off"]})
    assert result["errors"] == {"base": "too_short"}
    result = await flow.submit(times)
    assert result["description_placeholders"]["watts"] == "80"
    await flow.submit()
    (circuit,) = running.entry.subentries.values()
    assert circuit.data["metered_devices"] == [FREEZER]


async def test_a_power_sensor_in_kw(home, running):
    running.unit = 1000
    await running.wait(120)
    times = await switch(running)
    answer = await home.services.async_call(
        DOMAIN, "measure_switch", times, blocking=True, return_response=True
    )
    assert answer["watts"] == pytest.approx(80, abs=2)
    assert answer["phase"] == "L2"


async def test_only_the_moment_of_switching_off(home, running):
    times = await switch(running)
    del times["switched_on"]
    answer = await home.services.async_call(
        DOMAIN, "measure_switch", times, blocking=True, return_response=True
    )
    assert answer["watts"] == pytest.approx(80, abs=2)
    assert not answer["confirmed"]


async def test_a_gap_in_the_readings(home, running):
    times = await switch(running)
    home.states.async_set(HOUSE_POWER, "unavailable")
    await running.wait(5)
    later = {
        "switched_off": times["switched_on"],
        "switched_on": f"{dt_util.now():%Y-%m-%d %H:%M:%S}",
    }
    await running.wait(120)
    with pytest.raises(ServiceValidationError) as error:
        await home.services.async_call(
            DOMAIN, "measure_switch", later, blocking=True, return_response=True
        )
    assert error.value.translation_key == "no_data"


@pytest.mark.parametrize(
    ("options", "off", "on", "key"),
    (
        ({}, NOW, NOW + timedelta(days=1), "in_the_future"),
        ({"house_power": None}, NOW, NOW, "no_power_sensor"),
    ),
)
async def test_measure_refuses(home, options, off, on, key):
    await record_home(home)
    await set_up(home, {k: v for k, v in (OPTIONS | options).items() if v})
    with pytest.raises(ServiceValidationError) as error:
        await home.services.async_call(
            DOMAIN,
            "measure_switch",
            {"switched_off": off.isoformat(), "switched_on": on.isoformat()},
            blocking=True,
            return_response=True,
        )
    assert error.value.translation_key == key


@pytest.mark.usefixtures("running")
async def test_results_for_agents(home):
    answer = await home.services.async_call(
        DOMAIN, "get_results", {}, blocking=True, return_response=True
    )
    assert answer["kwh_per_day"] == {
        "house": 8,
        "measured": 1.2,
        "tested": 0,
        "unmapped": 6.8,
    }
    assert answer["phases_always_on_watts"] == {"L1": 50, "L2": 200, "L3": 0}


async def test_actions_without_a_running_integration(home):
    entry = await set_up_empty(home)
    assert await home.config_entries.async_unload(entry.entry_id)
    with pytest.raises(ServiceValidationError) as error:
        await home.services.async_call(
            DOMAIN, "get_results", {}, blocking=True, return_response=True
        )
    assert error.value.translation_key == "not_loaded"


async def set_up_empty(hass):
    await record_home(hass, days=1)
    return await set_up(hass)


async def test_change_the_name_and_keep_the_result(home):
    await record_home(home)
    entry = await set_up(
        home, subentries=[("Office", {"watts": 120.0}), ("PC", {"watts": 40.0})]
    )
    flow = Flow(home, entry, "pc")
    assert (await flow.start())["menu_options"] == ["switch_off", "times", "edit"]
    await flow.choose("edit")
    result = await flow.submit({"name": "Computer", "part_of": "office", "watts": 40.0})
    assert result["reason"] == "reconfigure_successful"
    circuit = entry.subentries["pc"]
    assert circuit.title == "Computer"
    assert circuit.data["watts"] == 40
    assert circuit.data["part_of"] == "office"


async def test_correct_a_result_on_a_circuit_that_is_gone(home):
    await record_home(home)
    entry = await set_up(
        home, subentries=[("PC", {"watts": 40.0, "part_of": "gone", "note": "old"})]
    )
    flow = Flow(home, entry, "pc")
    await flow.start()
    await flow.choose("edit")
    data = {"name": "PC", "watts": 55.0, "phase": "L3", "always_on": False}
    assert (await flow.submit(data))["reason"] == "reconfigure_successful"
    await home.async_block_till_done()
    data = entry.subentries["pc"].data
    assert (data["watts"], data["phase"], data["note"]) == (55, "L3", "old")
    assert "part_of" not in data
    assert entry.runtime_data.data.tested == 0


async def test_needs_the_power_of_the_house(home):
    await record_home(home)
    entry = await set_up(home, {"house_energy": OPTIONS["house_energy"]})
    result = await Flow(home, entry).start()
    assert result["reason"] == "no_power_sensor"
