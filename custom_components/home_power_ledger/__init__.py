"""Home Power Ledger: where the electricity of the home goes."""

from __future__ import annotations

from datetime import datetime

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.event import async_track_time_change
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.typing import ConfigType

from .const import CONF_HOUSE_POWER, DOMAIN
from .coordinator import LedgerConfigEntry, LedgerCoordinator
from .device_energy import DeviceEnergy
from .panel import async_add_panel, async_setup_files
from .run_history import RunHistory, device_store, run_store
from .services import async_setup_services
from .websocket import async_setup_websocket

PLATFORMS = (Platform.SENSOR,)
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, _config: ConfigType) -> bool:
    async_setup_services(hass)
    async_setup_websocket(hass)
    await async_setup_files(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: LedgerConfigEntry) -> bool:
    coordinator = LedgerCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    if entry.options.get(CONF_HOUSE_POWER):
        runs = coordinator.runs = RunHistory(hass, entry, coordinator)

        await runs.async_load_devices()

        async def find_runs(hass: HomeAssistant) -> None:
            # The first time, it reads two weeks. Nothing has to wait for that.
            entry.async_create_background_task(
                hass, runs.async_refresh(), f"{DOMAIN} runs"
            )

        # The units of the sensors are known when their integrations have started.
        entry.async_on_unload(async_at_started(hass, find_runs))

        async def find_new_runs(_now: datetime) -> None:
            if runs.data is not None:
                await runs.async_refresh()

        # Soon after each full hour too, for the statistics of that hour
        entry.async_on_unload(
            async_track_time_change(
                hass, find_new_runs, minute=[3, 18, 33, 48], second=0
            )
        )
        await async_add_panel(hass, entry)
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    # When the statistics of the last hour of the day are there.
    entry.async_on_unload(
        async_track_time_change(
            hass, coordinator.async_scheduled_refresh, hour=0, minute=30, second=0
        )
    )
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def _async_reload(hass: HomeAssistant, entry: LedgerConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: LedgerConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: LedgerConfigEntry) -> None:
    await run_store(hass, entry).async_remove()
    stored = await device_store(hass, entry).async_load() or {}
    DeviceEnergy(hass).forget([d["name"] for d in stored.get("devices", [])])
    await device_store(hass, entry).async_remove()
