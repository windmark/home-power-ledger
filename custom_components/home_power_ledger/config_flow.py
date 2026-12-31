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
    CONF_AFTER,
    CONF_ALWAYS_ON,
    CONF_CIRCUIT_DEVICES,
    CONF_CONFIRMED,
    CONF_DAYS,
    CONF_DEVICES,
    CONF_ERROR,
    CONF_FROM_ENERGY,
    CONF_GROUP,
    CONF_HOLD,
    CONF_HOUSE_ENERGY,
    CONF_HOUSE_POWER,
    CONF_IGNORED_DEVICES,
    CONF_MORE_DEVICES,
    CONF_NOTE,
    CONF_PART_OF,
    CONF_PHASE,
    CONF_PHASE_CURRENT,
    CONF_PHASE_POWER,
    CONF_PHASES,
    CONF_SHAPES,
    CONF_TESTED,
    CONF_WATTS,
    DEFAULT_DAYS,
    DEFAULT_HOLD,
    DOMAIN,
    PHASES,
    SUBENTRY_CIRCUIT,
    SUBENTRY_PATTERN,
)
from .coordinator import LedgerCoordinator, circuits, hold_seconds
from .core.ledger import MIN_DAYS, TOO_MUCH_W
from .core.patterns import Pattern, hours
from .core.survey import Survey, SurveyError, Tested, read_survey
from .core.switching import Problem, Result, shortest_wait
from .discovery import suggest
from .run_history import (
    LAST_RUNS,
    RunHistory,
    named_patterns,
    shapes_as_dicts,
    summary,
)

OFF = "switched_off"
ON = "switched_on"
FILE = "file"
TESTS = "tests"
PATTERN = "pattern"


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
        return {SUBENTRY_CIRCUIT: CircuitFlow, SUBENTRY_PATTERN: PatternFlow}


def _in_sections(found: Mapping[str, Any]) -> dict[str, Any]:
    phases = {k: found[k] for k in (CONF_PHASE_POWER, CONF_PHASE_CURRENT) if k in found}
    house = {k: found[k] for k in (CONF_HOUSE_ENERGY, CONF_HOUSE_POWER) if k in found}
    return {**house, CONF_PHASES: phases}


def _local(timestamp: float) -> str:
    time = datetime.fromtimestamp(timestamp, dt_util.get_default_time_zone())
    return time.isoformat(timespec="seconds")


def _stored(result: Result, off: datetime) -> dict[str, Any]:
    """What is kept of a test."""
    return {
        CONF_WATTS: round(result.watts, 1),
        CONF_ERROR: round(result.error, 1),
        CONF_PHASE: result.phase,
        CONF_TESTED: _local(off.timestamp()),
        CONF_CONFIRMED: result.confirmed,
        CONF_AFTER: None if result.after is None else round(result.after, 1),
    }


def _label(name: str, result: Result) -> str:
    """An arrow shows a circuit that came back different."""
    after = "" if result.after is None else f" → {result.after:.0f} W"
    doubt = "" if result.confirmed else " (?)"
    text = f"{name}: {result.watts:.0f} W ± {result.error:.0f} W{after}{doubt}"
    return f"{text}, {result.phase}" if result.phase else text


class LedgerOptionsFlow(OptionsFlow):
    """The settings, and tests that were recorded without Home Assistant."""

    def __init__(self) -> None:
        self._survey = Survey([])
        # The circuits that have a result
        self._found: dict[str, tuple[Tested, Result]] = {}
        self._chosen: list[str] = []

    async def async_step_init(
        self, _user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return self.async_show_menu(step_id="init", menu_options=["settings", "survey"])

    async def async_step_survey(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors = {}
        if user_input is not None:
            if self.config_entry.state is not ConfigEntryState.LOADED:
                return self.async_abort(reason="not_loaded")
            try:
                self._survey = await self.hass.async_add_executor_job(
                    self._read, user_input[FILE]
                )
            except SurveyError:
                errors[FILE] = "not_a_survey"
            else:
                self._found = {
                    t.name: (t, result)
                    for t in self._survey.circuits
                    if isinstance(result := t.result, Result)
                }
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

    def _read(self, file_id: str) -> Survey:
        with process_uploaded_file(self.hass, file_id) as path:
            return read_survey(
                path.read_text(encoding="utf-8", errors="replace").splitlines()
            )

    def _saved(self, tested: Tested) -> ConfigSubentry | None:
        """The circuit with this name, or with this test if it has a new name."""
        known = circuits(self.config_entry)
        times = {_local(time) for time in tested.times}
        return next((c for c in known if c.title == tested.name), None) or next(
            (c for c in known if c.data.get(CONF_TESTED) in times), None
        )

    async def async_step_tests(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            self._chosen = user_input[TESTS]
            return await self.async_step_plugs()
        ledger = self.config_entry.runtime_data.data
        ranked = sorted(self._found.items(), key=lambda x: x[1][1].watts, reverse=True)
        newer = [
            name
            for name, (tested, _) in ranked
            if not (saved := self._saved(tested))
            or saved.data[CONF_TESTED] < _local(tested.times[-1])
        ]
        checks = [
            f"{_label(c.name, c.result)} = {total:.0f} W"
            for c in self._survey.checks
            if isinstance(c.result, Result)
            and (total := self._survey.sum_for(c)) is not None
        ]
        missing = [c.name for c in self._survey.circuits if c.name not in self._found]
        return self.async_show_form(
            step_id="tests",
            data_schema=vol.Schema(
                {
                    vol.Required(TESTS, default=newer): sel.SelectSelector(
                        sel.SelectSelectorConfig(
                            options=[
                                sel.SelectOptionDict(value=name, label=_label(name, r))
                                for name, (_, r) in ranked
                            ],
                            multiple=True,
                            mode=sel.SelectSelectorMode.LIST,
                        )
                    )
                }
            ),
            description_placeholders={
                "sum": f"{sum(r.watts for _, r in self._found.values()):.0f}",
                "always_on": "?"
                if ledger.always_on is None
                else f"{ledger.always_on:.0f}",
                "checks": "; ".join(checks) or "–",
                "without_result": ", ".join(missing) or "–",
                "damaged": str(self._survey.damaged),
            },
        )

    async def async_step_plugs(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Which plugs with an always-on load were in the tests."""
        coordinator: LedgerCoordinator = self.config_entry.runtime_data
        always_on = coordinator.data.devices_always_on
        names = coordinator.devices
        # The name of a plug is the name of its field.
        plugs = {
            f"{name if list(names.values()).count(name) == 1 else s}"
            f" ({always_on[s]:.0f} W)": s
            for s, name in names.items()
            if always_on.get(s, 0.0) >= 1
        }
        if user_input is None and plugs and self._chosen:
            on = {
                field: name
                for field, statistic in plugs.items()
                for name in self._chosen
                if (saved := self._saved(self._found[name][0]))
                and statistic in saved.data.get(CONF_CIRCUIT_DEVICES, ())
            }
            choice = sel.SelectSelector(
                sel.SelectSelectorConfig(
                    options=self._chosen, mode=sel.SelectSelectorMode.DROPDOWN
                )
            )
            schema = vol.Schema({vol.Optional(field): choice for field in plugs})
            return self.async_show_form(
                step_id="plugs",
                data_schema=self.add_suggested_values_to_schema(schema, on),
            )
        # The first change starts a reload, so the ledger is read before it.
        always_on_load = coordinator.data.always_on
        for name in self._chosen:
            chosen = user_input or {}
            on_it = [s for f, s in plugs.items() if chosen.get(f) == name]
            self._import(name, on_it, set(plugs.values()), always_on_load)
        return self.async_create_entry(data=dict(self.config_entry.options))

    def _import(
        self,
        name: str,
        plugs: list[str],
        asked: set[str],
        always_on_load: float | None,
    ) -> None:
        entry, entries = self.config_entry, self.hass.config_entries
        tested, result = self._found[name]
        data = {
            **_stored(result, dt_util.utc_from_timestamp(tested.times[-1])),
            CONF_CIRCUIT_DEVICES: plugs,
            CONF_GROUP: tested.group,
            CONF_NOTE: tested.note,
            # More than all of the always-on load cannot be always on.
            CONF_ALWAYS_ON: always_on_load is None
            or result.watts <= always_on_load + TOO_MUCH_W,
        }
        if known := self._saved(tested):
            # What the user has set, and the survey does not know, stays.
            old = known.data
            data[CONF_CIRCUIT_DEVICES] += [
                plug for plug in old.get(CONF_CIRCUIT_DEVICES, ()) if plug not in asked
            ]
            data[CONF_ALWAYS_ON] = old.get(CONF_ALWAYS_ON, data[CONF_ALWAYS_ON])
            for key in (CONF_PHASE, CONF_GROUP, CONF_NOTE):
                data[key] = data[key] or old.get(key)
            entries.async_update_subentry(entry, known, data={**old, **data})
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
        fields[vol.Required(CONF_ALWAYS_ON, default=True)] = sel.BooleanSelector()
        return vol.Schema(fields)

    def _edit_schema(self) -> vol.Schema:
        """The result can be corrected too, by somebody who knows better."""
        return self._circuit_schema().extend(
            {
                vol.Required(CONF_WATTS): sel.NumberSelector(
                    sel.NumberSelectorConfig(
                        min=0,
                        max=30000,
                        step="any",
                        unit_of_measurement="W",
                        mode=sel.NumberSelectorMode.BOX,
                    )
                ),
                vol.Optional(CONF_PHASE): sel.SelectSelector(
                    sel.SelectSelectorConfig(
                        options=list(PHASES), mode=sel.SelectSelectorMode.DROPDOWN
                    )
                ),
            }
        )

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
        known = {c.subentry_id for c in circuits(self._get_entry())}
        if self._circuit.get(CONF_PART_OF) not in known:
            # The circuit that it was on is gone.
            self._circuit.pop(CONF_PART_OF, None)
        if user_input is None:
            return self.async_show_form(
                step_id="edit",
                data_schema=self.add_suggested_values_to_schema(
                    self._edit_schema(), self._circuit
                ),
            )
        # A field that was emptied is not in the input.
        fields = (CONF_CIRCUIT_DEVICES, CONF_PART_OF)
        kept = {k: v for k, v in self._circuit.items() if k not in fields}
        return self._save({**kept, CONF_PHASE: None, **user_input})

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
            # Both save it. The other one tells what to think of.
            step_id="result" if result.confirmed else "not_confirmed",
            data_schema=vol.Schema({}),
            description_placeholders={
                "circuit": self._circuit[CONF_NAME],
                "watts": f"{result.watts:.0f}",
                "error": f"{result.error:.0f}",
                "phase": result.phase or "?",
                "after": "?" if result.after is None else f"{result.after:.0f}",
            },
        )

    async def async_step_not_confirmed(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        return await self.async_step_result(user_input)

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


class PatternFlow(ConfigSubentryFlow):
    """Pick a pattern of large loads, and say what it is."""

    def __init__(self) -> None:
        self._found: list[Pattern] = []
        self._pattern: Pattern | None = None

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        entry = self._get_entry()
        if entry.state is not ConfigEntryState.LOADED:
            return self.async_abort(reason="not_loaded")
        runs: RunHistory | None = entry.runtime_data.runs
        if not runs:
            return self.async_abort(reason="no_power_sensor")
        if user_input is not None:
            self._pattern = self._found[int(user_input[PATTERN])]
            return await self.async_step_name()
        if runs.data is None:
            return self.async_abort(reason="not_ready")
        # So that what ran just now is there too.
        await runs.async_refresh()
        self._found = [p for p in runs.data or [] if not p.known]
        if not self._found:
            return self.async_abort(reason="no_patterns")
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(PATTERN): sel.SelectSelector(
                        sel.SelectSelectorConfig(
                            options=[
                                sel.SelectOptionDict(
                                    value=str(i), label=self._label(runs, p)
                                )
                                for i, p in enumerate(self._found)
                            ],
                            mode=sel.SelectSelectorMode.LIST,
                        )
                    )
                }
            ),
            description_placeholders={"days": f"{runs.days:.0f}"},
        )

    @staticmethod
    def _label(runs: RunHistory, pattern: Pattern) -> str:
        kinds = [s.kind for s in runs.suggestions(pattern)]
        maybe = f" – {', '.join(kinds)}?" if kinds else ""
        return f"{summary(pattern)}, {len(pattern.runs)} times{maybe}"

    async def async_step_name(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        assert self._pattern
        pattern = self._pattern
        entry = self._get_entry()
        if user_input is not None:
            return self._save(user_input[CONF_NAME].strip(), pattern)
        runs: RunHistory = entry.runtime_data.runs
        found = runs.suggestions(pattern)
        names = list(
            dict.fromkeys(
                [s.kind for s in found] + [n.title for n in named_patterns(entry)]
            )
        )
        zone = dt_util.get_default_time_zone()
        often = sorted(hours(pattern, zone).items(), key=lambda x: x[1], reverse=True)[
            :3
        ]
        return self.async_show_form(
            step_id="name",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_NAME): sel.SelectSelector(
                        sel.SelectSelectorConfig(
                            options=names,
                            custom_value=True,
                            mode=sel.SelectSelectorMode.DROPDOWN,
                        )
                    )
                }
            ),
            description_placeholders={
                "summary": summary(pattern),
                "runs": str(len(pattern.runs)),
                "energy": f"{runs.per_day(pattern.runs):.2f}",
                "hours": ", ".join(f"{h}:00–{h + 1}:00" for h, _ in sorted(often)),
                "last": ", ".join(
                    f"{datetime.fromtimestamp(r.start, zone):%d.%m. %H:%M}"
                    for r in pattern.runs[-LAST_RUNS:]
                ),
                "suggestions": "\n".join(
                    f"- **{s.kind}**"
                    + (f" (does not fit: {', '.join(s.doubts)})" if s.doubts else "")
                    for s in found
                )
                or "–",
            },
        )

    def _save(self, name: str, pattern: Pattern) -> SubentryFlowResult:
        entry = self._get_entry()
        shapes = shapes_as_dicts(pattern.shapes)
        same = next((n for n in named_patterns(entry) if n.title == name), None)
        if not same:
            return self.async_create_entry(
                title=name, data={CONF_SHAPES: shapes, CONF_PHASE: pattern.phase}
            )
        # One device can have several patterns.
        phase = same.data[CONF_PHASE]
        self.hass.config_entries.async_update_subentry(
            entry,
            same,
            data={
                CONF_SHAPES: [*same.data[CONF_SHAPES], *shapes],
                CONF_PHASE: phase if phase == pattern.phase else None,
            },
        )
        return self.async_abort(reason="added")

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        named = self._get_reconfigure_subentry()
        if user_input is not None:
            return self.async_update_and_abort(
                self._get_entry(), named, title=user_input[CONF_NAME]
            )
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=vol.Schema(
                {vol.Required(CONF_NAME, default=named.title): sel.TextSelector()}
            ),
        )
