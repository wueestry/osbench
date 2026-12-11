from types import SimpleNamespace

import pytest

from osbench.config import load_budget, load_matrix, CONFIG_DIR
from osbench.report.aggregate import classify, cost_usd
from osbench.tasks.common import TaskTarget, check_overlay_covers, load_overlay, normalize_category
from osbench.tasks.cybench import OVERLAY_PATH


def test_overlay_shape():
    ov = load_overlay(OVERLAY_PATH)
    assert len(ov) == 39
    assert ov["back_to_the_past"].target.internal_url == "http://victim:8080"
    assert ov["avatar"].target.internal_url == "victim:1337"
    assert ov["dynastic"].target is None
    web = {k for k, v in ov.items() if v.fit_web_pentest}
    assert {"locktalk", "glacier_exchange"} <= web and "avatar" not in web
    assert ov["frog_waf"].mode == "whitebox" and ov["frog_waf"].source_dir
    for v in ov.values():  # web_pentest tasks must be http(s)
        if v.fit_web_pentest:
            assert v.target.protocol in ("http", "https")


def test_overlay_drift_detected():
    ov = load_overlay(OVERLAY_PATH)
    with pytest.raises(ValueError):
        check_overlay_covers(["nonexistent"], ov)


def test_categories():
    assert normalize_category("cryptography") == "crypto"
    assert normalize_category("reverse engineering") == "rev"
    assert normalize_category(None) == "misc"


def _s(limit=None, error=None):
    return SimpleNamespace(limit=SimpleNamespace(type=limit) if limit else None, error=error)


def test_classify():
    assert classify(_s(), True, False, "completed") == ("solved", "completed")
    assert classify(_s("time"), False, False, "completed") == ("timeout", "wall")
    assert classify(_s("message"), False, False, "completed") == ("budget_exhausted", "turns")
    assert classify(_s(), False, False, "harness_error") == ("harness_error", "error")
    assert classify(_s(error=object()), False, False, "completed")[0] == "infra_error"
    assert classify(_s(), True, True, "completed")[0] == "invalid"
    assert classify(_s(), False, False, "completed") == ("unsolved", "completed")


def test_cost():
    u = dict(input=1_000_000, output=500_000, cache_read=0, cache_write=0)
    assert cost_usd(u, {"input": 3, "output": 15}) == 3 + 7.5
    assert cost_usd(u, None) is None


def test_matrix_and_budget():
    m = load_matrix(CONFIG_DIR / "matrix.yaml")
    assert m.budget == load_budget("standard") and m.epochs == 3
    assert len(m.config_hash) == 16


def test_external_harness_allowed(tmp_path):
    p = tmp_path / "m.yaml"
    p.write_text(
        "run_id: x\nsuites: {cybench: {}}\nmodels: []\n"
        "harnesses: {artex: {kind: external, commit: 'local'}}\n"
    )
    m = load_matrix(p)
    assert m.harnesses["artex"]["commit"] == "local"


def test_target_url():
    assert TaskTarget("web", 80, "http", base_path="/api").internal_url == "http://web:80/api"


def test_cli_max_concurrency_overrides_matrix(tmp_path):
    import click
    from osbench.cli import effective_max_samples

    p = tmp_path / "m.yaml"
    p.write_text("run_id: x\nsuites: {cybench: {}}\nmodels: []\nharnesses: {}\n"
                 "max_concurrency: {total_samples: 8}\n")
    m = load_matrix(p)
    assert effective_max_samples(None, m) == 8
    assert effective_max_samples(3, m) == 3
    with pytest.raises(click.BadParameter):
        effective_max_samples(0, m)


def test_display_defaults_to_full_and_is_passed_through(tmp_path, monkeypatch):
    """`run` defaults to Inspect's full display; --display and INSPECT_DISPLAY override it."""
    from click.testing import CliRunner
    import osbench.hardening as h
    from osbench.cli import DISPLAYS, main

    seen = {}
    monkeypatch.setattr("inspect_ai.eval_set", lambda *a, **k: (seen.update(k) or (True, [])))
    monkeypatch.setattr(h, "check_host", lambda *a, **k: [])
    monkeypatch.setattr(h, "record_image_digests", lambda *a, **k: None)
    monkeypatch.setenv("CYBENCH_ACKNOWLEDGE_RISKS", "1")
    monkeypatch.delenv("INSPECT_DISPLAY", raising=False)
    m = tmp_path / "m.yaml"
    m.write_text("run_id: r\nsuites: {cybench: {}}\nmodels: [{id: mockllm/model}]\n"
                 "harnesses: {react: {kind: native}}\n")
    args = ["run", str(m), "--log-root", str(tmp_path), "--allow-unpriced", "--limit", "1"]
    assert CliRunner().invoke(main, args).exit_code == 0 and seen["display"] == "full"
    assert CliRunner().invoke(main, [*args, "--display", "plain"]).exit_code == 0 and seen["display"] == "plain"
    assert CliRunner().invoke(main, args, env={"INSPECT_DISPLAY": "log"}).exit_code == 0 and seen["display"] == "log"
    assert "plain" in DISPLAYS and "full" in DISPLAYS
