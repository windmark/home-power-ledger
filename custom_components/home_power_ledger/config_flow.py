"""Settings: the house, and a subentry for each circuit that was tested."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timedelta
from types import MappingProxyType
from typing import Any

import voluptuous as vol
from homeassistant.components.file_upload import process_uploaded_file
from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.statistics import get_metadata
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentry,
    ConfigSubentryFlow,
    OptionsFlow,
    SubentryFlowResult,
)
from homeassistant.const import CONF_NAME, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.data_entry_flow import section
from homeassistant.helpers import selector as sel
from homeassistant.util import dt as dt_util

from .const import (
    CONF_ADVANCED,
    CONF_CIRCUIT_DEVICES,
    CONF_DAYS,
    CONF_DEVICES,
    CONF_ERROR,
    CONF_FROM_ENERGY,
    CONF_HOLD,
    CONF_HOUSE_ENERGY,
    CONF_HOUSE_POWER,
    CONF_IGNORED_DEVICES,
    CONF_MORE_DEVICES,
    CONF_PART_OF,
    CONF_PHASE,
    CONF_PHASE_CURRENT,
    CONF_PHASE_POWER,
    CONF_PHASES,
    CONF_TESTED,
    CONF_WATTS,
    DEFAULT_DAYS,
    DEFAULT_HOLD,
    DOMAIN,
    PHASES,
    SUBENTRY_CIRCUIT,
)
from .coordinator import LedgerCoordinator, circuits, hold_seconds
from .core.ledger import MIN_DAYS
from .core.survey import SurveyError, Tested, read_survey
from .core.switching import Problem, Result, shortest_wait
from .discovery import suggest

OFF = "switched_off"
ON = "switched_on"
FILE = "file"
TESTS = "tests"


def _sensors(device_class: str, multiple: bool = False) -> sel.EntitySelector:
    return sel.EntitySelector(
        sel.EntitySelectorConfig(
            filter=sel.EntityWithDeviceFilterSelectorConfig(
                domain=Platform.SENSOR, device_class=device_class
            ),
            multiple=multiple,
        )
    )


def _number(low: int, high: int, unit: str) -> vol.All:
    return vol.All(
        sel.NumberSelector(
            sel.NumberSelectorConfig(
                min=low,
                max=high,
                step=1,
                unit_of_measurement=unit,
                mode=sel.NumberSelectorMode.BOX,
            )
        ),
        vol.Coerce(int),
    )


HOUSE = vol.Schema(
    {
        vol.Required(CONF_HOUSE_ENERGY): _sensors("energy"),
        vol.Optional(CONF_HOUSE_POWER): _sensors("power"),
        vol.Required(CONF_PHASES): section(
            vol.Schema(
                {
                    vol.Optional(CONF_PHASE_POWER): _sensors("power", multiple=True),
                    vol.Optional(CONF_PHASE_CURRENT): _sensors(
                        "current", multiple=True
                    ),
                }
            ),
            {"collapsed": False},
        ),
        vol.Required(CONF_DEVICES): section(
            vol.Schema(
                {
                    vol.Required(CONF_FROM_ENERGY, default=True): sel.BooleanSelector(),
                    vol.Optional(CONF_MORE_DEVICES): _sensors("energy", multiple=True),
                    vol.Optional(CONF_IGNORED_DEVICES): _sensors(
                        "energy", multiple=True
                    ),
                }
            ),
            {"collapsed": True},
        ),
        vol.Required(CONF_ADVANCED): section(
            vol.Schema(
                {
                    vol.Required(CONF_DAYS, default=DEFAULT_DAYS): _number(
                        MIN_DAYS, 90, "days"
                    ),
                    vol.Required(CONF_HOLD, default=DEFAULT_HOLD): _number(
                        shortest_wait(), 600, "s"
                    ),
                }
            ),
            {"collapsed": True},
        ),
    }
)


async def _errors(hass: HomeAssistant, settings: Mapping[str, Any]) -> dict[str, str]:
    house = settings[CONF_HOUSE_ENERGY]
    known = await get_instance(hass).async_add_executor_job(
        lambda: get_metadata(hass, statistic_ids={house})
    )
    if house not in known or not known[house][1]["has_sum"]:
        return {CONF_HOUSE_ENERGY: "no_statistics"}
    # A field in a section cannot show an error of its own.
    if any(
        len(set(found)) != len(PHASES)
        for found in settings.get(CONF_PHASES, {}).values()
        if found
    ):
        return {"base": "three_phases"}
    return {}


class HomePowerLedgerConfigFlow(ConfigFlow, domain=DOMAIN):
    """One form, filled in as far as the sensors can be found."""

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors = {}
        if user_input is not None:
            errors = await _errors(self.hass, user_input)
            if not errors:
                return self.async_create_entry(
                    title="Home Power Ledger", data={}, options=user_input
                )
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                HOUSE, user_input or _in_sections(await suggest(self.hass))
            ),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:  # noqa: ARG004
        return LedgerOptionsFlow()

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls,
        config_entry: ConfigEntry,  # noqa: ARG003
    ) -> dict[str, type[ConfigSubentryFlow]]:
        return {SUBENTRY_CIRCUIT: CircuitFlow}


def _in_sections(found: Mapping[str, Any]) -> dict[str, Any]:
    phases = {k: found[k] for k in (CONF_PHASE_POWER, CONF_PHASE_CURRENT) if k in found}
    house = {k: found[k] for k in (CONF_HOUSE_ENERGY, CONF_HOUSE_POWER) if k in found}
    return {**house, CONF_PHASES: phases}


def _stored(result: Result, off: datetime) -> dict[str, Any]:
    """What is kept of a test."""
    local = off.astimezone(dt_util.get_default_time_zone())
    return {
        CONF_WATTS: round(result.watts, 1),
        CONF_ERROR: round(result.error, 1),
        CONF_PHASE: result.phase,
        CONF_TESTED: local.isoformat(timespec="seconds"),
    }


class LedgerOptionsFlow(OptionsFlow):
    """The settings, and tests that were recorded without Home Assistant."""

    def __init__(self) -> None:
        # The last good test of each circuit
        self._found: dict[str, tuple[Result, datetime]] = {}
        self._without_result: list[str] = []

    async def async_step_init(
        self, _user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return self.async_show_menu(step_id="init", menu_options=["settings", "survey"])

    async def async_step_survey(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors = {}
        if user_input is not None:
            try:
                tests = await self.hass.async_add_executor_job(
                    self._read, user_input[FILE]
                )
            except SurveyError, UnicodeDecodeError:
                errors[FILE] = "not_a_survey"
            else:
                self._found = {
                    t.circuit: (t.result, dt_util.utc_from_timestamp(t.off))
                    for t in tests
                    if isinstance(t.result, Result)
                }
                self._without_result = sorted(
                    {t.circuit for t in tests} - self._found.keys()
                )
                if self._found:
                    return await self.async_step_tests()
                errors["base"] = "no_results"
        return self.async_show_form(
            step_id="survey",
            data_schema=vol.Schema(
                {
                    vol.Required(FILE): sel.FileSelector(
                        sel.FileSelectorConfig(accept=".jsonl")
                    )
                }
            ),
            errors=errors,
        )

    def _read(self, file_id: str) -> list[Tested]:
        with process_uploaded_file(self.hass, file_id) as path:
            return read_survey(path.read_text(encoding="utf-8").splitlines())

    async def async_step_tests(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            for name in user_input[TESTS]:
                self._import(name, *self._found[name])
            return self.async_create_entry(data=dict(self.config_entry.options))
        options = [
            sel.SelectOptionDict(
                value=name,
                label=f"{name}: {r.watts:.0f} W ± {r.error:.0f} W, {r.phase or '?'}",
            )
            for name, (r, _) in self._found.items()
        ]
        return self.async_show_form(
            step_id="tests",
            data_schema=vol.Schema(
                {
                    vol.Required(TESTS, default=list(self._found)): sel.SelectSelector(
                        sel.SelectSelectorConfig(
                            options=options,
                            multiple=True,
                            mode=sel.SelectSelectorMode.LIST,
                        )
                    )
                }
            ),
            description_placeholders={
                "without_result": ", ".join(self._without_result) or "–"
            },
        )

    def _import(self, name: str, result: Result, off: datetime) -> None:
        """A circuit with the same name keeps its plugs, and gets the new result."""
        entry, entries = self.config_entry, self.hass.config_entries
        data = _stored(result, off)
        known = next((c for c in circuits(entry) if c.title == name), None)
        if known:
            entries.async_update_subentry(entry, known, data={**known.data, **data})
        else:
            entries.async_add_subentry(
                entry,
                ConfigSubentry(
                    data=MappingProxyType(data),
                    subentry_type=SUBENTRY_CIRCUIT,
                    title=name,
                    unique_id=None,
                ),
            )

    async def async_step_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors = {}
        if user_input is not None:
            errors = await _errors(self.hass, user_input)
            if not errors:
                return self.async_create_entry(data=user_input)
        return self.async_show_form(
            step_id="settings",
            data_schema=self.add_suggested_values_to_schema(
                HOUSE, user_input or self.config_entry.options
            ),
            errors=errors,
        )


class CircuitFlow(ConfigSubentryFlow):
    """Name it, switch it off, switch it on, and see what it draws.

    Each button is pressed at the moment of switching, so the time of the press
    is the time of the switch."""

    def __init__(self) -> None:
        self._circuit: dict[str, Any] = {}
        self._off: datetime | None = None
        self._on: datetime | None = None
        self._result: Result | None = None

    @property
    def _coordinator(self) -> LedgerCoordinator:
        coordinator: LedgerCoordinator = self._get_entry().runtime_data
        return coordinator

    @property
    def _hold(self) -> timedelta:
        return timedelta(seconds=hold_seconds(self._get_entry()))

    def _describe(self, since: datetime | None = None) -> dict[str, str]:
        """The texts of a step. since: when the state that has to last began"""
        until = dt_util.as_local((since or dt_util.utcnow()) + self._hold)
        return {
            "circuit": self._circuit[CONF_NAME],
            "seconds": str(int(self._hold.total_seconds())),
            "until": f"{until:%H:%M:%S}",
        }

    def _circuit_schema(self) -> vol.Schema:
        this = self.context.get("subentry_id")
        others = [
            sel.SelectOptionDict(value=c.subentry_id, label=c.title)
            for c in circuits(self._get_entry())
            # Two levels are enough: a circuit, and what is on it.
            if c.subentry_id != this and not c.data.get(CONF_PART_OF)
        ]
        fields: dict[vol.Marker, Any] = {vol.Required(CONF_NAME): sel.TextSelector()}
        if devices := self._coordinator.devices:
            fields[vol.Optional(CONF_CIRCUIT_DEVICES)] = sel.SelectSelector(
                sel.SelectSelectorConfig(
                    options=[
                        sel.SelectOptionDict(value=statistic, label=name)
                        for statistic, name in sorted(
                            devices.items(), key=lambda x: x[1].lower()
                        )
                    ],
                    multiple=True,
                    mode=sel.SelectSelectorMode.DROPDOWN,
                )
            )
        if others:
            fields[vol.Optional(CONF_PART_OF)] = sel.SelectSelector(
                sel.SelectSelectorConfig(
                    options=others, mode=sel.SelectSelectorMode.DROPDOWN
                )
            )
        return vol.Schema(fields)

    def _cannot_test(self) -> str | None:
        entry = self._get_entry()
        if entry.state is not ConfigEntryState.LOADED:
            return "not_loaded"
        return None if entry.options.get(CONF_HOUSE_POWER) else "no_power_sensor"

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        if reason := self._cannot_test():
            return self.async_abort(reason=reason)
        if user_input is None:
            return self.async_show_form(
                step_id="user", data_schema=self._circuit_schema()
            )
        self._circuit = user_input
        return await self.async_step_method()

    async def async_step_method(
        self, _user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        return self.async_show_menu(
            step_id="method",
            menu_options=["switch_off", "times"],
            description_placeholders=self._describe(),
        )

    async def async_step_reconfigure(
        self, _user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        if reason := self._cannot_test():
            return self.async_abort(reason=reason)
        circuit = self._get_reconfigure_subentry()
        self._circuit = {**circuit.data, CONF_NAME: circuit.title}
        return self.async_show_menu(
            step_id="reconfigure",
            menu_options=["switch_off", "times", "edit"],
            description_placeholders=self._describe(),
        )

    async def async_step_edit(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        if user_input is None:
            return self.async_show_form(
                step_id="edit",
                data_schema=self.add_suggested_values_to_schema(
                    self._circuit_schema(), self._circuit
                ),
            )
        kept = (CONF_WATTS, CONF_ERROR, CONF_PHASE, CONF_TESTED)
        return self._save({**{k: self._circuit[k] for k in kept}, **user_input})

    async def async_step_switch_off(
        self,
        user_input: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> SubentryFlowResult:
        if user_input is None:
            return self.async_show_form(
                step_id="switch_off",
                data_schema=vol.Schema({}),
                errors={"base": error} if error else {},
                description_placeholders=self._describe(),
            )
        self._off = dt_util.utcnow()
        return await self.async_step_switch_on()

    async def async_step_switch_on(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        assert self._off
        if user_input is None:
            return self.async_show_form(
                step_id="switch_on",
                data_schema=vol.Schema({}),
                description_placeholders=self._describe(self._off),
            )
        self._on = dt_util.utcnow()
        if (self._on - self._off).total_seconds() < shortest_wait():
            # It is on again, so waiting longer does not help.
            return await self.async_step_switch_off(error=Problem.TOO_SHORT)
        return await self.async_step_wait()

    async def async_step_wait(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        assert self._off
        assert self._on
        errors = {}
        if user_input is not None:
            result = await self._coordinator.async_measure(self._off, self._on)
            if isinstance(result, Result):
                return self._show(result)
            if result is not Problem.TOO_SHORT:
                return await self.async_step_switch_off(error=result)
            errors["base"] = "wait_longer"
        return self.async_show_form(
            step_id="wait",
            data_schema=vol.Schema({}),
            errors=errors,
            description_placeholders=self._describe(self._on),
        )

    async def async_step_times(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        errors = {}
        if user_input is not None:
            zone = dt_util.get_default_time_zone()
            self._off, self._on = (
                datetime.fromisoformat(user_input[key]).replace(tzinfo=zone)
                for key in (OFF, ON)
            )
            if self._on > dt_util.utcnow():
                errors["base"] = "in_the_future"
            else:
                result = await self._coordinator.async_measure(self._off, self._on)
                if isinstance(result, Result):
                    return self._show(result)
                errors["base"] = result
        schema = vol.Schema(
            {
                vol.Required(OFF): sel.DateTimeSelector(),
                vol.Required(ON): sel.DateTimeSelector(),
            }
        )
        return self.async_show_form(
            step_id="times",
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
            errors=errors,
            description_placeholders=self._describe(),
        )

    def _show(self, result: Result) -> SubentryFlowResult:
        self._result = result
        return self.async_show_form(
            step_id="result",
            data_schema=vol.Schema({}),
            description_placeholders={
                "circuit": self._circuit[CONF_NAME],
                "watts": f"{result.watts:.0f}",
                "error": f"{result.error:.0f}",
                "phase": result.phase or "?",
            },
        )

    async def async_step_result(
        self, _user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        assert self._result
        assert self._off
        return self._save(
            {
                **self._circuit,
                **_stored(self._result, self._off),
            }
        )

    def _save(self, circuit: dict[str, Any]) -> SubentryFlowResult:
        title = circuit.pop(CONF_NAME)
        if self.source == "user":
            return self.async_create_entry(title=title, data=circuit)
        return self.async_update_and_abort(
            self._get_entry(),
            self._get_reconfigure_subentry(),
            title=title,
            data=circuit,
        )
