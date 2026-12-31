# Design

This document tells how Home Power Ledger works and why. Read it before you change the method. Keep it up to date.

## Goal

Answer one question: where does the unmapped electricity go?

In the house that this is made for, plugs explain a third of the energy. Of the rest, about half is a load that never switches, a quarter is small or slow daytime use, and a bit less than a quarter is large and short, like cooking. A load that never switches is invisible to every method that recognizes appliances. So the ledger and the tests come first, and recognition second.

## Not goals

- Live on and off states of small devices.
- Notifications.
- Support for all kinds of meters.

## What was tested first

All of it with 11 days of data from the house.

- **A neural network that was trained on other homes** (RefQuery in ha-nilm). It was trained on 7 days of the house and scored on the others. The dishwasher had 65 false alarms in 8 days. Rejected.
- **Grouping of similar runs of the whole house** (Empreinte). Cooking stayed ungrouped, and an oven looked like a kettle. Rejected.
- **Switching off and on, and comparing the levels.** Used.

## Method: the ledger

All values are hourly, from the long-term statistics.

**Days.** Only full days count, today never. At least 3 are necessary. The day of the change to summer time has 23 hours, so 23 are enough.

**Energy.** The mean of a day, for the house and for each device. A counter that starts again gives a large negative hour, which counts as zero. A device that the Energy dashboard counts as a part of another device is left out.

**Always on.** For each day, take the 4 hours in a row in which the house draws the least. The mean of the house without the devices is the always-on load of that day. The result is the median of the days. The hours are not fixed, so a night shift does no harm.

The power sensor of the house decides, not its energy counter. In the test data, the counter reported up to 78 W too little over 4 hours at night, and made up for it later. The power sensor was within 2 W of the sum of the phases on all five nights that have phase data. Without a power sensor, the counter has to do.

**Phases.** The sensors measure the connection to the grid. While panels or a battery feed the house, they do not show what the house draws. So a day counts only if the three phases add up to the power of the house, to 25 W or 10 %.

Over Modbus, a PowerOcean Plus gives the voltage and the current of each phase, but not the power. A scan of its registers found no other value that could be it. Two ways to calculate the power were compared with the values of the cloud, at night and without panels or battery:

- Voltage times current was typically 65 to 90 W too high on each phase, mostly because of the reactive power.
- The power of the house, divided in proportion to the current, was typically 10 to 30 W off for each phase. One in ten values was off by 40 to 60 W or more.

The always-on load of a phase is only 40 to 180 W, so neither is used. The setup does not suggest sensors of a second integration for the phases. Without power per phase, a test still tells the phase, because it needs only the current.

**Tests.** The always-on load of the devices on a circuit is taken off its result. A device with a tested circuit under **Part of** does not count, because the circuit has it already.

## Method: a test

Somebody switches a circuit off at one time and on at another. Four levels of the house are compared: just before and just after each switch. Each level is a median over up to 90 seconds.

- The 10 seconds before and the 20 seconds after each switch do not count. Nobody presses a button at the exact moment, and some sensors spread a step over several readings.
- The result is the mean of the two steps. Their difference is the error.
- There is no result if the steps differ by more than 15 W and 25 %, or if a level is not steady.
- Only the time near the switches counts, so a device can be off for hours.

**Phase.** The current of one phase must take at least twice as much of the change as the others, and enough for the watts. The watts never come from the current. Small power supplies take more current than their power needs, and the always-on load has many of them.

**How good it is.** A load was taken away from the real readings of the house for 90 seconds, at random times, 250 times for each case:

- Between 01:00 and 05:00, loads from 10 to 60 W were found with an error of 4 W or less in 9 of 10 results. About a quarter of the tests gave no result.
- Between 09:00 and 16:00, the error was 6 W or less for loads up to 60 W, but about 6 of 10 tests gave no result.

Real switches of metered appliances agree. Runs of the dishwasher heater were within 6 % of the plug, and those of the washing machine within 9 %. The dishwasher was always found on the same phase. The washing machine was too, except for one run in which the phase stayed open.

## Method: tests without Home Assistant

Some circuits power Home Assistant or the network. For these, `scripts/record_survey.py` runs on a laptop with a battery. It reads the inverter every 5 seconds and writes the readings and the times of the switches to a file. The integration imports the file.

- The laptop uses the same `core/` as Home Assistant, so both give the same result. The file has only readings, and the import calculates again.
- There is no result if a gap between two readings is longer than 20 seconds. If a circuit cuts the connection to the inverter, the test fails and does not give a wrong number.
- The power of the house and the currents come from one request, so they are of the same moment.
- The registers of the inverter are copied from EF-PowerOcean-TcpModbus. They are in one section of the script, and no other code knows them.

This was tested with a pretended inverter only. It is not known if the inverter answers a second reader while Home Assistant reads it.

## Limits

- A test is a snapshot. A new device makes it out of date.
- A breaker shows a circuit, not a device.
- A plug that counts in steps of 0.1 kWh can show 0 W always on, because it does not count every few hours. A router with 7 W is an example.
- A circuit that powers the inverter's connection to the reader cannot be tested, because the readings stop.

## Next

1. **Recognition of hob, oven and kettle** from the phases, with plain rules. It has to find 8 of 10 runs with at most one false alarm a day, on days that the rules have not seen. Otherwise it stays out.
2. **Links to what Home Assistant knows**, for example the state of a television. Dropped if it explains less than 0.5 kWh a day.
