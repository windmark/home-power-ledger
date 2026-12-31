"""The settings and the results, to find out why a number looks wrong."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant

from .coordinator import LedgerConfigEntry, report
from .run_history import patterns_report


async def async_get_config_entry_diagnostics(
    _hass: HomeAssistant, entry: LedgerConfigEntry
) -> dict[str, Any]:
    runs = entry.runtime_data.runs
    return {
        "options": dict(entry.options),
        "report": report(entry.runtime_data),
        "large_loads": patterns_report(runs, with_runs=True) if runs else None,
    }
