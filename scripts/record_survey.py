#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# ///
"""Tests circuits while Home Assistant and the network are off.

Run it on a laptop with a battery. It reads the inverter directly, asks you to
switch one circuit after the other, and shows each result at once. Home Power
Ledger imports the file that it writes. It only reads, and needs no packages.

    python3 scripts/record_survey.py --host <address of the inverter>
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
from pathlib import Path
from typing import TYPE_CHECKING, Any

sys.path.insert(
    0, str(Path(__file__).parents[1] / "custom_components" / "home_power_ledger")
)
if TYPE_CHECKING:
    from custom_components.home_power_ledger.core.survey import (
        FORMAT,
        VERSION,
        Tested,
        read_survey,
    )
    from custom_components.home_power_ledger.core.switching import Problem
else:
    # Not through the package, because that needs Home Assistant.
    from core.survey import FORMAT, VERSION, Tested, read_survey
    from core.switching import Problem

# --- EF-PowerOcean-TcpModbus ---------------------------------------------------
# How to read an EcoFlow PowerOcean Plus. Copied from that integration
# (powerocean/registers.py and docs/ecoflow-modbus-protocol-implementation.md),
# where these values belong. Nothing below this section knows the inverter.
MODBUS_PORT = 502
MODBUS_UNIT = 1
READ_HOLDING_REGISTERS = 0x03
HOUSE_POWER = 40519  # house_power, W
# current_l1 to current_l3, A. On a Plus they are measured at the grid terminals.
PHASE_CURRENTS = {"L1": 40586, "L2": 40588, "L3": 40590}
# Each value is a float in two registers, the low word first.
REGISTERS_PER_VALUE = 2
SCAN_INTERVAL = 5.0  # DEFAULT_SCAN_INTERVAL_S
# --- End of EF-PowerOcean-TcpModbus ----------------------------------------------

HOLD = 90
HEADER = struct.Struct(">HHHB")
TIMEOUT = 4.0

PROBLEMS = {
    Problem.TOO_SHORT: "It was not off long enough.",
    Problem.NO_DATA: "Readings are missing. Is the inverter still connected?",
    Problem.UNSTEADY: "Something else changed at the same time.",
}


class Inverter:
    """Reads all values in one request, so that they are of the same moment."""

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
        if transaction != self._transaction or answer[0] != READ_HOLDING_REGISTERS:
            raise ConnectionError("The inverter refused the request")
        return struct.unpack(f">{count}H", answer[2:])

    def read(self) -> tuple[float, dict[str, float]]:
        """The power of the house, and the current of each phase."""
        first = min(HOUSE_POWER, *PHASE_CURRENTS.values())
        last = max(HOUSE_POWER, *PHASE_CURRENTS.values()) + REGISTERS_PER_VALUE
        try:
            registers = self._registers(first, last - first)
        except (OSError, struct.error):
            self.close()
            raise

        def value(address: int) -> float:
            low, high = registers[address - first :][:REGISTERS_PER_VALUE]
            number: float = struct.unpack("<f", struct.pack("<HH", low, high))[0]
            if not math.isfinite(number):
                raise ConnectionError("The inverter gave no value")
            return round(number, 3)

        return (
            value(HOUSE_POWER),
            {phase: value(address) for phase, address in PHASE_CURRENTS.items()},
        )


class Recorder(threading.Thread):
    """Writes a reading every few seconds, and what was switched."""

    def __init__(self, inverter: Inverter, path: Path, hold: int = HOLD) -> None:
        super().__init__(daemon=True)
        self._inverter, self._path = inverter, path
        self._lock = threading.Lock()
        self._stopped = threading.Event()
        self.now = "no reading yet"
        self._write({FORMAT: VERSION, "hold": hold})

    def _write(self, row: dict[str, Any]) -> None:
        with self._lock, self._path.open("a", encoding="utf-8") as file:
            file.write(json.dumps(row) + "\n")

    def record(self) -> None:
        try:
            house, currents = self._inverter.read()
        except (OSError, struct.error) as err:
            # A gap in the file. The test in this time then has no result.
            self.now = f"no reading ({err})"
            return
        self._write({"t": time.time(), "house": house, "currents": currents})
        amps = ", ".join(f"{phase} {a:.2f} A" for phase, a in currents.items())
        self.now = f"{house:.0f} W ({amps})"

    def run(self) -> None:
        while not self._stopped.is_set():
            self.record()
            self._stopped.wait(SCAN_INTERVAL)

    def stop(self) -> None:
        self._stopped.set()
        self.join()
        self._inverter.close()

    def switched(self, circuit: str, off: float, on: float) -> None:
        self._write({"circuit": circuit, "off": off, "on": on})

    def results(self) -> list[Tested]:
        with self._lock:
            return read_survey(self._path.read_text(encoding="utf-8").splitlines())


def describe(tested: Tested) -> str:
    if isinstance(tested.result, Problem):
        return f"{tested.circuit}: no result. {PROBLEMS[tested.result]}"
    result = tested.result
    phase = result.phase or "more than one phase, or not clear"
    return f"{tested.circuit}: {result.watts:.0f} W ± {result.error:.0f} W, {phase}"


def survey(
    recorder: Recorder,
    ask: Callable[[str], str],
    say: Callable[[str], None],
    wait: Callable[[float], None],
    hold: int = HOLD,
) -> None:
    """Ask for one circuit after the other, until the name is empty."""
    # The time before the first switch has to be steady too. The first reading can be
    # some seconds away.
    steady = time.time() + SCAN_INTERVAL
    last = ""
    while True:
        again = f", or R to repeat {last}" if last else ""
        name = ask(f"\nName of the next circuit{again} (empty to finish): ").strip()
        if not name:
            return
        circuit = last if last and name.lower() == "r" else name
        wait(steady + hold)
        ask(f"Switch {circuit} OFF now, and press Enter at the same moment.")
        off = time.time()
        wait(off + hold)
        ask(f"Switch {circuit} ON now, and press Enter at the same moment.")
        on = time.time()
        # Before the wait, so that nothing is lost if the laptop stops.
        recorder.switched(circuit, off, on)
        wait(on + hold)
        say(describe(recorder.results()[-1]))
        last, steady = circuit, on


def wait_until(recorder: Recorder, until: float) -> None:
    while (left := until - time.time()) > 0:
        print(f"\r  wait {left:3.0f} s   {recorder.now:<60}", end="", flush=True)
        time.sleep(min(1.0, left))
    print("\r" + " " * 75 + "\r", end="", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Tests circuits without a network.")
    parser.add_argument("--host", required=True, help="address of the inverter")
    parser.add_argument("--port", type=int, default=MODBUS_PORT)
    parser.add_argument(
        "--file",
        type=Path,
        default=Path(time.strftime("survey-%Y-%m-%d-%H%M.jsonl")),
        help="where to write the readings",
    )
    args = parser.parse_args()
    if args.file.exists():
        parser.error(f"{args.file} exists already.")

    inverter = Inverter(args.host, args.port)
    try:
        house, _ = inverter.read()
    except (OSError, struct.error) as err:
        parser.exit(1, f"Cannot read the inverter at {args.host}: {err}\n")
    print(f"The house draws {house:.0f} W. The readings go to {args.file}.")
    recorder = Recorder(inverter, args.file)
    recorder.start()
    try:
        survey(recorder, input, print, lambda until: wait_until(recorder, until))
    except (KeyboardInterrupt, EOFError):
        print()
    finally:
        recorder.stop()
    print("\n".join(["Results:", *map(describe, recorder.results())]))
    print(f"In Home Assistant, open Home Power Ledger and import {args.file}.")


if __name__ == "__main__":
    main()
