"""Actions: read the results, and measure something from the history."""

from __future__ import annotations

import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.json import json_dumps
from homeassistant.util import dt as dt_util
from homeassistant.util.json import JsonObjectType, json_loads_object

from .const import CONF_HOUSE_POWER, DOMAIN
from .coordinator import LedgerCoordinator, report
from .core.switching import Problem
from .run_history import patterns_report

ATTR_ALL_RUNS = "all_runs"
ATTR_OFF = "switched_off"
ATTR_ON = "switched_on"


def _coordinator(hass: HomeAssistant) -> LedgerCoordinator:
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.state is ConfigEntryState.LOADED:
            coordinator: LedgerCoordinator = entry.runtime_data
            return coordinator
    raise _error("not_loaded")


def _error(key: str) -> ServiceValidationError:
    return ServiceValidationError(translation_domain=DOMAIN, translation_key=key)


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    async def get_results(call: ServiceCall) -> ServiceResponse:
        coordinator = _coordinator(hass)
        found = report(coordinator)
        if coordinator.runs:
            await coordinator.runs.async_refresh()
            found["large_loads"] = patterns_report(
                coordinator.runs, call.data[ATTR_ALL_RUNS]
            )
        result: JsonObjectType = json_loads_object(json_dumps(found))
        return result

    async def measure_switch(call: ServiceCall) -> ServiceResponse:
        coordinator = _coordinator(hass)
        if not coordinator.config_entry.options.get(CONF_HOUSE_POWER):
            raise _error("no_power_sensor")
        off = dt_util.as_utc(call.data[ATTR_OFF])
        on = dt_util.as_utc(call.data[ATTR_ON]) if ATTR_ON in call.data else None
        if (on or off) > dt_util.utcnow():
            raise _error("in_the_future")
        result = await coordinator.async_measure(off, on)
        if isinstance(result, Problem):
            raise _error(result)
        return {
            "watts": round(result.watts, 1),
            "error": round(result.error, 1),
            "phase": result.phase,
            "confirmed": result.confirmed,
            "after": None if result.after is None else round(result.after, 1),
        }

    hass.services.async_register(
        DOMAIN,
        "get_results",
        get_results,
        schema=vol.Schema({vol.Optional(ATTR_ALL_RUNS, default=False): cv.boolean}),
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        "measure_switch",
        measure_switch,
        schema=vol.Schema(
            {vol.Required(ATTR_OFF): cv.datetime, vol.Optional(ATTR_ON): cv.datetime}
        ),
        supports_response=SupportsResponse.ONLY,
    )
