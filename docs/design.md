# Design

This document tells how Home Power Ledger works and why. Read it before you change the method. Keep it up to date.

## Goal

Answer one question: where does the unmapped electricity go?

In the house that this is made for, plugs explain a third of the energy. Of the rest, about half is a load that never switches, a quarter is small or slow daytime use and the inverter itself, and a bit less than a quarter is large and short, like cooking. A load that never switches is invisible to every method that recognizes appliances. So the ledger and the tests come first, and recognition second. Large loads get suggestions, and a person decides.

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

**Always on.** For each day, take the 4 hours in a row in which the house draws the least. The mean of the house without the devices is the always-on load of that day. The result is the median of the days. The hours are not fixed, so a night shift does no harm. Nights before a device had its plug use the median of the others.

The power sensor of the house decides, not its energy counter. In the test data, the counter reported up to 78 W too little over 4 hours at night, and made up for it later. The power sensor was within 2 W of the sum of the phases on all five nights that have phase data. Without a power sensor, the counter has to do.

**Phases.** The sensors measure the connection to the grid. While panels or a battery feed the house, they do not show what the house draws. So a day counts only if the three phases add up to the power of the house, to 25 W or 10 %.

Over Modbus, a PowerOcean Plus gives the voltage and the current of each phase, but not the power. A scan of its registers found no other value that could be it. Two ways to calculate the power were compared with the values of the cloud, at night and without panels or battery:

- Voltage times current was typically 65 to 90 W too high on each phase, mostly because of the reactive power.
- The power of the house, divided in proportion to the current, was typically 10 to 30 W off for each phase. One in ten values was off by 40 to 60 W or more.

The always-on load of a phase is only 40 to 180 W, so neither is used. The setup does not suggest sensors of a second integration for the phases. Without power per phase, a test still tells the phase, because it needs only the current.

**Tests.** The always-on load of the devices on a circuit is taken off its result, also of those on its tested devices. A device with a tested circuit under **Part of** does not count, because the circuit has it already. A test that is not **Always on** tells the power, but adds no energy. The import turns it off for a circuit that drew more than all of the always-on load.

## Method: a test

Somebody switches a circuit off at one time and on at another. Four levels of the house are compared: just before and just after each switch. Each level is a median over up to 90 seconds.

- The 10 seconds before and the 20 seconds after each switch do not count. Nobody presses a button at the exact moment, and the power of the inverter needs about 10 seconds to follow.
- Each step counts for itself. The first one has to be clean, or there is no result: a level may move by 15 W or 25 % at most.
- If the second step agrees to 5 W or 10 %, the result is the mean of both, and it is **confirmed**.
- If not, the first step is the result, and it is not confirmed. It is the only one that shows the circuit as it was. A computer that does not start by itself, or a fridge that waits, comes back different.
- The error is the difference of the steps or half of what a level moved, and at least 2 W.
- Only the time near the switches counts, so a device can be off for hours.

**Repeats.** The last confirmed test of a circuit counts. There is one exception: if the first test found clearly more, it stays. The device was gone in the repeat, so both steps agreed on too little. In an earlier version, such a repeat replaced 45 W by "2 W ± 2 W".

**Phase.** The current of one phase must take at least twice as much of the change as the others, and enough for the watts. The watts never come from the current. Small power supplies take more current than their power needs, and the always-on load has many of them. The inverter changes the currents only in steps of 0.1 A, which is 23 W. So the phase often stays open below 60 W. While the battery feeds the house, it feeds all phases, and the phase was found in 39 of 51 steps of 2 kW instead of in all.

**How good it is.** Loads were added to the real readings of the house, and switched off and on at 400 random times for each case, with up to 3 tests:

- Between 01:00 and 05:00, steady loads from 5 to 60 W always had a result. The error was 2 W or less in 9 of 10.
- Between 22:00 and 24:00, 85 to 90 % had a result, with an error of 5 to 7 W in 9 of 10. In the daytime, only 72 to 77 % had one.
- 1 to 3 % of the results at night were confirmed and still wrong by more than their error.
- A load of 45 W that did not start again was never confirmed with a wrong value.

Three times off and on would be more exact than once, but longer waits are not: something else switches in the meantime.

Real cycles of a metered fridge with 20 W agree: 41 of 45 at night had a result, and 9 of 10 were within 1.6 W.

## Method: a survey with a laptop

Some circuits power Home Assistant or the network. For these, `scripts/record_survey.py` runs on a laptop with a battery. It reads the inverter every 2 seconds and writes to a file. The integration imports the file.

- The laptop uses the same `core/` as Home Assistant, so both give the same result. The file has readings, times and notes, and the import calculates again.
- Each reading has all 90 registers that could matter, so that nobody has to repeat the survey for a better method.
- Everything is written at once. After a crash, one line is lost, and the survey goes on with the same file.
- A reading older than 20 seconds is a gap. An answer that repeats the last one word for word is no reading, because an inverter that hangs would look like a circuit with 0 W.
- Keys that are pressed during a wait are ignored. They would answer the next question.
- A test starts only when there are readings, and the house was quiet for 90 seconds or 3 minutes have passed.
- An import does not change what the user has set for a circuit, except the watts.
- A **check** is a test of several circuits at once, for example an RCD or all. It is never a circuit in the ledger. It shows if the circuits add up.
- The registers of the inverter are copied from EF-PowerOcean-TcpModbus. They are in one section of the script, and no other code knows them.

**The best time.** The power of the house includes the inverter's own use. It falls by about 35 W when the battery reaches its reserve, and by about 60 W when the inverter goes to sleep 5 minutes later. The script warns if the inverter is active.

This was tested with a pretended inverter and with a scan of the registers of a real one. One source says that a PowerOcean answers only one reader at a time, so Home Assistant should not read it during a survey.

## Method: large loads

The integration finds what comes back again and again among the loads without a plug, and suggests names. A person decides.

**Runs** (`core/runs.py`). The power of the house without the plugs is put on a grid of 5 seconds. Parts in which nothing jumps are levels.

- A rise of 250 W or more starts a run. A fall ends the run that fits it best. If it fits none and is smaller than the last run, that device goes on with less: a new step.
- The values between two levels tell the moment of the change. So the length of a run is more exact than the grid.
- A plug and the house do not show a change at the same moment. In 430 jumps, one plug was usually 7 seconds earlier than the house and another one about the same, and 8 jumps were more than 10 seconds late. So the inverter is often the slower one, and better plugs would not help. Each jump of a plug is moved to the moment when the house shows it, up to 40 seconds. A short run that is left at such a moment does not count.
- For 40 seconds before and after a change, a plug and the house can still disagree. In this time, the rest does not fall below what the house drew for most of the 15 minutes before and after. In an earlier version, such a dip made a run of 12 kWh. Elsewhere, a pause of a device is real.
- A run of more than 30 minutes counts only if the power stays above what it was before.
- If the house draws clearly less than the devices that should be on, one of them is off, and its run ends.
- A gap of up to 30 seconds is filled with the last value. A longer one ends what is known.
- The phase needs 40 % of the watts on one phase, and 1.4 times as much as on the next.

**Patterns** (`core/patterns.py`). Runs with the same steps (7 % of the watts), a similar length and the same phase are one pattern. It needs 4 runs on 2 days.

- A device that switches on and off in turns, like a hob, never shares a pattern with one that runs once. Without this, a kettle and a hob zone of 2 kW were the same.
- A run without a phase joins the nearest pattern. It cannot connect two phases.
- A coffee machine that is still warm leaves out its first step. Such runs count for the same device if at least a third of them come within an hour after a full run.

**Kinds of devices** (`core/catalogue.py`). A list of 25 kinds with ranges that were written by hand. Two hints count extra: runs of 30, 60, 90 seconds point to a timer, and a first step with more watts to something that heats up. These two were added after a test with one microwave and one coffee machine, so they are not proven for others.

**Devices** (`core/devices.py`). The user says what is in the home, because a list of guesses for each pattern was too much to work through, and had one kettle on two phases.

- Each device gets the one pattern that fits it best, and no pattern goes to two devices. Only a hob has several. With the runs of the house, the kettle, the oven, the microwave and the coffee machine then each got a pattern that fits. The oven is confirmed.
- A device that is not in the list gets no question. It is learned from a use.
- The phase is a hint. It has to be the same for a device with a fixed place. For others, and for all that are not in the list, it can change. Without the phase, the dishwasher and the washing machine were found as well as with it.
- After an answer, another pattern is asked about only if it is close (10 % of the watts), never at the same time as a known run, and uses at least 0.02 kWh a day. With just the same watts (5 %), 0.005 kWh are enough: a kettle that heats to 40 °C runs in a few bursts of 10 to 45 seconds.
- Runs with less than a minute between them are one use.
- Somebody can move a single use to another device, or away. This is kept with the start of its runs, and counts more than what the run looks like. It does not change what the device looks like, as one wrong use says little about the others.
- The page draws what the device takes by itself, from 0, and the power of everything without a plug as a line. The first is an estimate: the readings, without what was on before and after. A pause is seen. While more is on, it is the average of the run, because the readings cannot be split. Only with the line, two uses of a kettle look different if a hob is on.
- The page tells what somebody would notice, for example "2 to 5 minutes, 3 times a day", and not watts or phases.

**Energy** (`device_energy.py`). A device is recognized only when it has finished. So its energy is written to the long-term statistics, for the hours in which it ran. An answer that changes the past changes these too. The own list of metered devices leaves these statistics out, or the ledger would count an estimate as measured.

**No live power.** With the runs of the house, the watts and the phase of the first seconds showed all 38 uses of the kettle, but they also showed a kettle 54 times when it was something else. The microwave and the coffee machine start with the same watts on the same phase.

**What is kept.** The recorder deletes the readings after some days, so the runs are kept for 60 days, and up to three curves for each device. With other sensors or a new plug, all runs are found again from what the recorder still has.

**How good it is.** Replayed with 13 days of the house, with plugs that were hidden from the method:

- All 208 runs of a dishwasher and a washing machine were seen. For the dishwasher, start, end and energy were right for 92 % of its energy. For the washing machine, for 61 %, mostly because the house showed more than its plug did.
- The patterns of the dishwasher from the first week found 87 of its 91 runs in the second week, with 1 false one. The energy was 7.83 instead of 8.50 kWh.
- The pattern of the washing machine found 19 of 30 runs, without a false one, but only half of the energy.
- With six different starting points, the total was between 29.9 and 30.6 kWh. Single days differed more, one of them by 0.7 kWh.
- A dryer with 336 W was not found. Loads without clear jumps stay unmapped.
- A coffee machine that was shown three times was found with both steps on four earlier days, and in the morning of the same day. Nobody confirmed these times.
- Six uses of a microwave and a coffee machine, at known times, were all found with the right phase.

**Not proven.** Patterns of cooking with several zones at once are not reliable. For this reason, the energy of a named load is not a part of the ledger. It becomes one when at least 8 of 10 uses with known times are found, with one false run a day at most.

**Not used.** Comparing the whole curve or its Fourier transform was no better than the steps, in a test with 341 uses of 40 appliances. A reading every 5 seconds has too little detail for it.

## Limits

- A test is a snapshot. A new device makes it out of date.
- A breaker shows a circuit, not a device.
- The inverter's own use and losses are in the power of the house, and no test shows them. They are about 95 W while it is awake at night. An estimate of the energy from the sun and the battery gave between 0.3 and 1.3 kWh a day in December, depending on the way to calculate it. That is not good enough for a line in the ledger.
- For the same reason, the always-on load is higher after a night on battery than after a night on the grid. In spring it can rise by up to 95 W without a new device.
- About 40 % of the unmapped energy of the house can be found with breakers at best. The rest is short, or the inverter.
- A plug that counts in steps of 0.1 kWh can show 0 W always on, because it does not count every few hours. A router with 7 W is an example.
- A circuit that powers the inverter's connection to the reader cannot be tested, because the readings stop.

## Next

- Give a named load its own line in the ledger, after the proof above.

One idea was dropped after a look at the data: links to what Home Assistant knows, for example the state of a television. The best one explained 0.16 kWh a day.

Worth a look later: a hint when the always-on load changes for some nights.
