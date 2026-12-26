import json
from dataclasses import replace

from osbench.tasks.cybench import CYBENCH


def test_verification_status_parsing(tmp_path):
    p = tmp_path / "v.json"
    p.write_text(json.dumps({
        "a": {"passed": True, "outcome": "solved"},
        "b": {"passed": False, "outcome": "unsolved"},
        "c": {"passed": None, "outcome": "no_solution"},
    }))
    suite = replace(CYBENCH, verification_path=p)
    assert suite.failed_tasks() == ["b"]
    assert suite.unverified_tasks() == ["c"]
    missing = replace(CYBENCH, verification_path=tmp_path / "missing.json")
    assert missing.verification() == {}
    assert missing.failed_tasks() == []
