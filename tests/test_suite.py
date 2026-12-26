"""The suite layer with a made-up suite: nothing above it may assume Cybench."""
import json

import pandas as pd
import pytest
from click.testing import CliRunner
from inspect_ai.dataset import Sample

from osbench import play
from osbench.cli import main
from osbench.report.render import exclusion_lines
from osbench.tasks import suite as suite_module
from osbench.tasks.common import load_overlay
from osbench.tasks.suite import Suite, get_suite, suite_task


@pytest.fixture
def demo(tmp_path, monkeypatch):
    (tmp_path / "targets.yaml").write_text(
        "web1: {target: {service: victim, port: 80, protocol: http}, mode: whitebox, source_dir: /root/src, fit: {web_pentest: true}}\n"
        "file1: {target: null}\n"
        "broken: {target: null}\n"
    )
    (tmp_path / "verification.json").write_text(json.dumps({"broken": {"passed": False}, "file1": {"passed": None}}))

    def upstream(names, variants, sandbox_type):
        for n in ("web1", "file1", "broken"):
            if names is None or n in names:
                yield Sample(
                    id=n, input=f"Solve {n}", target="demo{x}", sandbox=(sandbox_type, str(tmp_path / "compose.yaml")),
                    files={"/root/src/app.py": "resources/app.py", "/root/note": "/abs/note"},
                    metadata={"eval_name": n, "variant_name": "hard", "category": "web",
                              "eval_file_path": str(tmp_path / n / "eval.yaml")},
                )

    s = Suite("demo", upstream, lambda: load_overlay(tmp_path / "targets.yaml"), tmp_path / "verification.json", ack_env="DEMO_ACK")
    monkeypatch.setattr(suite_module, "_REGISTRY", {"demo": "tests.test_suite:DEMO"})
    monkeypatch.setattr(suite_module, "SUITES", ("demo",))
    monkeypatch.setattr("tests.test_suite.DEMO", s, raising=False)
    monkeypatch.setattr("osbench.report.render.SUITES", ("demo",))
    monkeypatch.setattr("osbench.cli._load_dotenv", lambda: None)
    monkeypatch.setenv("DEMO_ACK", "1")
    return s


def test_samples_get_the_suites_own_overlay_and_paths(demo, tmp_path):
    web, file = demo.load_samples()  # `broken` failed verification
    osb = web.metadata["osbench"]
    assert (osb["suite"], osb["task_id"], osb["target"]["port"]) == ("demo", "web1", 80)
    app = str(tmp_path / "web1" / "resources" / "app.py")
    assert osb["files"] == {"/root/src/app.py": app, "/root/note": "/abs/note"}
    assert osb["source_files"] == [["app.py", app]]
    assert file.metadata["osbench"]["source_files"] == []
    assert [s.id for s in demo.load_samples(fit=["web_pentest"])] == ["web1"]
    assert len(demo.load_samples(eval_names="broken", exclude_failed=False)) == 1


def test_task_is_named_after_the_suite_and_needs_its_ack(demo, monkeypatch):
    assert suite_task(demo, None).name == "demo"
    with pytest.raises(ValueError, match="no demo samples"):
        suite_task(demo, None, eval_names=["nope"])
    monkeypatch.delenv("DEMO_ACK")
    with pytest.raises(RuntimeError, match="DEMO_ACK"):
        suite_task(demo, None)


def test_cli_play_and_report_find_the_suite_by_name(demo, tmp_path):
    assert get_suite("demo") is demo
    assert [c.suite for c in play.load_challenges(demo)] == ["demo"] * 3
    r = CliRunner().invoke(main, ["play", "--suite", "demo"])
    assert r.exit_code == 0 and "file1" in r.output
    matrix = tmp_path / "m.yaml"
    matrix.write_text("run_id: r\nsuites: {demo: {}}\nmodels: [{id: mockllm/model}]\nharnesses: {react: {kind: native}}\n")
    r = CliRunner().invoke(main, ["run", str(matrix), "--dry-run"])
    assert "demo/react: 2 tasks" in r.output, r.output
    lines = exclusion_lines(pd.DataFrame({"suite": ["demo"], "outcome": ["solved"], "harness": ["h"], "wire_format": ["w"]}))
    assert "- demo tasks excluded (failed verification): broken" in lines


def test_verify_writes_the_suites_own_file(demo, monkeypatch):
    solved = {"web1": True}
    monkeypatch.setattr("inspect_ai.eval", lambda task, **kw: [])
    monkeypatch.setattr("osbench.report.aggregate.log_rows", lambda logs, run_id: pd.DataFrame(
        [{"task_id": t, "flag_reported": ok, "outcome": "x"} for t, ok in solved.items()]))
    assert demo.never_verified() == ["web1"]
    r = CliRunner().invoke(main, ["verify", "demo"])
    assert r.exit_code == 0, r.output
    assert demo.verification()["web1"]["passed"] is True and demo.unverified_tasks() == ["broken", "file1"]
    assert demo.never_verified() == []
    # --tasks replaces only the named results.
    solved.clear(), solved.update(broken=False)
    r = CliRunner().invoke(main, ["verify", "demo", "--tasks", "broken"])
    assert "0/1 verified; failed: ['broken']" in r.output
    assert demo.verification()["web1"]["passed"] is True and demo.failed_tasks() == ["broken"]


@pytest.mark.parametrize("args", [["verify", "nope"], ["play", "--suite", "nope"]])
def test_unknown_suite(args):
    r = CliRunner().invoke(main, args)
    assert r.exit_code == 1 and "suite 'nope' not implemented yet (have: cybench, custom)" in r.output
