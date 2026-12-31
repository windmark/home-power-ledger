# Home Power Ledger

> **Disclaimer:** This project is vibe coded and just for fun.

A Home Assistant integration that finds out where your unmapped electricity goes, by phase and by circuit.

Smart plugs measure some devices. The rest of the house is one large unknown number, and often half of it never switches off. This integration keeps a ledger that always adds up:

```text
house = measured by plugs + found by tests + unmapped
```

- **How much is unmapped?** Each day, and as a share of everything.
- **What is always on?** For the house and for each phase, so you know where to look.
- **What are the large loads?** It finds what comes back again and again, such as a kettle or an oven, and asks if it is yours.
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

- Test when little else switches. After 23:00 is best. If something else changes at the same time, there is no result, and you try again.
- Loads from about 5 W can be found at night. The phase needs more, often 60 W. Without a phase, plug a kettle into the circuit and test again, or enter the phase yourself. A circuit on three phases, like a hob, never shows one.
- **Not confirmed** means that something else came back than what you switched off. That is normal for a computer that does not start by itself.
- Select the plugs that are on the circuit. Their always-on load then does not count twice.
- Turn **Always on** off for something that only happened to run, such as lights.

To see what is behind a circuit, start with the largest one. Test its devices one by one, and select the circuit under **Part of**. The circuit then shows what is **not found yet**.

> [!WARNING]
> Use only the normal switches of the breakers. Do not open the cabinet, and leave the main switch and the breakers of the inverter alone. Shut down computers first, and do not switch off anything that somebody depends on.

### Find your devices

**Power Ledger** in the sidebar looks for the kettle, the oven and other devices of 250 W and more that no plug measures. It needs the power of the house. The first time, it reads the last 14 days, which can take a few minutes. After that, it keeps the runs for 60 days.

1. **What do you have at home?** Tap what you own, and type what is not in the list. Devices with a plug are not offered.
2. **Is this your kettle?** For each device with a likely match, you see how often it runs, the last times as dots on the days, and the power of each use. Answer yes, no or later.
3. **I am using it now.** For everything else: open the page, use the device, and tap the run when it appears. This also works for devices that you keep in a cupboard, and for those that are in no list.

Good to know:

- Each device exists once, so there is only one kettle. A hob can have several matches, one for each zone.
- The phase is a hint. A kettle that was confirmed on L3 is not suggested on L1, but a hair dryer can change its socket.
- Two or three uses make a device more certain. It works best while nothing else large is running.
- One use belongs to another device: open the device, tap the dot, and then **This use was not the …**. Its energy moves too.
- An answer was wrong: open the device and tap **Forget my answers and ask again**.
- The answers do not change the ledger yet. The energy of a found device is an estimate, and still a part of "unmapped".

### Use the devices in Home Assistant

- **Energy dashboard:** go to **Settings → Dashboards → Energy**, and add a device under **Individual devices**. It has the name from the page, without "today". Its energy is in the hours in which it ran, also for the time before you confirmed it.
- **Cards and automations:** each device has a sensor such as **Kettle today**, with the energy of today, when it was last used, and how often today.

A device is recognized when it has finished, and new runs are looked for every 15 minutes. So the numbers can be about 20 minutes late. There is no live power: at the start, a kettle and a hob look the same.

If you add a device to the Energy dashboard, the ledger does not count it as measured.

A device with a plug is taken off with its power sensor. If a plug measures only energy, its device can show up here too.

### Survey the whole house with a laptop

Many circuits power Home Assistant or the network, and then the readings stop. A script on a laptop reads the inverter directly, so everything else can be off. It is made for the EcoFlow PowerOcean Plus, and only reads. It needs Python 3.12 or newer.

One evening can be enough. The file keeps all values of the inverter, so a better method can use it later.

**Some days before: a trial of 10 minutes**

1. Download this repository to the laptop. Number the breakers, and take a photo.
2. Give the laptop a connection to the inverter that no tested circuit cuts. The best is a cable from the inverter to the laptop. If there is a switch or router between them, power it from an extension cable, and test the circuit of that cable last.
3. Disable the inverter's integration in Home Assistant. The inverter probably answers one reader only.
4. Start the script and test one lamp:

   ```sh
   python3 scripts/record_survey.py --host <address of the inverter>
   ```

5. Import the file, to see that it works. Then enable the integration again, and delete the file and the lamp.

**The evening**

1. Run the laptop on its battery, without the charger, and turn off its sleep. Start after 23:00. The panels are dark, and the battery has reached its reserve at least 5 minutes ago. The script warns if the inverter is still active.
2. Make the house as it is at night: lights, televisions and computers off, no washing or cooking.
3. Unplug the fridge, the freezer and other devices that have a plug with a meter. Keep the doors closed.
4. Shut down servers and the computer that runs Home Assistant, **not only Home Assistant**. If it starts again during the survey, it can take the connection of the script. You can measure such a computer first: type its name, and `s` when the script asks to switch it off. Shut it down, pull its cable and press Enter. Then type `x` to leave it off.
5. Test one circuit after the other, and the one of the laptop's connection last. Press Enter at the same moment as you switch. For each circuit, note its RCD and what went dark.
6. At the end, type `check all` and switch all tested circuits off together, except the one of the laptop's connection. The script shows if they add up, and what the house draws without them. You can also check one RCD: `check` and the same name as you gave for the group.
7. Type `end`. Switch everything on again, **the fridge and the freezer too**. Look at the heating.
8. Start Home Assistant. Open the settings of the integration, select **Import a survey** and give it the file. Keep a copy.

It takes about 4 minutes for each circuit, and more with repeats. You can stop at any time with `end`, and go on another evening with the same file. If a circuit cuts the connection, its test has no result, and the script waits until the inverter answers again.

If you notice a wrong name too late, write it down with `note`, and do not select that circuit in the import.

If an RCD does not stay on, unplug what is on it and try again. If it still does not, call an electrician.

### Sensors

They change once a day, at 00:30, from the last 14 full days.

- **Unmapped energy:** what neither plugs nor tests explain, in kWh a day. Its attributes have the whole ledger.
- **Unmapped share:** the same, in % of what the house uses.
- **Always on without a plug:** what runs all the time and has no plug, in W.
- **Always on and unexplained:** what the tests leave of it. Its attributes list the circuits, the largest first. It does not reach 0, because the inverter needs some power too.
- **{device} today**, for each device that was found: its energy today, and when it was last used.
- **Questions about devices:** how many questions the page has for you. Its attributes tell for which devices, and how much all large loads use.
- **Always on L1, L2 and L3:** what each phase draws all the time, with the plugs.
- **One sensor for each test:** what it drew. Its attributes have the error, the phase, the time, your notes and what is not found yet.
- **Status:** ready, still collecting days, or a warning that the tests add up to more than is always on.

### Automations and agents

- `home_power_ledger.get_results` returns the whole ledger as one answer, with each metered device, each test and each pattern of large loads. It is made to be read by a language model too: it explains its fields, and gives the reasons for and against each guess. With `all_runs: true`, it also returns each single run with its steps.
- `home_power_ledger.measure_switch` returns the watts, the error and the phase of something that was switched off. The time of switching on is optional. It saves nothing.

An agent can use both to look for the unmapped load. For example, it can measure each moment in which a light was switched off, and take the median.

## What it cannot find

- **The inverter.** The power of the house is calculated from the grid, the panels and the battery. So the inverter's own use and losses are in the unmapped part, and no breaker shows them.
- **Overlapping cooking.** Several hob zones and an oven at once make new sums of watts. These runs often get no pattern, or a wrong one.
- **Loads below 250 W and loads without clear jumps,** such as televisions or a dryer with a heat pump. Give them a plug.

## How it works

The energy comes from the long-term statistics. The always-on load is what the house draws in the four quietest hours of each day, without the plugs. A test compares the power of the house just before and just after each of the two switches. [docs/design.md](docs/design.md) explains the method, what was tested and what did not work.

It only reads, and no data leaves your home. It switches nothing.

## Develop

See [AGENTS.md](AGENTS.md).
