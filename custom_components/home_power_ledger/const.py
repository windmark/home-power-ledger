"""Names of the settings, and their defaults."""

from __future__ import annotations

DOMAIN = "home_power_ledger"

# The house
CONF_HOUSE_ENERGY = "house_energy"
CONF_HOUSE_POWER = "house_power"
# The metered devices
CONF_DEVICES = "devices"
CONF_FROM_ENERGY = "from_energy_dashboard"
CONF_MORE_DEVICES = "more_devices"
CONF_IGNORED_DEVICES = "ignored_devices"
# The phases, in order
CONF_PHASES = "phases"
CONF_PHASE_POWER = "phase_power"
CONF_PHASE_CURRENT = "phase_current"
PHASES = ("L1", "L2", "L3")
# How it calculates
CONF_ADVANCED = "advanced"
CONF_DAYS = "days"
CONF_HOLD = "hold"

DEFAULT_DAYS = 14
DEFAULT_HOLD = 90

SUBENTRY_CIRCUIT = "circuit"
CONF_CIRCUIT_DEVICES = "metered_devices"
CONF_PART_OF = "part_of"
CONF_WATTS = "watts"
CONF_ERROR = "error"
CONF_PHASE = "phase"
CONF_TESTED = "tested"
CONF_CONFIRMED = "confirmed"
CONF_AFTER = "after"
CONF_ALWAYS_ON = "always_on"
# From a survey
CONF_GROUP = "group"
CONF_NOTE = "note"

PANEL_URL = "power-ledger"
PANEL_ELEMENT = "home-power-ledger-panel"
PANEL_FILES = "/home_power_ledger_files"
