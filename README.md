# Home Power Ledger

> **Disclaimer:** This project is vibe coded and just for fun.

A Home Assistant integration that finds out where your unmapped electricity goes, by phase and by circuit.

Smart plugs measure some devices. The rest of the house is one large unknown number, and often half of it never switches off. This integration keeps a ledger that always adds up:

```text
house = measured by plugs + found by tests + unmapped
```

- **How much is unmapped?** Each day, and as a share of everything.
- **What is always on?** For the house and for each phase, so you know where to look.
- **What does this circuit draw?** Switch it off and on again, and the integration measures it. It needs no extra hardware.

It never spreads the unmapped part over known devices. What is not explained stays visible.

## What you need

- Home Assistant 2026.9 or newer.
- An energy meter of the **whole house** with long-term statistics. With solar panels or a battery, take the consumption of the house, not the import from the grid.
- For the tests: the power of the whole house, updated every 10 seconds or faster.

Optional:

- Power of each phase, to see which phase has the always-on load. An EcoFlow PowerOcean does not give it over Modbus.
- Current of each phase, to see which phase a tested circuit is on.
- Smart plugs in the Energy dashboard.

It is made for one house, with an EcoFlow PowerOcean and [EF-PowerOcean-TcpModbus](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus). All sensors are settings, so others can work too.

## Install

[![Open your Home Assistant instance and open the repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=windmark&repository=home-power-ledger&category=integration)

Or in HACS, add `https://github.com/windmark/home-power-ledger` as a custom repository of the type Integration.

Download **Home Power Ledger** and restart Home Assistant.

### Setup

[![Open your Home Assistant instance and start setting up Home Power Ledger.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=home_power_ledger)

Or go to **Settings → Devices & services → Add integration** and select **Home Power Ledger**.

The form is filled in as far as the sensors can be found. Check them:

- **House.** Taken from the Energy dashboard, or else found by name.
- **Phases.** Three sensors that differ only in the phase. Only those of the integration that measures the house are taken, so that nothing comes from a second source. You can select others.
- **Metered devices.** All devices of the Energy dashboard. One that you add there later counts too. You can add others, or leave some out.
- **Calculation.** How many days count (14), and how long each step of a test lasts (90 seconds).

The first results are there at once, from the statistics that Home Assistant has already.

## Use

### Test a circuit or a device

Open the integration, select **Test a circuit or device** and give it a name. There are two ways:

- **Step by step.** Switch it off and press the button at the same moment. Wait 90 seconds, switch it on and press again. After another 90 seconds you see the watts, the error and the phase.
- **With times.** If you know when it was switched off and on, enter the times. This works for the last days, as long as Home Assistant keeps the detailed history.

So that the result is right:

- Test when little else switches. Late in the evening is best. If something else changes at the same time, there is no result, and you try again.
- Loads from about 10 W can be found at night.
- Select the plugs that are on the circuit. Their always-on load then does not count twice.
- To see what is behind a circuit, unplug its devices one by one, and select the circuit under **Part of**.

> [!WARNING]
> Use only the normal switches of the breakers. Do not open the cabinet, and leave the main switch and the breakers of the inverter alone. Shut down computers on the circuit first, and do not switch off anything that somebody depends on.

A circuit that powers Home Assistant or the network cannot be tested like this, because the readings stop. Use a laptop for it.

### Test circuits that power Home Assistant or the network

A script on a laptop reads the inverter directly, so Home Assistant and the network can be off. It is made for the EcoFlow PowerOcean Plus, needs Python 3.12 or newer, and only reads.

1. **Prepare.** Download this repository to the laptop. Run the laptop on its battery, and keep it awake. It needs a connection to the inverter that does not depend on the circuits that you test, for example a cable.
2. **Shut down Home Assistant.** It is not known if the inverter answers two readers at once.
3. **Start the script.** It first shows what the house draws now. If that number is right, the connection works.

   ```sh
   python3 scripts/record_survey.py --host <address of the inverter>
   ```

4. **Test.** Type the name of a circuit, and switch it off and on when the script asks. You see each result at once, and can repeat a test. An empty name ends the script.
5. **Import.** Start Home Assistant again. Open the settings of the integration, select **Import a survey** and give it the file. You choose which circuits to save. A circuit that has the same name already keeps its plugs and gets the new result.

If a circuit cuts the connection to the inverter, its test has no result. The others are not affected.

### Sensors

They change once a day, at 00:30, from the last 14 full days.

- **Unmapped energy:** what neither plugs nor tests explain, in kWh a day. Its attributes have the whole ledger.
- **Unmapped share:** the same, in % of what the house uses.
- **Always on without a plug:** what runs all the time and has no plug, in W.
- **Always on and unexplained:** what the tests leave of it.
- **Always on L1, L2 and L3:** what each phase draws all the time, with the plugs.
- **One sensor for each test:** what it drew. Its attributes have the error, the phase and the time of the test.
- **Status:** ready, or still collecting days.

### Automations and agents

- `home_power_ledger.get_results` returns the whole ledger as one answer, with each metered device and each test.
- `home_power_ledger.measure_switch` takes two times and returns the watts, the error and the phase. It saves nothing.

An agent can use both to look for the unmapped load. For example, it can measure what happened each time a television was switched off.

## How it works

The energy comes from the long-term statistics. The always-on load is what the house draws in the four quietest hours of each day, without the plugs. A test compares the power of the house just before and just after each of the two switches. [docs/design.md](docs/design.md) explains the method, what was tested and what did not work.

It only reads, and no data leaves your home. It switches nothing.

## Develop

See [AGENTS.md](AGENTS.md).
