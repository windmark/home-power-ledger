"""The script for the laptop, against a pretended inverter."""

from __future__ import annotations

import json
import socketserver
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from scripts import record_survey as script

SCRIPT = Path(script.__file__)


class PretendedInverter(socketserver.ThreadingTCPServer):
    """Answers like the hardware: floats with the low word first."""

    allow_reuse_address = True
    daemon_threads = True

    def __init__(self):
        self.house, self.currents = 312.5, (0.5, 1.25, 0.75)
        self.refuse = self.hang_up = False
        super().__init__(("127.0.0.1", 0), Answer)
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def register(self, address):
        values = {40519: self.house} | dict(
            zip((40586, 40588, 40590), self.currents, strict=True)
        )
        for start, value in values.items():
            if start <= address < start + 2:
                return struct.unpack("<HH", struct.pack("<f", value))[address - start]
        return 0


class Answer(socketserver.BaseRequestHandler):
    server: PretendedInverter

    def handle(self):
        while request := self.request.recv(12):
            if self.server.hang_up:
                return
            transaction, _, _, unit, function, start, count = struct.unpack(
                ">HHHBBHH", request
            )
            assert (function, unit) == (3, 1)
            if self.server.refuse:
                body = bytes([function | 0x80, 2])
            else:
                words = [self.server.register(start + i) for i in range(count)]
                body = struct.pack(f">BB{count}H", function, 2 * count, *words)
            head = struct.pack(">HHHB", transaction, 0, len(body) + 1, unit)
            # In two parts, as a network can do it.
            self.request.sendall(head + body[:5])
            self.request.sendall(body[5:])


@pytest.fixture
def server(socket_enabled):  # noqa: ARG001
    with PretendedInverter() as server:
        yield server
        server.shutdown()


@pytest.fixture
def inverter(server):
    inverter = script.Inverter(*server.server_address)
    yield inverter
    inverter.close()


def test_reads_the_values(inverter):
    house, currents = inverter.read()
    assert house == 312.5
    assert currents == {"L1": 0.5, "L2": 1.25, "L3": 0.75}


@pytest.mark.parametrize("fault", ("refuse", "hang_up"))
def test_connects_again_after_a_fault(server, inverter, fault):
    inverter.read()
    setattr(server, fault, True)
    with pytest.raises(OSError, match="inverter"):
        inverter.read()
    setattr(server, fault, False)
    assert inverter.read()[0] == 312.5


def test_a_value_that_is_no_number_is_no_reading(server, inverter):
    server.house = float("nan")
    with pytest.raises(OSError, match="no value"):
        inverter.read()


def test_asks_for_circuits_and_shows_the_results(
    server, inverter, tmp_path, monkeypatch
):
    clock = [1000.0]
    monkeypatch.setattr(time, "time", lambda: clock[0])
    file = tmp_path / "survey.jsonl"
    recorder = script.Recorder(inverter, file)
    answers = iter(["Office", "off", "on", "r", "off", "on", ""])
    said: list[str] = []

    def ask(question):
        answer = next(answers)
        if answer in ("off", "on"):
            assert f"Switch Office {answer.upper()}" in question
            on = answer == "on"
            server.house = 312.5 if on else 212.5
            server.currents = (0.5, 1.25 if on else 0.75, 0.75)
        return answer

    def wait(until):
        # A reading never comes at the exact moment that the test starts.
        clock[0] += 0.5
        while clock[0] < until:
            recorder.record()
            clock[0] += 5
        clock[0] = until

    script.survey(recorder, ask, said.append, wait)
    assert said == ["Office: 100 W ± 2 W, L2"] * 2
    first, second = recorder.results()
    assert first.off < second.off


def test_a_lost_connection_is_a_gap_and_not_the_end(server, inverter, tmp_path):
    file = tmp_path / "survey.jsonl"
    recorder = script.Recorder(inverter, file)
    recorder.record()
    server.hang_up = True
    recorder.record()
    assert "no reading" in recorder.now
    server.hang_up = False
    recorder.record()
    rows = [json.loads(line) for line in file.read_text().splitlines()]
    assert [r.get("house") for r in rows] == [None, 312.5, 312.5]


def test_runs_without_home_assistant(server, tmp_path):
    """-I and -S leave out all installed packages, as on a fresh laptop."""
    host, port = server.server_address
    command = [sys.executable, "-I", "-S", str(SCRIPT), "--host", host]
    command += ["--port", str(port), "--file", str(tmp_path / "survey.jsonl")]
    done = subprocess.run(
        command, input="\n", capture_output=True, text=True, check=True, timeout=30
    )
    assert "The house draws 312 W" in done.stdout
    assert done.stderr == ""


def test_the_values_of_the_inverter_stay_in_their_section():
    """So that they can move to the integration that they belong to."""
    code = SCRIPT.read_text()
    _, section, rest = code.split("# --- ")[0:3]
    assert section.startswith("EF-PowerOcean-TcpModbus")
    assert "4051" in section
    assert "405" not in rest
