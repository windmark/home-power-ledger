"""Finds the right sensors in a home that has many similar ones."""

from __future__ import annotations

import pytest
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.home_power_ledger.discovery import suggest
from tests.conftest import set_energy_dashboard

UNITS = {"energy": "kWh", "power": "W", "current": "A", "voltage": "V"}


@pytest.fixture
def add(home):
    """Adds sensors of a device, as an integration does."""

    def add_device(device, *sensors, measured=True, platform="test"):
        entry = MockConfigEntry(domain=platform)
        entry.add_to_hass(home)
        device_id = (
            dr.async_get(home)
            .async_get_or_create(
                config_entry_id=entry.entry_id, identifiers={(platform, device)}
            )
            .id
        )
        found = []
        for name, device_class, state in sensors:
            entity = er.async_get(home).async_get_or_create(
                "sensor",
                platform,
                f"{device} {name}",
                suggested_object_id=f"{device} {name}",
                device_id=device_id,
                config_entry=entry,
                original_name=name,
                original_device_class=device_class,
            )
            attributes = {
                "device_class": device_class,
                "unit_of_measurement": UNITS[device_class],
            }
            if measured:
                attributes["state_class"] = "measurement"
            home.states.async_set(entity.entity_id, state, attributes)
            found.append(entity.entity_id)
        return found

    return add_device


def phases(name, device_class, *states):
    return [
        (name.format(n), device_class, str(s))
        for n, s in zip("123", states, strict=True)
    ]


async def test_nothing_to_find(home):
    assert await suggest(home) == {}


async def test_the_energy_dashboard_comes_first(home, add):
    add("Other", ("House energy", "energy", "5"), ("House power", "power", "500"))
    await set_energy_dashboard(
        home,
        [],
        [{"type": "home", "stat_energy_to": "sensor.a", "stat_rate": "sensor.b"}],
    )
    assert await suggest(home) == {
        "house_energy": "sensor.a",
        "house_power": "sensor.b",
    }


async def test_finds_the_house_by_its_name(home, add):
    today, total, _, power, *_ = add(
        "Inverter",
        ("House Consumption Today", "energy", "9"),
        ("House Consumption Total", "energy", "9000"),
        ("Grid Import Total", "energy", "4000"),
        ("House Power", "power", "400"),
        ("Grid to house", "power", "400"),
        ("Solar Power", "power", "0"),
    )
    assert today != total
    assert await suggest(home) == {"house_energy": total, "house_power": power}


async def test_a_sensor_without_statistics_does_not_help(home, add):
    add("Inverter", ("House Energy", "energy", "9"), measured=False)
    assert await suggest(home) == {}


async def test_prefers_the_phases_of_the_same_device(home, add):
    add("Cloud", *phases("L{} current", "current", 1, 2, 3))
    _, *current = add(
        "Inverter",
        ("House Power", "power", "400"),
        *phases("Inverter Current L{}", "current", 1, 2, 3),
    )
    assert (await suggest(home))["phase_current"] == current


async def test_picks_the_phases_that_add_up(home, add):
    """A heat pump has three phases too."""
    add("Inverter", ("House Power", "power", "400"))
    add("A heat pump", *phases("Phase {} power", "power", 900, 900, 900))
    right = add("Meter", *phases("Power L{}", "power", 40, 180, 175))
    assert (await suggest(home))["phase_power"] == right


async def test_does_not_mix_two_integrations(home, add):
    """The same inverter, once by Modbus and once in the cloud."""
    _, *current = add(
        "Inverter",
        ("House Power", "power", "400"),
        *phases("Current L{}", "current", 1, 2, 3),
    )
    add("Cloud", *phases("L{} power", "power", 40, 180, 180), platform="cloud")
    found = await suggest(home)
    assert found["phase_current"] == current
    assert "phase_power" not in found


async def test_phases_by_letter(home, add):
    found = add(
        "Meter",
        ("Phase C power", "power", "3"),
        ("Phase A power", "power", "1"),
        ("Phase B power", "power", "2"),
    )
    assert (await suggest(home))["phase_power"] == [found[1], found[2], found[0]]


async def test_two_phases_or_strings_of_panels_are_not_enough(home, add):
    add("Meter", *phases("Power L{}", "power", 1, 2, 3)[:2])
    add("Inverter", *phases("PV{} power", "power", 1, 2, 3))
    assert await suggest(home) == {}
