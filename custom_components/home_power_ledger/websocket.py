"""What the page in the sidebar asks for."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from functools import wraps
from typing import Any

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, callback
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .core.catalogue import kinds_without_plug
from .core.devices import each_use, habit, runs_of_uses
from .core.patterns import Pattern
from .core.runs import Run
from .run_history import RunHistory

# How many days the page can show
DAYS = 14
LONGEST_NAME = 60
MOST_DEVICES = 60

type _Message = dict[str, Any]
type _Handler = Callable[[HomeAssistant, RunHistory, _Message], Awaitable[Any]]


def _command(schema: dict[Any, Any]) -> Callable[[_Handler], Any]:
    """A command that needs the history. None means that it did not work."""

    def decorate(handler: _Handler) -> Any:
        @websocket_api.websocket_command(schema)
        @websocket_api.async_response
        @wraps(handler)
        async def handle(
            hass: HomeAssistant,
            connection: websocket_api.ActiveConnection,
            message: _Message,
        ) -> None:
            runs = next(
                (
                    e.runtime_data.runs
                    for e in hass.config_entries.async_entries(DOMAIN)
                    if e.state is ConfigEntryState.LOADED and e.runtime_data.runs
                ),
                None,
            )
            if runs is None:
                connection.send_error(message["id"], "not_loaded", "Not running")
            elif (result := await handler(hass, runs, message)) is None:
                connection.send_error(message["id"], "not_found", "Not found")
            else:
                connection.send_result(message["id"], result)

        return handle

    return decorate


def _own_power(use: list[Run]) -> list[list[int]]:
    """What the device draws by itself: when, for how long, and how much."""
    power = []
    for run in use:
        after = run.start - use[0].start
        for step in run.steps:
            power.append([round(after), round(step.seconds), round(step.watts)])
            after += step.seconds
    return power


def _uses(pattern: Pattern) -> list[_Message]:
    oldest = dt_util.utcnow().timestamp() - DAYS * 86400
    return [
        {
            "start": round(use[0].start, 1),
            "seconds": round(use[-1].start + use[-1].seconds - use[0].start),
            "power": _own_power(use),
        }
        for use in runs_of_uses(pattern)
        if use[0].start >= oldest
    ]


def _overview(runs: RunHistory) -> _Message:
    days = max(runs.days, 1.0)
    zone = dt_util.get_default_time_zone()
    known = {p.known: p for p in runs.data or [] if p.known}
    asked = runs.questions()
    now = dt_util.utcnow().timestamp()
    devices = []
    for device in runs.devices.values():
        found: _Message = {
            "name": device.name,
            "listed": device.kind is not None,
            "later": device.later > now,
            "answered": bool(device.shapes or device.refused or device.later > now),
            "found": None,
            "question": None,
        }
        if pattern := known.get(device.name):
            found["found"] = {
                "habit": habit(pattern, days, zone),
                "kwh_per_day": round(runs.per_day(pattern.runs), 3),
                "uses": _uses(pattern),
            }
        if pattern := asked.get(device.name):
            found["question"] = {
                "start": pattern.runs[-1].start,
                "habit": habit(pattern, days, zone),
                "count": len(each_use(pattern)),
                "kwh_per_day": round(runs.per_day(pattern.runs), 3),
                "uses": _uses(pattern),
            }
        devices.append(found)
    named = sum(d["found"]["kwh_per_day"] for d in devices if d["found"])
    large = runs.per_day(runs.runs)
    return {
        "ready": runs.data is not None,
        "days": round(runs.days),
        "kinds": [k.name for k in kinds_without_plug(runs.metered_names)],
        "devices": devices,
        "large_loads": round(large, 2),
        "unknown": round(max(0.0, large - named), 2),
    }


@_command(
    {
        vol.Required("type"): f"{DOMAIN}/overview",
        vol.Optional("refresh", default=False): bool,
    }
)
async def _get_overview(_: HomeAssistant, runs: RunHistory, msg: _Message) -> Any:
    if msg["refresh"] and runs.data is not None:
        await runs.async_refresh()
    return _overview(runs)


@_command(
    {
        vol.Required("type"): f"{DOMAIN}/own",
        vol.Required("names"): vol.All(
            [vol.All(str, vol.Strip, vol.Length(min=1, max=LONGEST_NAME))],
            vol.Length(max=MOST_DEVICES),
        ),
    }
)
async def _own(_: HomeAssistant, runs: RunHistory, msg: _Message) -> Any:
    await runs.async_own(msg["names"])
    return _overview(runs)


@_command(
    {
        vol.Required("type"): f"{DOMAIN}/answer",
        vol.Required("name"): str,
        vol.Required("start"): vol.Coerce(float),
        vol.Required("answer"): vol.In(("yes", "no", "later")),
    }
)
async def _answer(_: HomeAssistant, runs: RunHistory, msg: _Message) -> Any:
    done = await runs.async_answer(msg["name"], msg["start"], msg["answer"])
    return _overview(runs) if done else None


@_command(
    {
        vol.Required("type"): f"{DOMAIN}/curve",
        vol.Required("start"): vol.Coerce(float),
        vol.Required("seconds"): vol.All(
            vol.Coerce(float), vol.Range(min=0, max=86400)
        ),
    }
)
async def _get_curve(_: HomeAssistant, runs: RunHistory, msg: _Message) -> Any:
    return await runs.async_curve(msg["start"], msg["seconds"])


@_command(
    {
        vol.Required("type"): f"{DOMAIN}/live",
        vol.Required("since"): vol.Coerce(float),
    }
)
async def _get_live(_: HomeAssistant, runs: RunHistory, msg: _Message) -> Any:
    # An hour is enough for a use, and keeps the question small.
    since = max(msg["since"], dt_util.utcnow().timestamp() - 3600)
    curve, found = await runs.async_live(dt_util.utc_from_timestamp(since))
    return {"curve": curve, "runs": [[r.start, round(r.seconds)] for r in found]}


@_command(
    {
        vol.Required("type"): f"{DOMAIN}/learn",
        vol.Required("name"): str,
        vol.Required("start"): vol.Coerce(float),
    }
)
async def _learn(_: HomeAssistant, runs: RunHistory, msg: _Message) -> Any:
    done = await runs.async_learn(msg["name"], msg["start"])
    return _overview(runs) if done else None


@_command(
    {
        vol.Required("type"): f"{DOMAIN}/move",
        vol.Required("start"): vol.Coerce(float),
        vol.Required("seconds"): vol.All(vol.Coerce(float), vol.Range(0, 86400)),
        vol.Required("source"): vol.Any(str, None),
        vol.Required("target"): vol.Any(str, None),
    }
)
async def _move(_: HomeAssistant, runs: RunHistory, msg: _Message) -> Any:
    done = await runs.async_move(
        msg["start"], msg["seconds"], msg["source"], msg["target"]
    )
    return _overview(runs) if done else None


@_command({vol.Required("type"): f"{DOMAIN}/reset", vol.Required("name"): str})
async def _reset(_: HomeAssistant, runs: RunHistory, msg: _Message) -> Any:
    return _overview(runs) if await runs.async_reset(msg["name"]) else None


@callback
def async_setup_websocket(hass: HomeAssistant) -> None:
    for command in (
        _get_overview,
        _own,
        _answer,
        _get_curve,
        _get_live,
        _learn,
        _move,
        _reset,
    ):
        websocket_api.async_register_command(hass, command)
