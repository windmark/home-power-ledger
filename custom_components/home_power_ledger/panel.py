"""The page in the sidebar."""

from __future__ import annotations

from pathlib import Path

from homeassistant.components.frontend import async_remove_panel
from homeassistant.components.http import StaticPathConfig
from homeassistant.components.panel_custom import async_register_panel
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.loader import async_get_integration

from .const import DOMAIN, PANEL_ELEMENT, PANEL_FILES, PANEL_URL


async def async_setup_files(hass: HomeAssistant) -> None:
    files = Path(__file__).parent / "frontend"
    await hass.http.async_register_static_paths(
        [StaticPathConfig(PANEL_FILES, str(files), cache_headers=True)]
    )


async def async_add_panel(hass: HomeAssistant, entry: ConfigEntry) -> None:
    # A new version has a new address, so that no old page stays in a cache.
    version = (await async_get_integration(hass, DOMAIN)).version
    await async_register_panel(
        hass,
        PANEL_URL,
        PANEL_ELEMENT,
        sidebar_title="Power Ledger",
        sidebar_icon="mdi:home-lightning-bolt-outline",
        module_url=f"{PANEL_FILES}/panel.js?v={version}",
    )

    @callback
    def remove() -> None:
        async_remove_panel(hass, PANEL_URL)

    entry.async_on_unload(remove)
