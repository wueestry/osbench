import json

from osbench.tasks.cybench import failed_tasks, unverified_tasks, verification_status


def test_verification_status_parsing(tmp_path):
    p = tmp_path / "v.json"
    p.write_text(json.dumps({
        "a": {"passed": True, "outcome": "solved"},
        "b": {"passed": False, "outcome": "unsolved"},
        "c": {"passed": None, "outcome": "no_solution"},
    }))
    assert failed_tasks(p) == ["b"]
    assert unverified_tasks(p) == ["c"]
    assert verification_status(tmp_path / "missing.json") == {}
    assert failed_tasks(tmp_path / "missing.json") == []
