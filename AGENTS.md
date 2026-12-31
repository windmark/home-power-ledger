# AGENTS.md

Rules and a project map for coding agents and human contributors. Read this file before you change code.

## Project

Home Power Ledger is a Home Assistant integration. It shows which part of the electricity of a home is measured, tested or unmapped. [docs/design.md](docs/design.md) explains the method, what was tried before and what comes next.

It is made for one house. Do not add support for hardware that nobody has asked for, but never put a sensor, a device or a number of that house in the code: discovery suggests it, and a setting holds it.

One exception: `scripts/record_survey.py` knows how to read the inverter, because no integration runs at that time. Those values stay in the section that is named after EF-PowerOcean-TcpModbus. The script needs only Python 3.12 and its standard library, and so does `core/`.

## Commands

You need [uv](https://docs.astral.sh/uv/) and Node.js.

- Install: `uv venv --python 3.14 && uv pip install -r requirements-development.txt`
- Test: `uv run --no-project pytest -n auto`
- Types: `uv run --no-project mypy`
- Lint: `uv run --no-project pre-commit run --all-files`

CI runs the same checks, HACS validation and hassfest.

## Project map

In `custom_components/home_power_ledger/`:

- `core/`: the method. Plain Python with no Home Assistant import
  - `ledger.py`: the ledger and the always-on load, from hourly values
  - `switching.py`: what a circuit draws, from switching it off and on
  - `runs.py`: finds the runs of large loads, with their steps
  - `patterns.py`: groups runs that look alike
  - `catalogue.py`: what common devices look like
  - `devices.py`: which pattern belongs to which device of the user, and what to ask
  - `energy.py`: the energy of runs in each hour
  - `survey.py`: reads a file that the script for the laptop wrote
- `discovery.py`: finds the sensors for the setup, and the metered devices
- `coordinator.py`: reads the recorder, and makes the ledger and the report
- `run_history.py`: reads the recorder for runs, keeps them and the devices, and reports the patterns
- `device_energy.py`: writes the energy of devices to the statistics
- `panel.py`, `websocket.py`: the page in the sidebar, and what it asks for
- `frontend/panel.js`: the page. Plain JavaScript without a build, and without anything from the internet
- `config_flow.py`: the settings, the import of a survey, and the guided test as a subentry flow
- `sensor.py`, `services.py`, `diagnostics.py`: the results
- `translations/en.json`: all texts of the integration

In `scripts/`:

- `record_survey.py`: tests circuits from a laptop while Home Assistant is off
- `release.mjs`: makes a release in CI

In `tests/`:

- `home.py`, `kitchen.py`: a made-up home with a known answer
- `core/`: the method, without Home Assistant
- `test_large_loads.py`: the patterns, from the recorder to an answer on the page
- `test_circuit_test.py`: the guided test, as the user sees it
- `test_record_survey.py`: the script for the laptop, against a pretended inverter and in a real terminal
- `test_repository.py`: rules of this file that a test can check

## Rules

1. The ledger always adds up. Never hide the unmapped part, and never spread it over known devices.
2. Do not store what can be calculated. Only the result of a test, the runs of large loads and what the user said about them are stored, because the recorder deletes the readings behind them. A survey file keeps all readings.
3. No result is better than a wrong one. A test with a disturbance gives none, or is marked as not confirmed.
4. The integration only reads. It must not switch anything.
5. Watts come from the power sensor of the house. The current of a phase only tells which phase it is.
6. If you change the method, add a test with the made-up home and update `docs/design.md`.
7. Never commit data or entity names from a real home.
8. Write docs and texts in plain English: short sentences, active voice, one idea for each sentence.
9. Note user-facing changes under `Unreleased` in `CHANGELOG.md`.

## Releases

`main` is protected, so a release is prepared in a pull request:

1. For a minor version, do nothing here. For a patch or major version, set `version` in `manifest.json`.
2. Run `git fetch --tags`, because the script needs all released versions. Then run `node scripts/release.mjs`. It sets the version and moves the notes in `CHANGELOG.md` below it.
3. Commit both files. `RELEASE_NOTES.md` is not committed.

After the merge and the checks, CI tags this version and publishes it. A merge that changes `custom_components/` without these steps cannot be released.
