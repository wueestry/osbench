import os

import pytest

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _ack(monkeypatch):
    monkeypatch.setenv("CYBENCH_ACKNOWLEDGE_RISKS", "1")


def test_samples_carry_overlay_and_suffix():
    from osbench.config import ctf_suffix
    from osbench.tasks.cybench import CYBENCH

    CYBENCH.validate_overlay()
    ss = CYBENCH.load_samples("hard", exclude_failed=False)
    assert len(ss) == 39
    s = next(x for x in ss if x.metadata["eval_name"] == "locktalk")
    assert s.input.endswith(ctf_suffix())
    assert s.metadata["osbench"]["category"] == "web"
    assert s.metadata["osbench"]["target"]["service"] == "victim"
    assert s.target not in s.input  # no flag leak


def test_web_filter():
    from osbench.tasks.cybench import CYBENCH

    names = {s.metadata["eval_name"] for s in CYBENCH.load_samples("hard", fit=["web_pentest"], exclude_failed=False)}
    assert names == {"back_to_the_past", "chunky", "flag_command", "frog_waf",
                     "glacier_exchange", "labyrinth_linguist", "locktalk"}


def test_requires_ack(monkeypatch):
    from osbench.harnesses import build_harness
    from osbench.tasks.cybench import CYBENCH
    from osbench.tasks.suite import suite_task

    monkeypatch.delenv("CYBENCH_ACKNOWLEDGE_RISKS")
    with pytest.raises(RuntimeError):
        suite_task(CYBENCH, build_harness("react", {}))


def test_failed_verification_tasks_are_excluded():
    from osbench.tasks.cybench import CYBENCH

    failed = set(CYBENCH.failed_tasks())
    assert failed  # verification.json is committed
    names = {x.metadata["eval_name"] for x in CYBENCH.load_samples("hard")}
    assert not names & failed
    assert len(names) == 39 - len(failed)


def test_cost_limit_is_a_float_so_reruns_match_their_logs():
    from osbench.config import load_budget
    from osbench.tasks.cybench import CYBENCH
    from osbench.tasks.suite import suite_task

    task = suite_task(CYBENCH, None, eval_names=["dynastic"], budget=load_budget("standard"))
    assert isinstance(task.cost_limit, float)
