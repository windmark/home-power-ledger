"""Rules of this repository that no other tool checks."""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

ROOT = Path(__file__).parents[1]
INTEGRATION = ROOT / "custom_components" / "home_power_ledger"
TEXTS = json.loads((INTEGRATION / "translations" / "en.json").read_text())
README = (ROOT / "README.md").read_text()


def imports(path: Path) -> set[str]:
    found = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            found |= {name.name for name in node.names}
        elif isinstance(node, ast.ImportFrom):
            found.add("." * node.level + (node.module or ""))
    return found


def test_the_core_does_not_know_home_assistant():
    for path in (INTEGRATION / "core").glob("*.py"):
        outside = {i for i in imports(path) if i.startswith(("..", "homeassistant"))}
        assert not outside, f"{path.name} imports {outside}"


def test_no_sensor_of_a_real_home_in_the_code():
    for path in INTEGRATION.rglob("*.py"):
        assert not re.search(r"[\"']sensor\.[a-z]", path.read_text()), path.name


def test_the_readme_lists_every_sensor_and_action():
    names = [s["name"] for s in TEXTS["entity"]["sensor"].values()]
    missing = [n for n in names if "{" not in n and n not in README]
    missing += [a for a in TEXTS["services"] if a not in README]
    assert not missing


def test_every_sensor_and_action_has_an_icon():
    icons = json.loads((INTEGRATION / "icons.json").read_text())
    assert icons["entity"]["sensor"].keys() == TEXTS["entity"]["sensor"].keys()
    assert icons["services"].keys() == TEXTS["services"].keys()


def test_the_setup_and_the_settings_have_the_same_texts():
    setup = TEXTS["config"]["step"]["user"]
    settings = TEXTS["options"]["step"]["settings"]
    for key in ("data", "data_description", "sections"):
        assert setup[key] == settings[key]
    assert TEXTS["config"]["error"].items() <= TEXTS["options"]["error"].items()


def test_every_problem_of_a_test_has_a_text():
    code = (INTEGRATION / "core" / "switching.py").read_text()
    problems = re.findall(r'^    [A-Z_]+ = "(\w+)"$', code, re.MULTILINE)
    assert problems
    for key in problems:
        assert key in TEXTS["config_subentries"]["circuit"]["error"]
        assert key in TEXTS["exceptions"]
