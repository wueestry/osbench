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
