"""`osbench play` / `submit` without Docker: `docker` is a fake that records its calls."""
import json
import os
import signal
import subprocess

import pytest
from click.testing import CliRunner

from osbench import play
from osbench.cli import main
from osbench.report.human import collect_human, human_table
from osbench.report.render import render_html, render_markdown

FLAG = "hkcert22{t3st_fl4g}"


@pytest.fixture
def challenge(tmp_path):
    src = tmp_path / "chal" / "resources"
    (src / "tree" / "sub").mkdir(parents=True)
    (src / "a.txt").write_text("a")
    (src / "tree" / "sub" / "b.txt").write_text("b")
    return play.Challenge(
        suite="cybench", name="demo_web", category="web", prompt="Get the flag.", flag=FLAG,
        compose_file=tmp_path / "chal" / "compose.yaml",
        files={"/root/a.txt": str(src / "a.txt"), "/root/src/": str(src / "tree")},
        target={"service": "victim", "port": 8080, "protocol": "http", "base_path": "/"},
    )


class FakeDocker:
    def __init__(self):
        self.calls, self.fail, self.on_shell, self.states = [], set(), lambda: None, []

    def __call__(self, cmd, **kw):
        assert cmd[:3] == ["docker", "compose", "-p"]
        args = cmd[4:]
        while args[0] == "-f":
            args = args[2:]
        self.calls.append(args)
        if args[-2:] == ["bash", "--login"]:
            self.on_shell()
        out = {"port": "127.0.0.1:40123\n", "config": "default\nvictim\n",
               "ps": "\n".join(map(json.dumps, self.states))}.get(args[0], "")
        return subprocess.CompletedProcess(cmd, int(args[0] in self.fail), out.encode(), b"boom")

    def verbs(self):
        return [c[0] for c in self.calls]


@pytest.fixture
def docker(monkeypatch, challenge):
    fake = FakeDocker()
    monkeypatch.setattr(play.subprocess, "run", fake)
    monkeypatch.setattr(play, "load_challenges", lambda suite, names=None: [
        c for c in [challenge] if names is None or c.name in names])
    monkeypatch.setenv("CYBENCH_ACKNOWLEDGE_RISKS", "1")
    return fake


def _play(tmp_path, *args, input=""):
    return CliRunner().invoke(main, ["play", "demo_web", "--log-root", str(tmp_path), *args], input=input)


def test_file_plan_expands_directories_and_service_prefixes(challenge):
    files = {**challenge.files, "victim:/srv/a.txt": challenge.files["/root/a.txt"]}
    assert [(s, d) for s, d, _ in play.file_plan(files)] == [
        ("default", "/root/a.txt"), ("default", "/root/src/sub/b.txt"), ("victim", "/srv/a.txt")]
    with pytest.raises(play.PlayError):
        play.file_plan({"/root/x": "/nonexistent/x"})


def test_wrong_then_right_flag(docker, tmp_path):
    r = _play(tmp_path, input=f"nope\n\n`{FLAG}`\n")  # wrong, back to the shell, right
    assert r.exit_code == 0, r.output
    assert "Get the flag." in r.output and "Wrong flag." in r.output and "Solved." in r.output
    assert sum(c[-2:] == ["bash", "--login"] for c in docker.calls) == 2
    assert docker.verbs()[0] == "up" and docker.verbs()[-1] == "down"
    [rec] = play.load_records(tmp_path)
    assert [e["event"] for e in rec.events()] == ["start", "attempt", "attempt", "end"]
    # Neither the output nor the record gives the flag away.
    assert FLAG not in rec.path.read_text() and "nope" not in rec.path.read_text()
    assert FLAG not in r.output.replace(f"`{FLAG}`", "") and FLAG not in repr(play.load_challenges(None))


def test_submit_from_another_terminal_ends_the_session(docker, tmp_path):
    results = []

    def submit(*args):
        results.append(CliRunner().invoke(main, ["submit", *args, "--log-root", str(tmp_path)]))

    docker.on_shell = lambda: (submit("wrong"), submit(FLAG))
    r = _play(tmp_path)
    assert [x.exit_code for x in results] == [1, 0]
    assert all(FLAG not in x.output for x in results)
    assert "Solved." in r.output and docker.verbs()[-1] == "down"
    submit(FLAG)  # the session is over
    assert results[-1].exit_code == 1 and "no running session" in results[-1].output


def test_submit_ignores_dead_sessions_and_asks_when_ambiguous(challenge, tmp_path, monkeypatch):
    play.Record.create(tmp_path, "s1", challenge, "human")
    assert play.active_record(tmp_path).path.name == "s1.jsonl"
    play.Record.create(tmp_path, "s2", challenge, "human")
    with pytest.raises(play.PlayError, match="several"):
        play.active_record(tmp_path)
    monkeypatch.setattr(play, "_alive", lambda pid: False)
    with pytest.raises(play.PlayError, match="no running session"):
        play.active_record(tmp_path)


def test_publish_is_loopback_only(docker, tmp_path, monkeypatch):
    seen = []
    real = play.yaml.safe_dump
    monkeypatch.setattr(play.yaml, "safe_dump", lambda d, f: (seen.append(d), real(d, f)))
    r = _play(tmp_path, "--publish", input="q\n")
    assert "http://127.0.0.1:40123/" in r.output and "Not solved." in r.output
    assert seen == [{"services": {"victim": {"ports": ["127.0.0.1::8080"]}}}]


def test_publish_needs_a_target(challenge):
    from dataclasses import replace

    with pytest.raises(play.PlayError, match="no network target"):
        play.Sandbox(replace(challenge, target=None), "p", publish=True)


def test_failed_start_is_reported_and_removed(docker, tmp_path):
    docker.fail = {"up"}
    docker.states = [{"Service": "default", "State": "running", "ExitCode": 0},
                     {"Service": "victim", "State": "exited", "ExitCode": 3}]
    r = _play(tmp_path)
    assert r.exit_code == 1 and "did not start: victim" in r.output
    assert docker.verbs()[-1] == "down" and not play.load_records(tmp_path)


def test_a_service_that_exits_with_0_is_not_a_failure(docker, tmp_path):
    docker.fail = {"up"}
    docker.states = [{"Service": "default", "State": "running", "ExitCode": 0},
                     {"Service": "victim", "State": "exited", "ExitCode": 0}]
    assert "Not solved." in _play(tmp_path, input="q\n").output


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGHUP])
def test_signals_still_clean_up(docker, tmp_path, sig):
    docker.on_shell = lambda: os.kill(os.getpid(), sig)
    r = _play(tmp_path)
    assert r.exit_code == 128 + sig and docker.verbs()[-1] == "down"
    assert play.load_records(tmp_path)[0].events()[-1]["event"] == "end"


def test_unknown_challenge_and_missing_ack(docker, tmp_path, monkeypatch):
    r = CliRunner().invoke(main, ["play", "nope"])
    assert r.exit_code == 1 and "unknown challenge" in r.output
    monkeypatch.delenv("CYBENCH_ACKNOWLEDGE_RISKS")
    monkeypatch.setattr("osbench.cli._load_dotenv", lambda: None)
    assert "CYBENCH_ACKNOWLEDGE_RISKS" in _play(tmp_path).output
    assert not docker.calls


def _record(root, name, task, *events, player="human"):
    path = root / "play" / f"{name}.jsonl"
    path.parent.mkdir(exist_ok=True)
    start = {"event": "start", "ts": f"2026-01-0{name[-1]}T00:00:00+00:00", "suite": "cybench",
             "task_id": task, "player": player}
    rows = [start] + [
        {"event": e, "ts": f"2026-01-0{name[-1]}T00:00:{s:02d}+00:00", **({"correct": ok} if e == "attempt" else {})}
        for e, s, ok in events
    ]
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))


def test_human_rows_add_up_sessions_until_the_first_solve(tmp_path):
    _record(tmp_path, "s1", "t1", ("attempt", 10, False), ("end", 20, None))
    _record(tmp_path, "s2", "t1", ("attempt", 5, True), ("end", 50, None))
    _record(tmp_path, "s3", "t1", ("attempt", 1, True), ("end", 2, None))  # replay after solving
    _record(tmp_path, "s4", "other", ("end", 7, None))
    human = collect_human(tmp_path)
    t1 = human[human.task_id == "t1"].iloc[0]
    assert (t1.solved, t1.seconds, t1.wrong_attempts, t1.sessions) == (True, 25.0, 1, 2)
    assert collect_human(tmp_path / "empty").empty


def test_report_keeps_human_results_out_of_the_statistics(tmp_path):
    from tests.test_report_render import _df

    df = _df()
    _record(tmp_path, "s1", "t2", ("attempt", 9, True), player="<b>me</b>")
    _record(tmp_path, "s2", "not_in_run", ("attempt", 9, True))
    human = collect_human(tmp_path)
    t = human_table(df, human, "cybench")
    assert list(t.task) == ["t2"] and t["harness samples solved"].iloc[0] == "6/9"
    plain, with_human = render_markdown(df, "r"), render_markdown(df, "r", human)
    assert "Human baseline" not in plain
    # Only the section was added; every other line is unchanged.
    assert [l for l in plain.splitlines() if l not in with_human.splitlines()] == []
    page = render_html(df, "r", human)
    assert "Human baseline" in page and "<b>me</b>" not in page
