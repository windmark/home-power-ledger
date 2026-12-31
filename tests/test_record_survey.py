"""The script for the laptop, against a pretended inverter."""

from __future__ import annotations

import json
import os
import pty
import socket
import socketserver
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from custom_components.home_power_ledger.core.survey import read_survey
from custom_components.home_power_ledger.core.switching import Result
from scripts import record_survey as script

SCRIPT = Path(script.__file__)


class PretendedInverter(socketserver.ThreadingTCPServer):
    """Answers like the hardware: floats with the low word first."""

    allow_reuse_address = True
    daemon_threads = True

    def __init__(self):
        self.house, self.currents = 312.5, (0.5, 1.25, 0.75)
        self.solar = self.battery = 0.0
        self.volts, self.awake = 230.0, False
        self.refuse = self.hang_up = self.frozen = False
        self.count = 0
        super().__init__(("127.0.0.1", 0), Answer)
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def words(self, start, count):
        if not self.frozen:
            # The voltage never stands still.
            self.count += 1
        values = {
            40519: self.house,
            40523: self.solar,
            40525: self.battery,
            40580: self.volts and self.volts + self.count % 50 / 100,
            **dict(zip((40586, 40588, 40590), self.currents, strict=True)),
        }
        words = {40530: 0x4188 | (4 if self.awake else 0)}
        for address, value in values.items():
            low, high = struct.unpack("<HH", struct.pack("<f", value))
            words |= {address: low, address + 1: high}
        return [words.get(start + i, 0) for i in range(count)]


class Answer(socketserver.BaseRequestHandler):
    server: PretendedInverter

    def handle(self):
        self.request.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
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
                words = self.server.words(start, count)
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
    found = inverter.read()
    assert found.house == 312.5
    assert found.currents == {"L1": 0.5, "L2": 1.25, "L3": 0.75}
    assert found.warning == ""
    # All 89 registers, for a later analysis
    assert len(found.raw["40519"]) == 89 * 4
    assert len(found.raw["40024"]) == 4


@pytest.mark.parametrize(
    ("state", "warning"),
    (
        ({"solar": 500.0}, "solar 500 W, battery 0 W"),
        ({"battery": -300.0}, "solar 0 W, battery -300 W"),
        ({"awake": True}, "inverter still awake"),
    ),
)
def test_warns_if_the_inverter_works(server, inverter, state, warning):
    vars(server).update(state)
    assert inverter.read().warning == warning


@pytest.mark.parametrize("fault", ("refuse", "hang_up"))
def test_connects_again_after_a_fault(server, inverter, fault):
    inverter.read()
    setattr(server, fault, True)
    with pytest.raises(ConnectionError, match="inverter"):
        inverter.read()
    setattr(server, fault, False)
    assert inverter.read().house == 312.5


@pytest.mark.parametrize("state", ({"volts": 0.0}, {"house": float("nan")}))
def test_an_answer_without_values_is_no_reading(server, inverter, state):
    vars(server).update(state)
    with pytest.raises(ConnectionError, match="no value"):
        inverter.read()


class Evening:
    """Somebody at the meter cabinet, with a clock that a test can turn."""

    def __init__(self, server, inverter, file, monkeypatch):
        self.now = 1000.0
        monkeypatch.setattr(time, "time", lambda: self.now)
        self.server = server
        self.recorder = script.Recorder(inverter, file)
        self.loads = {"Office": 100.0, "Attic": 40.0, "Empty": 0.0}
        self.off: set[str] = set()
        self.said: list[str] = []
        self.answers: list[str | type[BaseException]] = []
        self.update()

    def update(self):
        on = {n: w for n, w in self.loads.items() if n not in self.off}
        self.server.house = 200.0 + sum(on.values())
        self.server.currents = (0.5, 0.7 + on.get("Office", 0) / 200, 0.75)

    def ask(self, question):
        answer = self.answers.pop(0)
        if isinstance(answer, type):
            raise answer
        for name in [*self.loads] if "all" in question else self.loads:
            if f"{name} OFF" in question or "all OFF" in question:
                self.off.add(name)
            elif f"{name} ON" in question or "all ON" in question:
                self.off.discard(name)
        self.update()
        self.now += 0.5
        return answer

    def wait(self, until):
        # A reading never comes at the exact moment that the test starts.
        self.now += 0.5
        while self.now < until:
            self.recorder.record()
            self.now += 2
        self.now = max(self.now, until)

    def run(self, *answers):
        self.answers = [*answers, "end"]
        script.Guide(
            self.recorder, self.ask, self.said.append, lambda t: self.wait(t)
        ).run()
        assert not self.answers


@pytest.fixture
def evening(server, inverter, tmp_path, monkeypatch):
    return Evening(server, inverter, tmp_path / "survey.jsonl", monkeypatch)


# Name, off, group, note, on
OFFICE = ("Office", "", "RCD 1", "printer", "")
ATTIC = ("Attic", "", "", "", "")


def test_a_whole_evening(evening):
    evening.run(*OFFICE, *ATTIC, "note a kettle", "check all", *[""] * 4)
    assert "Office: 100 W ± 2 W, L2" in evening.said
    assert "Attic: 40 W ± 2 W" in evening.said
    found = evening.recorder.survey()
    assert [(c.name, c.group, c.note) for c in found.circuits] == [
        ("Office", "RCD 1", "printer"),
        ("Attic", "RCD 1", ""),
    ]
    text = script.summary(found)
    assert text.index("Office") < text.index("Attic")
    assert "now draw 140 W together. With it off, the house drew 200 W." in text


def test_nothing_on_it_is_a_question(evening):
    evening.run("Empty", *[""] * 4)
    assert "Was it the right one?" in evening.said[-1]


def test_a_computer_that_stays_off(evening):
    """It is gone in the repeat, but its watts stay."""
    evening.loads["PC"] = 60.0
    on = evening.ask

    def ask(question):
        if "Office OFF" in question:
            evening.loads.pop("PC", None)
            evening.update()
        return on(question)

    evening.ask = ask
    evening.run(*OFFICE, "r", *[""] * 4)
    assert "But only 100 W came back" in evening.said[1]
    assert evening.said[2] == "Office: 100 W ± 2 W, L2"
    assert evening.said[3].startswith("All tests of it together:")
    (office,) = evening.recorder.survey().circuits
    assert (office.result.watts, office.result.after) == (160, 100)
    assert office.note == "printer"


def test_something_that_stays_off(evening):
    evening.run("Office", "", "", "", "x", *ATTIC)
    office, attic = evening.recorder.survey().circuits
    assert (office.result.watts, office.result.confirmed) == (100, False)
    assert "100 W  Office (L2), not confirmed" in evening.said
    assert attic.result.confirmed


def test_cancel_and_start_again(evening):
    evening.run("Office", "", KeyboardInterrupt, *OFFICE, KeyboardInterrupt)
    assert "\nCancelled. If Office is off, switch it on again." in evening.said
    (office,) = evening.recorder.survey().circuits
    assert len(office.tests) == 1


def test_cancel_before_a_repeat_keeps_the_first_test(evening):
    evening.run(*OFFICE, "r", KeyboardInterrupt, "office", KeyboardInterrupt)
    (office,) = evening.recorder.survey().circuits
    assert len(office.tests) == 1


def test_a_computer_that_shuts_down_slowly(evening):
    """Its power falls for a minute after the first key."""
    ask = evening.ask

    def shutdown(question):
        if "Shut Office down" in question:
            evening.wait(evening.now + 30)
            evening.loads["Office"] = 60.0
            evening.update()
            evening.wait(evening.now + 30)
            evening.loads["Office"] = 0.0
            evening.update()
        return ask(question) if "Office OFF" not in question else evening.answers.pop(0)

    evening.ask = shutdown
    evening.run("Office", "s", "", "", "", "x", *ATTIC, "check all", *[""] * 4)
    office, _ = evening.recorder.survey().circuits
    assert office.result.watts == pytest.approx(100, abs=2)
    # It is off since, so it is not in the check.
    assert "now draw 40 W together" in evening.said[-1]


def test_a_repeat_keeps_its_group(evening):
    other = ("Attic", "", "RCD 2", "", "")
    evening.run(*OFFICE, *other, "office", "", "", "", "", "", "check RCD1", *[""] * 4)
    groups = {c.name: c.group for c in evening.recorder.survey().circuits}
    assert groups == {"Office": "RCD 1", "Attic": "RCD 2"}


def test_a_connection_that_comes_back_late(evening):
    """The switch of the network needs a minute to start."""
    wait = evening.wait
    evening.run(*OFFICE)
    evening.server.hang_up = True
    evening.now += 60

    def back(until):
        wait(until)
        if evening.now > 1500:
            evening.server.hang_up = False

    evening.wait = back
    evening.run(*ATTIC)
    assert "Waiting for the inverter." in evening.said
    _, attic = evening.recorder.survey().circuits
    assert attic.result.confirmed


def test_a_name_that_was_used_before(evening):
    evening.run(*ATTIC, "attic", "n", "attic", *[""] * 5)
    assert evening.said.count("attic was tested already.") == 2
    (attic,) = evening.recorder.survey().circuits
    assert len(attic.tests) == 2


def test_keys_that_are_no_command(evening):
    evening.run("", "r", "x", "all", "Check")
    assert evening.said.count(script.HELP) == 6


def test_waits_for_a_quiet_house(evening):
    """Somebody switches a kettle on just before."""
    wait = evening.wait

    def kettle(until):
        wait(until - 10)
        evening.loads["Kettle"] = 2000.0
        evening.update()
        evening.wait = wait
        wait(until)

    evening.wait = kettle
    evening.run(*ATTIC)
    assert "The house is not quiet. Waiting up to 3 minutes." in evening.said
    (attic,) = evening.recorder.survey().circuits
    assert attic.result.confirmed


def test_faults_are_gaps_and_not_the_end(evening):
    recorder, server = evening.recorder, evening.server
    recorder.record()
    server.hang_up = True
    assert not recorder.record()
    evening.now += 15
    assert "NO NEW READING FOR 15 s" in recorder.now
    server.hang_up = False
    assert recorder.record()
    assert recorder.now.startswith("340 W")
    # The same answer again and again
    server.frozen = True
    recorder.record()
    evening.now += 15
    recorder.record()
    assert "NO NEW READING" in recorder.now


def test_a_full_disk_does_not_end_the_recording(evening, monkeypatch):
    def full(*_args, **_more):
        raise OSError("No space left on device")

    monkeypatch.setattr(evening.recorder, "_write", full)
    assert not evening.recorder.record()
    assert "No space left" in evening.recorder.now


def test_goes_on_after_a_crash(evening, inverter, tmp_path):
    evening.run(*OFFICE)
    file = tmp_path / "survey.jsonl"
    with file.open("a") as broken:
        broken.write('{"t": 12')
    evening.recorder = script.Recorder(inverter, file)
    evening.run(*ATTIC)
    found = evening.recorder.survey()
    assert [c.name for c in found.circuits] == ["Office", "Attic"]
    assert found.damaged == 1


# The real program in a terminal, with a clock that is 60 times as fast
FAST = """
import runpy, sys, time
real, sleep, start = time.time, time.sleep, time.time()
time.time = lambda: start + (real() - start) * 60
time.sleep = lambda s: sleep(s / 60)
import threading
wait = threading.Event.wait
threading.Event.wait = lambda e, s=None: wait(e, s and s / 60)
sys.argv = sys.argv[1:]
sys.path[0:0] = [str(__import__("pathlib").Path(sys.argv[0]).parent)]
runpy.run_path(sys.argv[0], run_name="__main__")
"""


@pytest.mark.parametrize("python", ("python3.12", sys.executable))
def test_in_a_terminal_without_any_package(server, tmp_path, python):
    """-I and -S leave out all installed packages, as on a fresh laptop."""
    if subprocess.run(["which", python], capture_output=True, check=False).returncode:
        pytest.skip(f"No {python}")
    host, port = server.server_address
    file = tmp_path / "survey.jsonl"
    master, slave = pty.openpty()
    command = [python, "-I", "-S", "-c", FAST, str(SCRIPT)]
    command += ["--host", host, "--port", str(port), "--file", str(file)]
    with subprocess.Popen(
        command, stdin=slave, stdout=slave, stderr=slave, start_new_session=True
    ) as process:
        os.close(slave)
        shown = ""

        def answer(question, text="\n", then=lambda: None):
            nonlocal shown
            while question not in shown:
                shown += os.read(master, 1000).decode()
            shown = shown.partition(question)[2]
            then()
            os.write(master, text.encode())

        answer("Circuit: ", "Küche\n")
        # Too many keys must not answer the next question.
        answer("OFF", "\n\n\n", lambda: setattr(server, "house", 252.5))
        answer("group", "FI 1\n")
        answer("dark?", "Kühlschrank\n")
        answer("ON", "\n\n\n", lambda: setattr(server, "house", 312.5))
        answer("Circuit: ", "end\n")
        assert process.wait(30) == 0
    os.close(master)
    (kitchen,) = read_survey(file.read_text("utf-8").splitlines()).circuits
    assert (kitchen.name, kitchen.group, kitchen.note) == (
        "Küche",
        "FI 1",
        "Kühlschrank",
    )
    assert isinstance(kitchen.result, Result)
    assert kitchen.result.watts == pytest.approx(60), shown
    assert kitchen.result.confirmed
    rows = [json.loads(line) for line in file.read_text("utf-8").splitlines()]
    assert sum("raw" in row for row in rows) > 50


def test_no_inverter(tmp_path):
    command = [sys.executable, "-I", "-S", str(SCRIPT), "--host", "127.0.0.1"]
    command += ["--port", "9", "--file", str(tmp_path / "survey.jsonl")]
    done = subprocess.run(command, capture_output=True, text=True, check=False)
    assert done.returncode == 1
    assert "Cannot read the inverter" in done.stderr
    assert not (tmp_path / "survey.jsonl").exists()


@pytest.mark.parametrize(
    ("before", "message", "code"),
    (
        ('{"home_power_ledger_survey": 1, "hold": 90}', "cannot go on", 1),
        ("future", "ends in the future", 1),
        ("open", "Attic was off when the recording stopped", 0),
    ),
)
def test_a_file_from_before(server, tmp_path, before, message, code):
    file = tmp_path / "survey.jsonl"
    if before in ("future", "open"):
        start = time.time() + (1000 if before == "future" else -1000)
        rows = [
            {"home_power_ledger_survey": 2, "hold": 90},
            {"t": start, "house": 300, "currents": {}},
            {"t": start, "switch": "off", "name": "Attic"},
        ]
        before = "\n".join(map(json.dumps, rows))
    file.write_text(before + "\n")
    host, port = server.server_address
    command = [sys.executable, "-I", "-S", str(SCRIPT), "--host", host]
    command += ["--port", str(port), "--file", str(file)]
    done = subprocess.run(
        command, input="end\n", capture_output=True, text=True, check=False
    )
    assert done.returncode == code
    assert message in done.stdout + done.stderr


def test_the_values_of_the_inverter_stay_in_their_section():
    """So that they can move to the integration that they belong to."""
    code = SCRIPT.read_text()
    _, section, rest = code.split("# --- ")[0:3]
    assert section.startswith("EF-PowerOcean-TcpModbus")
    assert "40519" in section
    assert "405" not in rest
