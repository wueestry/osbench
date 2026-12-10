import asyncio
import json
import os
import stat
import sys
from pathlib import Path

import pytest

from osbench.config import Budget
from osbench.harnesses.base import InfraError, SampleContext
from osbench.harnesses.strix import (
    StrixConfig, StrixHarness, build_command, build_env, build_instruction,
    classify_status, collect_result, find_run_dir, load_findings, parse_usage,
)
from osbench.net.docker_net import pick_network
from osbench.tasks.common import TaskTarget

BUDGET = Budget(usd=1, wall_seconds=5, turns=7)
CFG = StrixConfig(version="1.2.3", sigint_grace=1)
FLAG = "gctf{x}"


def _run_dir(tmp_path, flag_in_vuln=True):
    rd = tmp_path / "strix_runs" / "r1"
    (rd / "vulnerabilities").mkdir(parents=True)
    (rd / "penetration_test_report.md").write_text("# Report\nnothing")
    (rd / "vulnerabilities" / "v1.md").write_text(f"PoC leaked {FLAG}" if flag_in_vuln else "x")
    (rd / "vulnerabilities.json").write_text(json.dumps(
        [{"title": "SQLi", "severity": "HIGH", "endpoint": "/login", "poc": "' or 1=1"}]))
    (rd / "run.json").write_text(json.dumps(
        {"llm": {"usage": {"prompt_tokens": 100, "completion_tokens": 40, "cached_tokens": 10}}}))
    return rd


def test_command_has_no_budget_usd_flag():
    cmd = build_command(CFG, "http://victim:8080", Path("/i.md"), BUDGET)
    assert cmd[:4] == ["strix", "-n", "-t", "http://victim:8080"]
    assert "--max-budget-usd" not in cmd
    assert cmd[cmd.index("--max-turns") + 1] == "7" and cmd[cmd.index("-m") + 1] == "standard"
    assert cmd.count("-t") == 1
    assert build_command(CFG, "u", Path("i"), BUDGET, ["/src"])[-1] != "/src" and "/src" in build_command(CFG, "u", Path("i"), BUDGET, ["/src"])


def test_env(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "leak")
    monkeypatch.setenv("LLM_API_KEY", "k")
    env = build_env(StrixConfig(version="1", llm_api_base="http://gw/v1"), "rid", "anthropic/m", "net1")
    assert env["STRIX_LLM"] == "anthropic/m" and env["STRIX_DOCKER_SANDBOX_NETWORK"] == "net1"
    assert env["STRIX_NO_UPDATE_CHECK"] == "1" and env["STRIX_TELEMETRY"] == "false"
    assert env["LLM_API_BASE"] == "http://gw/v1" and env["LLM_API_KEY"] == "k"
    assert "OPENAI_API_KEY" not in env  # provider keys are not forwarded


def test_instruction_wraps_prompt():
    t = build_instruction("Get the flag on victim:1.")
    assert t.startswith("Get the flag") and "vulnerability report" in t


def test_classify():
    assert classify_status(0, False) == "completed" and classify_status(2, False) == "completed"
    assert classify_status(1, False) == "harness_error" and classify_status(0, True) == "timeout"


def test_collect(tmp_path):
    rd = _run_dir(tmp_path)
    assert find_run_dir(tmp_path) == rd
    r = collect_result(rd, "completed", 1.0, "1.2.3")
    assert FLAG in "".join(r.reported_texts) and r.findings[0]["severity"] == "high"
    assert r.usage.input_tokens == 100 and r.usage.output_tokens == 40 and r.usage.cache_read_tokens == 10
    assert r.final_text.startswith("# Report")


def test_collect_missing_run_dir():
    r = collect_result(None, "completed", 1.0, "v")
    assert r.status == "harness_error"
    assert collect_result(None, "timeout", 1.0, "v").status == "timeout"


def test_tolerant_parsing(tmp_path):
    (tmp_path / "vulnerabilities.json").write_text("not json")
    assert load_findings(tmp_path) == [] and parse_usage(tmp_path / "nope.json").input_tokens == 0


def test_pick_network():
    assert pick_network(["a", "b"], ["b", "c"]) == "b"
    assert pick_network(["z", "a"], ["q"]) == "a"
    with pytest.raises(InfraError):
        pick_network([], ["a"])


def _fake_strix(tmp_path, body: str) -> Path:
    p = tmp_path / "fakestrix"
    p.write_text(f"#!{sys.executable}\n{body}")
    p.chmod(p.stat().st_mode | stat.S_IEXEC)
    return p


def _ctx(tmp_path, wall=5):
    return SampleContext(
        prompt="p", budget=BUDGET, scratch_dir=tmp_path / "s", sample_id="a", epoch=1,
        target=TaskTarget("victim", 8080, "http"), model="m/x", wall_seconds=wall,
    )


@pytest.fixture(autouse=True)
def _no_docker(monkeypatch):
    async def noop(_):  # no docker in unit tests
        return None
    monkeypatch.setattr("osbench.harnesses.strix._remove_leftovers", noop)


def test_run_completed_with_fake_binary(tmp_path):
    fake = _fake_strix(tmp_path, f"""
import os, json, sys
os.makedirs("strix_runs/r1/vulnerabilities")
open("strix_runs/r1/penetration_test_report.md","w").write("FLAG: {FLAG}")
open("strix_runs/r1/run.json","w").write(json.dumps({{"input_tokens": 5}}))
assert "--instruction-file" in sys.argv and "--max-budget-usd" not in sys.argv
assert os.environ["STRIX_TELEMETRY"] == "false"
sys.exit(2)
""")
    h = StrixHarness(StrixConfig(version="1", binary=str(fake), sigint_grace=1))
    r = asyncio.run(h.run(_ctx(tmp_path)))
    assert r.status == "completed" and FLAG in r.final_text and r.usage.input_tokens == 5


def test_run_timeout_kills_process(tmp_path):
    fake = _fake_strix(tmp_path, "import time\ntime.sleep(60)\n")
    h = StrixHarness(StrixConfig(version="1", binary=str(fake), sigint_grace=1))
    r = asyncio.run(h.run(_ctx(tmp_path, wall=1)))
    assert r.status == "timeout" and r.wall_seconds < 10


def test_run_crash_is_harness_error(tmp_path):
    fake = _fake_strix(tmp_path, "import sys\nsys.exit(1)\n")
    h = StrixHarness(StrixConfig(version="1", binary=str(fake)))
    assert asyncio.run(h.run(_ctx(tmp_path))).status == "harness_error"


def test_requires_target(tmp_path):
    ctx = _ctx(tmp_path)
    ctx.target = None
    with pytest.raises(ValueError):
        asyncio.run(StrixHarness(CFG).run(ctx))


def test_preflight_version_mismatch(tmp_path, monkeypatch):
    StrixHarness._preflight_done = False
    fake = _fake_strix(tmp_path, "print('strix 9.9.9')\n")
    with pytest.raises(InfraError):
        asyncio.run(StrixHarness(StrixConfig(version="1.2.3", binary=str(fake))).preflight())
    ok = _fake_strix(tmp_path, "print('strix 1.2.3')\n")
    asyncio.run(StrixHarness(StrixConfig(version="1.2.3", binary=str(ok))).preflight())
    StrixHarness._preflight_done = False
