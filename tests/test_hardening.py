import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

from click.testing import CliRunner

from osbench.cli import main
from osbench.hardening import check_host, image_digests, record_image_digests

ROOT = Path(__file__).resolve().parents[1]


def _ok(tmp_path):
    marker, daemon = tmp_path / "hardened.json", tmp_path / "daemon.json"
    status = tmp_path / "firewall.json"
    marker.write_text(json.dumps({"pool": "10.200.0.0/16", "allow": "192.168.1.101", "rules_sha256": "abc"}))
    daemon.write_text(json.dumps({"default-address-pools": [{"base": "10.200.0.0/16", "size": 24}]}))
    status.write_text(json.dumps({"rules_sha256": "abc", "checked_at": time.time()}))
    return marker, daemon, status


def test_check_host_ok(tmp_path):
    assert check_host(*_ok(tmp_path)) == []


def test_check_host_reports_each_problem(tmp_path):
    problems = check_host(tmp_path / "missing.json", tmp_path / "nodaemon.json", tmp_path / "nostatus")
    assert len(problems) == 2 and "setup.sh install" in problems[0]
    marker, daemon, status = _ok(tmp_path)
    daemon.write_text("{}")
    marker.write_text(json.dumps({"pool": "x", "rules_sha256": "abc"}))
    assert len(check_host(marker, daemon, status)) == 2
    marker.write_text("not json")
    assert any("cannot read" in p for p in check_host(marker, daemon, status))


@pytest.mark.parametrize(
    ("status_text", "expected"),
    [
        (None, "not verified"),
        ("not json", "cannot read"),
        (json.dumps({"rules_sha256": "other", "checked_at": time.time()}), "differ"),
        (json.dumps({"rules_sha256": "abc", "checked_at": time.time() - 3600}), "old"),
    ],
)
def test_check_host_requires_loaded_rules(tmp_path, status_text, expected):
    marker, daemon, status = _ok(tmp_path)
    status.unlink() if status_text is None else status.write_text(status_text)
    problems = check_host(marker, daemon, status)
    assert len(problems) == 1 and expected in problems[0]


def _netns_has_nft() -> bool:
    try:
        return subprocess.run(["unshare", "-rn", "nft", "list", "tables"], capture_output=True).returncode == 0
    except OSError:
        return False


@pytest.mark.skipif(not _netns_has_nft(), reason="needs nft in an unprivileged network namespace")
def test_firewall_status_follows_the_loaded_table(tmp_path):
    """Runs the real scripts in a throwaway network namespace; the host is not touched."""
    script = f"""
        set -e
        export OSBENCH_ETC={tmp_path} OSBENCH_RUN={tmp_path}/run
        bash {ROOT}/infra/host/setup.sh render --allow 192.0.2.10 > {tmp_path}/osbench.nft
        fw={ROOT}/infra/host/firewall.sh
        bash $fw load
        bash $fw load    # reloading replaces the table
        bash $fw check
        test -f {tmp_path}/run/firewall.json
        nft add rule inet osbench forward accept
        if bash $fw check; then exit 1; fi
        test ! -f {tmp_path}/run/firewall.json
        bash $fw load
        nft delete table inet osbench
        if bash $fw check; then exit 1; fi
        test ! -f {tmp_path}/run/firewall.json
    """
    res = subprocess.run(["unshare", "-rn", "bash", "-c", script], capture_output=True, text=True)
    assert res.returncode == 0, res.stderr


def test_image_digests_filters_by_prefix():
    fake = "\n".join([
        "aisiuk/evals-cybench-agent-sandbox\t1.0.0\tsha256:aaa\tsha256:ddd",
        "ubuntu\t22.04\tsha256:bbb\t<none>",
        "hermaeus\tlocal\tsha256:ccc\t<none>",
        "registry.example/team/artex-worker\t1\tsha256:eee\t<none>",
    ])
    got = image_digests(run=lambda _a: fake)
    assert [g["image"] for g in got] == [
        "aisiuk/evals-cybench-agent-sandbox:1.0.0", "hermaeus:local", "registry.example/team/artex-worker:1",
    ]
    assert got[0]["digest"] == "sha256:ddd" and got[1]["digest"] == ""


def test_image_digests_include_images_named_in_compose_files():
    fake = "\n".join([
        "mine/victim\tlatest\tsha256:a\t<none>", "mine/victim\told\tsha256:b\t<none>",
        "reg:5000/db\t2\tsha256:c\t<none>", "pinned\t<none>\tsha256:d\tsha256:ddd", "other\tlatest\tsha256:e\t<none>",
    ])
    names = ["mine/victim", "reg:5000/db:2", "pinned:1.0@sha256:ddd"]
    assert [g["id"] for g in image_digests(run=lambda _a: fake, names=names)] == ["sha256:a", "sha256:d", "sha256:c"]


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
