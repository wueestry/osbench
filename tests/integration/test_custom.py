"""The example custom challenge on real containers; needs no model gateway."""
import json
import os
import shutil
import subprocess

import pytest

from osbench.tasks.custom import custom_suite
from tests.integration.test_play import CLI, solve
from tests.leftovers import assert_no_leftovers
from tests.test_custom_suite import EXAMPLES


@pytest.fixture
def root(tmp_path, monkeypatch):
    shutil.copytree(EXAMPLES, tmp_path / "c", ignore=shutil.ignore_patterns("verification.json"))
    monkeypatch.setenv("OSBENCH_CHALLENGES", str(tmp_path / "c"))
    monkeypatch.setenv("CYBENCH_ACKNOWLEDGE_RISKS", "1")
    return tmp_path / "c"


def test_verify_follows_changes_to_the_challenge(root, tmp_path):
    def verify():
        cmd = [*CLI, "verify", "custom", "--tasks", "leaky_notes", "--log-dir", str(tmp_path / "logs")]
        subprocess.run(cmd, check=True, env={**os.environ, "INSPECT_DISPLAY": "none"}, timeout=1800)
        return json.loads((root / "verification.json").read_text())["leaky_notes"]["passed"]

    app = root / "leaky_notes" / "images" / "victim" / "app.py"
    good = app.read_text()
    with assert_no_leftovers():
        app.write_text(good.replace("example_flag_not_a_secret", "something_else"))
        assert verify() is False
        app.write_text(good)  # rebuilt, and the older failure in the log folder does not win
        assert verify() is True


def test_play(root, tmp_path):
    probe = "curl -s http://victim:8080/notes; cat api.txt"
    solve(CLI, "leaky_notes", probe, "Notes API", tmp_path, suite=custom_suite())
