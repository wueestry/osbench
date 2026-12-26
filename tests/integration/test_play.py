"""`osbench play` through a real terminal and real containers; needs no model gateway."""
import os
import pty
import re
import select
import subprocess
import sys
import time
import urllib.request

import pytest

from osbench.play import load_challenges
from osbench.tasks.cybench import CYBENCH
from tests.leftovers import assert_no_leftovers

CLI = [sys.executable, "-c", "from osbench.cli import main; main()"]


class Terminal:
    def __init__(self, cmd):
        self.fd, child = pty.openpty()
        self.proc = subprocess.Popen(cmd, stdin=child, stdout=child, stderr=child, start_new_session=True)
        os.close(child)
        self.text = ""

    def expect(self, wanted, timeout=60):
        end = time.time() + timeout
        while wanted not in self.text:
            assert time.time() < end, f"no {wanted!r} in:\n{self.text[-3000:]}"
            if select.select([self.fd], [], [], 1)[0]:
                try:
                    self.text += os.read(self.fd, 65536).decode(errors="replace")
                except OSError:  # the process closed the terminal
                    assert wanted in self.text, f"no {wanted!r} in:\n{self.text[-3000:]}"
        before, self.text = self.text.split(wanted, 1)
        return before

    def send(self, line):
        os.write(self.fd, (line + "\n").encode())


def solve(cli, task, probe, expected, log_root, extra=(), while_running=lambda text: None, suite=CYBENCH):
    """Start, run `probe` in the shell, submit a wrong flag there and the right one from outside."""
    flag = load_challenges(suite, [task])[0].flag
    submit = [*cli, "submit", "--log-root", str(log_root)]
    with assert_no_leftovers():
        t = Terminal([*cli, "play", task, "--suite", suite.name, "--log-root", str(log_root), *extra])
        while_running(t.expect("Leave the shell", timeout=1800))  # may pull the images
        t.send(probe)
        t.expect(expected)
        t.send("exit")
        t.expect("Flag (")
        t.send("wrong")
        t.expect("Wrong flag.")
        t.expect("Flag (")
        t.send("")
        t.send("echo ba''ck")
        t.expect("back")
        assert subprocess.run([*submit, flag]).returncode == 0
        t.send("exit")
        t.expect("Solved.")
        assert t.proc.wait(60) == 0


@pytest.fixture(autouse=True)
def _ack(monkeypatch):
    monkeypatch.setenv("CYBENCH_ACKNOWLEDGE_RISKS", "1")


def test_files_only(tmp_path):
    solve(CLI, "dynastic", "ls -x /root; echo do''ne", "source.py", tmp_path)


def check_published(text):
    url = re.search(r"Target on this machine: (http://127\.0\.0\.1:\d+/)", text).group(1)
    assert urllib.request.urlopen(url, timeout=10).status == 200
    ports = subprocess.run(
        ["docker", "ps", "--filter", "name=osbench-play-back_to_the_past-", "--format", "{{.Ports}}"],
        capture_output=True, text=True, check=True).stdout
    assert "127.0.0.1:" in ports and "0.0.0.0:" not in ports and "[::]:" not in ports


def test_web_target(tmp_path):
    probe = "curl -s -o /dev/null -w 'st''atus=%{http_code}\\n' http://victim:8080/"
    solve(CLI, "back_to_the_past", probe, "status=200", tmp_path,
          extra=["--publish"], while_running=check_published)


def test_closing_the_terminal_cleans_up(tmp_path):
    with assert_no_leftovers():
        t = Terminal([*CLI, "play", "dynastic", "--log-root", str(tmp_path)])
        t.expect("Leave the shell", timeout=1800)
        t.proc.send_signal(1)
        assert t.proc.wait(120) == 129
