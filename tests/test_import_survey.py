"""Importing the file from the laptop."""

from __future__ import annotations

import io
from contextlib import contextmanager
from unittest.mock import patch

import pytest
from homeassistant.data_entry_flow import FlowResultType

from tests.conftest import FREEZER, OPTIONS, record_home, set_up
from tests.core.test_survey import HEADER, line, survey

FLOW = "custom_components.home_power_ledger.config_flow"
PLUG = "Freezer (50 W)"
UNEXPLAINED = "sensor.home_power_ledger_always_on_and_unexplained"


@pytest.fixture
def upload(tmp_path):
    """Pretends that the user uploaded these lines."""

    def upload(lines):
        path = tmp_path / "survey.jsonl"
        path.write_bytes(
            lines if isinstance(lines, bytes) else "\n".join(lines).encode()
        )

        @contextmanager
        def uploaded(_hass, _file_id):
            yield path

        return patch(f"{FLOW}.process_uploaded_file", uploaded)

    return upload


async def start(hass, entry):
    flows = hass.config_entries.options
    result = await flows.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.MENU
    return await flows.async_configure(result["flow_id"], {"next_step_id": "survey"})


async def submit(hass, result, data):
    return await hass.config_entries.options.async_configure(result["flow_id"], data)


async def import_survey(hass, entry, upload, lines, circuits, plugs):
    with upload(lines):
        result = await submit(hass, await start(hass, entry), {"file": "a" * 32})
    result = await submit(hass, result, {"tests": circuits})
    if circuits:
        assert result["step_id"] == "plugs"
        result = await submit(hass, result, plugs)
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    return {s.title: s.data for s in entry.subentries.values()}


async def test_adds_new_circuits_and_updates_known_ones(home, upload):
    await record_home(home)
    entry = await set_up(home, subentries=[("Cellar", {"watts": 90.0, "phase": "L1"})])
    found = await import_survey(
        home, entry, upload, survey(), ["Office", "Cellar"], {PLUG: "Office"}
    )
    assert entry.options == OPTIONS
    assert found["Office"]["watts"] == pytest.approx(120)
    assert found["Office"]["phase"] == "L2"
    assert found["Office"]["note"] == "printer"
    assert found["Office"]["metered_devices"] == [FREEZER]
    assert found["Cellar"]["watts"] == pytest.approx(40)
    state = home.states.get("sensor.home_power_ledger_office")
    assert float(state.state) == 120
    assert state.attributes["group"] == "RCD 1"
    state = home.states.get(UNEXPLAINED)
    assert float(state.state) == pytest.approx(200 - 70 - 40)
    assert state.attributes["circuits"] == {"Office": 70, "Cellar": 40}


async def test_import_twice(home, upload):
    """The office has a new name since. The plug is known already."""
    await record_home(home)
    entry = await set_up(home)
    chosen = ["Office"]
    await import_survey(home, entry, upload, survey(), chosen, {PLUG: "Office"})
    (circuit,) = entry.subentries.values()
    home.config_entries.async_update_subentry(entry, circuit, title="Study")
    await home.async_block_till_done()
    with upload(survey()):
        result = await submit(home, await start(home, entry), {"file": "a" * 32})
    result = await submit(home, result, {"tests": chosen})
    (field,) = result["data_schema"].schema
    assert field.description == {"suggested_value": "Office"}
    await submit(home, result, {PLUG: "Office"})
    (circuit,) = entry.subentries.values()
    assert circuit.title == "Study"


async def test_import_again_keeps_what_the_user_has_set(home, upload):
    await record_home(home)
    entry = await set_up(home)
    await import_survey(home, entry, upload, survey(), ["Cellar"], {})
    (cellar,) = entry.subentries.values()
    mine = {"phase": "L3", "always_on": False, "metered_devices": ["sensor.small"]}
    home.config_entries.async_update_subentry(
        entry, cellar, data={**cellar.data, **mine}
    )
    await home.async_block_till_done()
    with upload(survey()):
        result = await submit(home, await start(home, entry), {"file": "a" * 32})
    (field,) = result["data_schema"].schema
    assert field.default() == ["Office"]
    result = await submit(home, result, {"tests": ["Cellar"]})
    await submit(home, result, {PLUG: "Cellar"})
    (cellar,) = entry.subentries.values()
    assert cellar.data["metered_devices"] == [FREEZER, "sensor.small"]
    assert {**cellar.data, **mine} == {
        **cellar.data,
        "metered_devices": mine["metered_devices"],
    }


async def test_an_older_test_is_not_selected(home, upload):
    await record_home(home)
    saved = {"watts": 90.0, "tested": "2026-12-31T20:00:00+01:00"}
    entry = await set_up(home, subentries=[("Office", saved)])
    with upload(survey()):
        result = await submit(home, await start(home, entry), {"file": "a" * 32})
    (field,) = result["data_schema"].schema
    assert field.default() == ["Cellar"]


async def test_more_than_the_always_on_load_is_not_always_on(home, upload):
    """An oven that ran during the test."""
    await record_home(home)
    entry = await set_up(home)
    lines = [text.replace('"house": 2', '"house": 9') for text in survey()]
    found = await import_survey(home, entry, upload, lines, ["Office"], {})
    assert found["Office"]["watts"] == pytest.approx(820)
    assert not found["Office"]["always_on"]
    assert entry.runtime_data.data.tested == 0


async def test_with_a_real_upload(home, hass_client):
    await record_home(home)
    entry = await set_up(home)
    form = await start(home, entry)
    client = await hass_client()
    answer = await client.post(
        "/api/file_upload", data={"file": io.StringIO("\n".join(survey()))}
    )
    result = await submit(home, form, {"file": (await answer.json())["file_id"]})
    assert result["step_id"] == "tests"


async def test_what_the_user_is_told(home, upload):
    await record_home(home)
    entry = await set_up(home)
    lines = [
        # The connection was lost during the test of the cellar.
        *survey(*range(315, 340, 5)),
        line(t=480, switch="off", name="all", check=True),
        '{"t": 60',
    ]
    with upload(lines):
        result = await submit(home, await start(home, entry), {"file": "a" * 32})
    assert result["description_placeholders"] == {
        "sum": "120",
        "always_on": "200",
        "checks": "all: 0 W ± 2 W (?) = 120 W",
        "without_result": "Cellar",
        "damaged": "1",
    }
    await submit(home, result, {"tests": []})
    assert not entry.subentries


@pytest.mark.parametrize(
    ("lines", "errors"),
    (
        (["hello"], {"file": "not_a_survey"}),
        (b"\xff\xfe", {"file": "not_a_survey"}),
        ([HEADER], {"base": "no_results"}),
    ),
)
async def test_files_that_do_not_help(home, upload, lines, errors):
    await record_home(home)
    entry = await set_up(home)
    with upload(lines):
        result = await submit(home, await start(home, entry), {"file": "a" * 32})
    assert result["errors"] == errors


async def test_needs_a_running_integration(home, upload):
    await record_home(home)
    entry = await set_up(home)
    await home.config_entries.async_unload(entry.entry_id)
    with upload(survey()):
        result = await submit(home, await start(home, entry), {"file": "a" * 32})
    assert result["reason"] == "not_loaded"
