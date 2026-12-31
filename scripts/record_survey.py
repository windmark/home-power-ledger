#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# ///
"""Tests circuits while Home Assistant and the network are off.

Run it on a laptop with a battery. It reads the inverter directly, asks you to
switch one circuit after the other, and shows each result at once. Home Power
Ledger imports the file that it writes. It only reads, and needs no packages.

    python3 scripts/record_survey.py --host <address of the inverter>

Run it again with the same file to go on, also on another day.
"""

from __future__ import annotations

import argparse
import json
import math
import socket
import struct
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

if sys.version_info < (3, 12):  # noqa: UP036
    sys.exit("This script needs Python 3.12 or newer.")

sys.path.insert(
    0, str(Path(__file__).parents[1] / "custom_components" / "home_power_ledger")
)
if TYPE_CHECKING:
    from custom_components.home_power_ledger.core.survey import (
        ALL,
        FORMAT,
        LONGEST_GAP,
        VERSION,
        Survey,
        SurveyError,
        Tested,
        read_survey,
    )
    from custom_components.home_power_ledger.core.switching import (
        Problem,
        Result,
        spread,
    )
else:
    # Not through the package, because that needs Home Assistant.
    from core.survey import (
        ALL,
        FORMAT,
        LONGEST_GAP,
        VERSION,
        Survey,
        SurveyError,
        Tested,
        read_survey,
    )
    from core.switching import Problem, Result, spread


@dataclass(frozen=True)
class Reading:
    house: float
    currents: dict[str, float]
    # Why now is a bad time for tests, if it is
    warning: str
    # All that was read, for a later analysis
    raw: dict[str, str]


# --- EF-PowerOcean-TcpModbus ---------------------------------------------------
# How to read an EcoFlow PowerOcean Plus. Copied from that integration
# (powerocean/registers.py and docs/ecoflow-modbus-protocol-implementation.md),
# where these values belong. Nothing below this section knows the inverter.
MODBUS_PORT = 502
MODBUS_UNIT = 1
READ_HOLDING_REGISTERS = 0x03
# The first register and the number of registers of each request. The integration
# reads the first block in one request too.
MAIN_BLOCK = (40519, 89)
REACTIVE_POWER_BLOCK = (40024, 1)
# Floats in W, V and A, the low word first
HOUSE_POWER = 40519
SOLAR_POWER = 40523
BATTERY_POWER = 40525
VOLTAGE_L1 = 40580
# On a Plus they are measured at the grid terminals.
PHASE_CURRENTS = {"L1": 40586, "L2": 40588, "L3": 40590}
SYSTEM_STATUS = 40530
SYSTEM_POWER_ON = 0b100
# The integration allows 2 to 60 seconds.
SCAN_INTERVAL = 2.0


def decode(blocks: dict[int, tuple[int, ...]]) -> Reading:
    start, _ = MAIN_BLOCK
    words = blocks[start]

    def value(address: int) -> float:
        low, high = words[address - start : address - start + 2]
        number: float = struct.unpack("<f", struct.pack("<HH", low, high))[0]
        if not math.isfinite(number):
            raise ConnectionError("The inverter gave no value")
        return round(number, 3)

    if value(VOLTAGE_L1) < 100:
        # The first answer after a lost connection can be all zeros.
        raise ConnectionError("The inverter gave no values")
    solar, battery = value(SOLAR_POWER), value(BATTERY_POWER)
    warning = ""
    if solar > 5 or abs(battery) > 20:
        warning = f"solar {solar:.0f} W, battery {battery:.0f} W"
    elif words[SYSTEM_STATUS - start] & SYSTEM_POWER_ON:
        warning = "inverter still awake"
    return Reading(
        value(HOUSE_POWER),
        {phase: value(address) for phase, address in PHASE_CURRENTS.items()},
        warning,
        {
            str(first): struct.pack(f">{len(found)}H", *found).hex()
            for first, found in blocks.items()
        },
    )


WARNING = """
!  Not a good time: {warning}.
!  The inverter's own use then changes by up to 100 W, and the phase is hard to
!  find. Best is after dark, 5 minutes after the battery has reached its reserve.
"""
# --- End of EF-PowerOcean-TcpModbus ----------------------------------------------

HOLD = 90
# How quiet the house should be before a test, and how long to wait for it
QUIET_W = 8.0
QUIET_WAIT = 180
HEADER = struct.Struct(">HHHB")
TIMEOUT = 4.0
RETRY = 1.0
# Less than this is nothing.
NOTHING_W = 3.0

HELP = """
Type the name of a circuit to test it. Or type
  r            to test the last one again
  check NAME   to switch several at once and see if they add up: the name of an
               RCD, or "check all"
  note TEXT    to write something down
  end          to finish
Ctrl-C cancels a test.
"""
# These are commands, or are easily meant as one.
NO_NAMES = (ALL, "check", "note", "quit", "exit", "stop")

PROBLEMS = {
    Problem.TOO_SHORT: "The recording is too short.",
    Problem.NO_DATA: "Readings are missing. Did it cut the connection?",
    Problem.UNSTEADY: "Something else changed at the same time.",
}


class Inverter:
    """Reads the registers. Connects again after a fault."""

    def __init__(self, host: str, port: int = MODBUS_PORT) -> None:
        self._address = (host, port)
        self._socket: socket.socket | None = None
        self._transaction = 0

    def close(self) -> None:
        if self._socket:
            self._socket.close()
        self._socket = None

    def _receive(self, connection: socket.socket, length: int) -> bytes:
        data = b""
        while len(data) < length:
            if not (part := connection.recv(length - len(data))):
                raise ConnectionError("The inverter closed the connection")
            data += part
        return data

    def _registers(self, start: int, count: int) -> tuple[int, ...]:
        if self._socket is None:
            self._socket = socket.create_connection(self._address, TIMEOUT)
        self._transaction = (self._transaction + 1) % 0x10000
        request = struct.pack(">BHH", READ_HOLDING_REGISTERS, start, count)
        self._socket.sendall(
            HEADER.pack(self._transaction, 0, len(request) + 1, MODBUS_UNIT) + request
        )
        header = self._receive(self._socket, HEADER.size)
        transaction, _, length, _ = HEADER.unpack(header)
        answer = self._receive(self._socket, length - 1)
        if transaction != self._transaction or answer[:1] != request[:1]:
            raise ConnectionError("The inverter refused the request")
        return struct.unpack(f">{count}H", answer[2:])

    def read(self) -> Reading:
        try:
            return decode(
                {
                    block[0]: self._registers(*block)
                    for block in (MAIN_BLOCK, REACTIVE_POWER_BLOCK)
                }
            )
        except (OSError, struct.error) as err:
            # What arrives late must not be taken for the next answer.
            self.close()
            raise ConnectionError(str(err)) from err


class Recorder(threading.Thread):
    """Writes a reading every few seconds, and everything that happens."""

    def __init__(self, inverter: Inverter, path: Path) -> None:
        super().__init__(daemon=True)
        self._inverter, self._path = inverter, path
        self._lock = threading.Lock()
        self._stopped = threading.Event()
        self._house: list[tuple[float, float]] = []
        self._last: Reading | None = None
        self._fault = ""
        # A crash can leave half a line.
        torn = path.exists() and not path.read_bytes().endswith(b"\n")
        self._write({FORMAT: VERSION, "hold": HOLD}, before="\n" if torn else "")

    def _write(self, row: dict[str, Any], before: str = "") -> None:
        text = json.dumps(row, ensure_ascii=False)
        with self._lock, self._path.open("a", encoding="utf-8") as file:
            file.write(f"{before}{text}\n")

    def record(self) -> bool:
        try:
            found = self._inverter.read()
            now = time.time()
            self._write(
                {
                    "t": now,
                    "house": found.house,
                    "currents": found.currents,
                    "raw": found.raw,
                }
            )
        except Exception as err:
            # A gap in the file. A test in this time has no result.
            self._fault = str(err)
            return False
        if not self._last or found.raw != self._last.raw:
            self._house.append((now, found.house))
        self._last = found
        return True

    def run(self) -> None:
        while not self._stopped.is_set():
            self._stopped.wait(SCAN_INTERVAL if self.record() else RETRY)

    def stop(self) -> None:
        self._stopped.set()
        self.join()
        self._inverter.close()

    @property
    def warning(self) -> str:
        return self._last.warning if self._last else ""

    @property
    def now(self) -> str:
        if not self._last or not self._house:
            return f"NO READING ({self._fault})"
        age = time.time() - self._house[-1][0]
        if age > LONGEST_GAP / 2:
            return f"NO NEW READING FOR {age:.0f} s ({self._fault or 'same values'})"
        amps = " ".join(f"{p} {a:.1f} A" for p, a in self._last.currents.items())
        return f"{self._last.house:.0f} W, {amps}"

    def quiet(self) -> bool:
        """All of the time that counts for the level before a switch"""
        now = time.time()
        moved = spread(self._house, now - HOLD, now, LONGEST_GAP)
        return moved is not None and moved <= QUIET_W

    @property
    def is_reading(self) -> bool:
        return bool(self._house) and time.time() - self._house[-1][0] < LONGEST_GAP

    def event(self, **what: Any) -> float:
        """Write it at once, so that nothing is lost if the laptop stops."""
        now = time.time()
        self._write({"t": now, **what})
        return now

    def survey(self) -> Survey:
        with self._lock:
            text = self._path.read_text(encoding="utf-8", errors="replace")
        return read_survey(text.splitlines())


def describe(result: Result | Problem) -> str:
    if isinstance(result, Problem):
        return f"no result. {PROBLEMS[result]} Type r to test it again."
    text = f"{result.watts:.0f} W ± {result.error:.0f} W"
    if result.watts < NOTHING_W:
        return f"{text}. Nothing changed. Was it the right one? If not, type r."
    if result.phase:
        text += f", {result.phase}"
    if result.after is not None:
        text += (
            f". But only {result.after:.0f} W came back"
            if result.after < result.watts
            else f". But {result.after:.0f} W came back"
        )
        return (
            f"{text}. If a device has not started again, that is fine."
            " If not, type r to test it again."
        )
    return text if result.confirmed else f"{text}, not confirmed. Better type r."


def row(tested: Tested) -> str:
    result = tested.result
    if isinstance(result, Problem):
        return f"        -  {tested.name}: {PROBLEMS[result]}"
    text = f"{result.watts:7.0f} W  {tested.name} ({result.phase or 'phase ?'})"
    if tested.group:
        text += f", {tested.group}"
    if result.after is not None:
        return f"{text}, then {result.after:.0f} W"
    return text if result.confirmed else f"{text}, not confirmed"


def summary(survey: Survey) -> str:
    """All results, the largest first, and if they add up."""

    def watts(tested: Tested) -> float:
        found = tested.result
        return found.watts if isinstance(found, Result) else -1

    lines = ["", "Results:"]
    lines += [row(t) for t in sorted(survey.circuits, key=watts, reverse=True)]
    for check in survey.checks:
        lines.append(row(check))
        if isinstance(check.result, Result):
            total = survey.sum_for(check)
            adds_up = (
                f'No circuit has the group "{check.name}".'
                if total is None
                else f"The circuits of it now draw {total:.0f} W together."
            )
            rest = f"With it off, the house drew {check.result.rest:.0f} W."
            lines.append(f"           {adds_up} {rest}")
    return "\n".join(lines)


class Guide:
    """Asks for one circuit after the other."""

    def __init__(
        self,
        recorder: Recorder,
        ask: Callable[[str], str],
        say: Callable[[str], None],
        wait: Callable[[float], None],
    ) -> None:
        self._recorder, self._ask = recorder, ask
        self._say, self._wait = say, wait
        # The time before a switch has to be steady too. The first reading can be
        # some seconds away.
        self._steady = time.time() + SCAN_INTERVAL
        self._group = ""
        # The test that is open, for a cancel
        self._open = False

    def run(self) -> None:
        self._say(HELP)
        last: tuple[str, bool] | None = None
        while True:
            try:
                command = self._ask("\nCircuit: ").strip()
            except KeyboardInterrupt:
                self._say('Type "end" to finish.')
                continue
            word, _, rest = command.partition(" ")
            rest = rest.strip()
            if command == "end":
                return
            if word == "note" and rest:
                self._recorder.event(note=rest)
                continue
            if command == "r" and last:
                name, check = last
            elif word == "check" and rest:
                name, check = rest, True
            elif len(command) > 1 and command.lower() not in NO_NAMES:
                name, check = command, False
            else:
                self._say(HELP)
                continue
            try:
                if not check and command != "r":
                    if not (known := self._known(name)):
                        continue
                    name = known
                last = (name, check)
                self._test(name, check)
            except KeyboardInterrupt:
                if self._open:
                    self._recorder.event(switch="cancel", name=name)
                self._steady = time.time()
                self._say(f"\nCancelled. If {name} is off, switch it on again.")
            self._open = False

    def _known(self, name: str) -> str | None:
        """The name as it was written before, or nothing if it is another one."""
        known = {t.name.lower(): t.name for t in self._recorder.survey().circuits}
        if name.lower() not in known:
            return name
        self._say(f"{name} was tested already.")
        again = self._ask("Enter = test it again, n = no, another one: ").strip()
        return None if again == "n" else known[name.lower()]

    def _switch(self, name: str, to: str, check: bool) -> float:
        """When it was done, or 0 if it stays off."""
        event, more = self._recorder.event, {"check": True} if check else {}
        if check:
            question = f"Press Enter, and then switch {name} {to.upper()}."
        else:
            question = f"Switch {name} {to.upper()}, and press Enter at once."
        if to == "on":
            question += " (x = it stays off)"
        elif not check:
            question += " (s = first shut it down)"
        answer = self._ask(question).strip().lower()
        if to == "on" and answer == "x":
            event(switch="left", name=name)
            return 0.0
        done = event(switch=to, name=name, **more)
        self._open = True
        # Several breakers or a shutdown take longer, so both ends count.
        if check:
            self._ask("Press Enter when all of it is switched.")
        elif to == "off" and answer == "s":
            self._ask(f"Shut {name} down now, and press Enter when it is off.")
        else:
            return done
        return event(switch="done", name=name)

    def _test(self, name: str, check: bool) -> None:
        recorder = self._recorder
        self._wait(self._steady + HOLD)
        if recorder.warning:
            self._say(WARNING.format(warning=recorder.warning))
        until = time.time() + QUIET_WAIT
        if not recorder.quiet():
            self._say(
                "The house is not quiet. Waiting up to 3 minutes."
                if recorder.is_reading
                else "Waiting for the inverter."
            )
        while not recorder.quiet():
            if recorder.is_reading and time.time() > until:
                break
            self._wait(time.time() + 5)

        off = self._switch(name, "off", check)
        if not check:
            tested = recorder.survey().circuits
            own = next((t.group for t in tested if t.name == name), "") or self._group
            group = self._ask(f"  Its RCD or group [{own or '-'}]: ").strip() or own
            note = self._ask("  What went dark? ").strip()
            recorder.event(about=name, group=group, note=note)
            self._group = group
        self._wait(off + HOLD)
        if on := self._switch(name, "on", check):
            self._wait(on + HOLD)
        self._steady = on or time.time()
        survey = recorder.survey()
        found = next(t for t in survey.tested if (t.name, t.check) == (name, check))
        if found.left_off:
            self._say(row(found).strip())
            return
        self._say(f"{name}: {describe(found.tests[-1])}")
        if found.result != found.tests[-1]:
            self._say(
                f"All tests of it together:\n{row(found)}\n"
                "If you know better, correct it later in Home Assistant."
            )
        if check:
            self._say(summary(survey))


def forget_keys() -> None:
    """A key that was pressed too often must not answer the next question."""
    try:
        import termios

        termios.tcflush(sys.stdin, termios.TCIFLUSH)
    except ImportError:
        import msvcrt

        while msvcrt.kbhit():  # type: ignore[attr-defined]
            msvcrt.getwch()  # type: ignore[attr-defined]
    except (OSError, ValueError, termios.error):
        """Not a terminal"""


def ask_keys(question: str) -> str:
    forget_keys()
    return input(question)


def wait_until(recorder: Recorder, until: float) -> None:
    while (left := until - time.time()) > 0:
        print(f"\r  wait {left:3.0f} s   {recorder.now:<65.65}", end="", flush=True)
        time.sleep(min(1.0, left))
    print("\r" + " " * 80 + "\r", end="", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Tests circuits without a network.")
    parser.add_argument("--host", required=True, help="address of the inverter")
    parser.add_argument("--port", type=int, default=MODBUS_PORT)
    parser.add_argument(
        "--file", type=Path, default=Path("survey.jsonl"), help="the file to write"
    )
    args = parser.parse_args()

    inverter = Inverter(args.host, args.port)
    try:
        first = inverter.read()
    except OSError as err:
        parser.exit(1, f"Cannot read the inverter at {args.host}: {err}\n")
    before = None
    if args.file.exists():
        try:
            text = args.file.read_text(encoding="utf-8", errors="replace")
            before = read_survey(text.splitlines())
        except SurveyError as err:
            parser.exit(1, f"{args.file} cannot go on: {err}. Use another --file.\n")
        if before.end > time.time():
            parser.exit(1, f"{args.file} ends in the future. Check the clock.\n")
        print(f"Goes on with {args.file}. Tested: {len(before.circuits)} circuits.")
        if before.still_off:
            print(f"!  {before.still_off} was off when the recording stopped.")
    recorder = Recorder(inverter, args.file)
    print(f"The house draws {first.house:.0f} W. The readings go to {args.file}.")
    if first.warning:
        print(WARNING.format(warning=first.warning))
    recorder.start()
    try:
        Guide(recorder, ask_keys, print, lambda t: wait_until(recorder, t)).run()
    except EOFError:
        print()
    finally:
        recorder.stop()
    print(summary(recorder.survey()))
    print(f"\nSwitch everything on again, and keep a copy of {args.file}.")
    print("Then import it in Home Assistant, in the settings of Home Power Ledger.")


if __name__ == "__main__":
    main()
