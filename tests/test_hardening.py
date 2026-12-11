import json
import subprocess
import sys
from pathlib import Path

from click.testing import CliRunner

from osbench.cli import main
from osbench.hardening import check_host, image_digests, record_image_digests

ROOT = Path(__file__).resolve().parents[1]


def _ok(tmp_path):
    marker, daemon = tmp_path / "hardened.json", tmp_path / "daemon.json"
    marker.write_text(json.dumps({"pool": "10.200.0.0/16", "allow": "192.168.1.101"}))
    daemon.write_text(json.dumps({"default-address-pools": [{"base": "10.200.0.0/16", "size": 24}]}))
    return marker, daemon


def test_check_host_ok(tmp_path):
    assert check_host(*_ok(tmp_path)) == []


def test_check_host_reports_each_problem(tmp_path):
    problems = check_host(tmp_path / "missing.json", tmp_path / "nodaemon.json")
    assert len(problems) == 2 and "setup.sh install" in problems[0]
    marker, daemon = _ok(tmp_path)
    daemon.write_text("{}")
    marker.write_text(json.dumps({"pool": "x"}))
    assert len(check_host(marker, daemon)) == 2
    marker.write_text("not json")
    assert any("cannot read" in p for p in check_host(marker, daemon))


def test_image_digests_filters_by_prefix():
    fake = "\n".join([
        "aisiuk/evals-cybench-agent-sandbox\t1.0.0\tsha256:aaa\tsha256:ddd",
        "ubuntu\t22.04\tsha256:bbb\t<none>",
        "hermaeus\tlocal\tsha256:ccc\t<none>",
    ])
    got = image_digests(run=lambda _a: fake)
    assert [g["image"] for g in got] == ["aisiuk/evals-cybench-agent-sandbox:1.0.0", "hermaeus:local"]
    assert got[0]["digest"] == "sha256:ddd" and got[1]["digest"] == ""


def test_record_image_digests_survives_missing_docker(tmp_path, monkeypatch):
    def boom(*_a, **_k):
        raise FileNotFoundError("docker")

    monkeypatch.setattr(subprocess, "run", boom)
    assert record_image_digests(tmp_path / "run") is None


def test_run_refuses_unhardened_host(tmp_path, monkeypatch):
    import osbench.hardening as h

    monkeypatch.setattr(h, "check_host", lambda *a, **k: ["not hardened"])
    monkeypatch.setenv("CYBENCH_ACKNOWLEDGE_RISKS", "1")
    m = tmp_path / "m.yaml"
    m.write_text("run_id: r\nsuites: {cybench: {}}\nmodels: []\nharnesses: {react: {kind: native}}\n")
    res = CliRunner().invoke(main, ["run", str(m), "--log-root", str(tmp_path)])
    assert res.exit_code != 0 and "not hardened" in res.output and "--allow-unhardened" in res.output


def test_run_dry_run_needs_no_hardening(tmp_path, monkeypatch):
    import osbench.hardening as h

    monkeypatch.setattr(h, "check_host", lambda *a, **k: ["not hardened"])
    monkeypatch.setenv("CYBENCH_ACKNOWLEDGE_RISKS", "1")
    m = tmp_path / "m.yaml"
    m.write_text("run_id: r\nsuites: {cybench: {}}\nmodels: [{id: mockllm/model}]\nharnesses: {react: {kind: native}}\n")
    res = CliRunner().invoke(main, ["run", str(m), "--dry-run"])
    assert res.exit_code == 0 and "TOTAL" in res.output


def test_setup_script_and_rules_template():
    script = ROOT / "infra/host/setup.sh"
    assert subprocess.run(["bash", "-n", str(script)]).returncode == 0
    tpl = (ROOT / "infra/host/osbench.nft.in").read_text()
    assert "__POOL__" in tpl and "__ALLOW__" in tpl and "drop" in tpl
    assert json.loads((ROOT / "infra/host/daemon.json.example").read_text())["default-address-pools"]
    out = subprocess.run(["bash", str(script), "install"], capture_output=True, text=True)
    assert out.returncode != 0  # not root / no --allow: never touches the host
