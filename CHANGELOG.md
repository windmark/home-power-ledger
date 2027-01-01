# Changelog

## Unreleased

## [0.8.0] - 2027-01-01

### Changed

- The blue part of the graph follows the readings, so a pause in a use is seen. It was the average of the whole use.
- Another match for a known device is asked about only if its watts are within 10 %, not 15 %.

## [0.7.0] - 2026-12-31

### Added

- Correct a single use: tap its dot, and say which device it was. The energy moves too, and it can be undone.
- Forget all answers about a device, and be asked again.

## [0.6.0] - 2026-12-31

### Changed

- The graph of a use shows what the device takes by itself, and everything else as a line. Two uses of the same device now look the same, also while something else is on.
- Short bursts right after each other count as one use.

### Fixed

- A kettle that heats to a low temperature in short bursts is now asked about too.

## [0.5.0] - 2026-12-31

### Added

- A page in the sidebar that finds your devices: tell it what you own, answer one question for each device, and see the last uses and their power.
- "I am using it now" learns any device from a use, also one that is in no list or changes its socket.
- The energy of each found device for the Energy dashboard, in the hours in which it ran, with up to 14 days before you confirmed it.
- A sensor for each found device: its energy today, when it was last used, and how often today.

### Changed

- Each device exists once, so a kettle is not suggested on two phases. Only a hob can have several matches.
- Devices with a plug are not suggested any more.
- The page replaces **Name a large load** in the settings. The sensor **Large loads to name** is now **Questions about devices**.
- New runs are looked for every 15 minutes, not once a day.

## [0.4.2] - 2026-12-31

### Fixed

- Two devices with a plug that switched soon after each other could still cause a long run that was not there.

## [0.4.1] - 2026-12-31

### Fixed

- A plug that reports late could cause long runs that were not there, up to 12 kWh in one test.
- A plug or a house sensor that is gone for a moment no longer ends or invents a run.

## [0.4.0] - 2026-12-31

### Added

- Large loads without a plug: the integration finds runs that look alike, suggests what they could be, and lets you name them.
- A sensor that shows how many large loads have no name yet.
- `get_results` returns the patterns with reasons and an explanation for language models, and on request each single run.

## [0.3.0] - 2026-12-31

### Added

- The survey goes on after a crash or on another evening, with the same file. It keeps all values of the inverter, notes and the RCD of each circuit.
- `check` tests several circuits at once and shows if they add up.
- The survey warns if the inverter is active, waits for a quiet house, and shows if readings stop or stand still.
- The import asks which plugs were on a circuit, shows if the tests fit the always-on load, and does not select results that are older than the saved ones.
- **Always on** can be turned off for a test, and its power and phase can be corrected.
- Circuits show what is not found yet, and "Always on and unexplained" lists them, the largest first.
- `measure_switch` works with the moment of switching off alone.

### Changed

- A circuit that comes back different keeps what it drew before, and is marked as not confirmed. Before, it had no result, and a repeat could save a wrong one.
- The survey ends with `end`, not with an empty name. Surveys of version 0.2.0 cannot be imported.

### Fixed

- A plug that is new, or on a device of a tested circuit, was not taken off the circuit.
- Metered devices had the names of their sensors after a restart.
- A house counter that starts again gave negative energy.
- A device could not be changed after its circuit was removed.

## [0.2.0] - 2026-12-31

### Added

- A script for a laptop that tests circuits while Home Assistant and the network are off, and the import of its file.

## [0.1.0] - 2026-12-31

### Added

- The ledger: what the house uses each day, what the plugs measure, what tests found, and what is still unmapped.
- The load that is always on, for the house and for each phase.
- A guided test: switch a circuit or a device off and on, and see what it draws and on which phase it is. It also works afterwards, with the times.
- The setup finds the sensors of the house and the phases, and takes the metered devices from the Energy dashboard.
- Actions to read all results and to measure a switch from the history, for example for an agent.
