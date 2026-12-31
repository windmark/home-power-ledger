"""Importing the file from the laptop."""

from __future__ import annotations

import io
from contextlib import contextmanager
from unittest.mock import patch

import pytest
from homeassistant.data_entry_flow import FlowResultType

from tests.conftest import FREEZER, OPTIONS, record_home, set_up
from tests.core.test_survey import HEADER, survey

FLOW = "custom_components.home_power_ledger.config_flow"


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


async def test_adds_new_circuits_and_updates_known_ones(home, upload):
    await record_home(home)
    entry = await set_up(
        home,
        subentries=[("Cellar", {"watts": 90.0, "metered_devices": [FREEZER]})],
    )
    with upload(survey()):
        result = await submit(home, await start(home, entry), {"file": "a" * 32})
    assert result["step_id"] == "tests"
    result = await submit(home, result, {"tests": ["Office", "Cellar"]})
    await home.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options == OPTIONS
    found = {s.title: s.data for s in entry.subentries.values()}
    assert found["Office"]["watts"] == pytest.approx(120)
    assert found["Office"]["phase"] == "L2"
    assert found["Cellar"]["watts"] == pytest.approx(40)
    assert found["Cellar"]["metered_devices"] == [FREEZER]
    assert float(home.states.get("sensor.home_power_ledger_office").state) == 120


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


async def test_only_what_was_chosen_and_has_a_result(home, upload):
    await record_home(home)
    entry = await set_up(home)
    # The connection was lost during the test of the cellar.
    with upload(survey(*range(300, 340, 5))):
        result = await submit(home, await start(home, entry), {"file": "a" * 32})
    assert result["description_placeholders"]["without_result"] == "Cellar"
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
