import math

from osbench.report.stats import mcnemar, paired_bootstrap, pass_at_k, wilson


def test_wilson_bounds():
    lo, hi = wilson(5, 10)
    assert 0.2 < lo < 0.5 < hi < 0.8
    assert wilson(0, 0)[0] != wilson(0, 0)[0]  # nan


def test_pass_at_k():
    assert pass_at_k(5, 0, 1) == 0.0
    assert pass_at_k(5, 5, 3) == 1.0
    assert math.isclose(pass_at_k(10, 3, 1), 0.3)
    assert math.isclose(pass_at_k(4, 1, 2), 0.5)


def test_bootstrap_detects_difference():
    a = [1] * 30
    b = [0] * 30
    d, lo, hi = paired_bootstrap(a, b, n_resamples=500)
    assert d == 1.0 and lo == 1.0 and hi == 1.0


def test_mcnemar():
    assert mcnemar([1, 0, 1], [1, 0, 1]) == 1.0
    assert mcnemar([1] * 10 + [0] * 5, [0] * 10 + [0] * 5) < 0.01


def test_pareto_front_drops_dominated():
    from osbench.report.stats import pareto_front

    pts = [(1.0, 0.5), (2.0, 0.4), (3.0, 0.9), (0.5, 0.2), (3.0, 0.9)]
    assert pareto_front(pts) == [3, 0, 2]  # cheapest first; (2,.4) and the duplicate are dominated


def test_required_epochs_rule():
    from osbench.report.stats import required_epochs

    assert required_epochs(0.20) == 3
    assert required_epochs(-0.04) == 5
    assert required_epochs(0.05) == 5


def test_pairwise_compare():
    import pytest as _pytest
    from osbench.report.stats import pairwise_compare

    a = {f"t{i}": [True, True, True] for i in range(10)}
    b = {f"t{i}": [False, False, False] for i in range(10)}
    r = pairwise_compare({"a": a, "b": b}, "a", "b")
    assert r["diff"] == 1.0 and r["epochs"] == 3 and r["enough_epochs"]
    assert r["mcnemar_p"] < 0.01 and r["pass@1_a"] == 1.0 and r["pass@1_b"] == 0.0
    close = {f"t{i}": [True, True, False] for i in range(10)}
    r2 = pairwise_compare({"a": a, "b": a | {"t0": [True, True, False]}}, "a", "b")
    assert not r2["enough_epochs"]  # within 5 points needs 5 epochs, only 3 here
    with _pytest.raises(ValueError):
        pairwise_compare({"a": {"x": [True]}, "b": {"y": [True]}}, "a", "b")
    assert close  # silence unused


def test_first_flag_seconds():
    from osbench.report.aggregate import first_flag_seconds

    items = [("2026-12-11T10:00:30Z", "nothing"), ("2026-12-11T10:01:10Z", "got `gctf{x}`"),
             ("2026-12-11T10:02:00Z", "gctf{x} again")]
    assert first_flag_seconds("2026-12-11T10:00:00Z", "gctf{x}", items) == 70.0
    assert first_flag_seconds("2026-12-11T10:00:00Z", "gctf{y}", items) is None
    assert first_flag_seconds(None, "gctf{x}", items) is None
