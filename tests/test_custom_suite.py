import shutil

import pandas as pd
import pytest
import yaml
from click.testing import CliRunner

from osbench import play
from osbench.cli import main
from osbench.config import CONFIG_DIR
from osbench.report.render import exclusion_lines
from osbench.tasks.common import SuiteError
from osbench.tasks.custom import custom_suite
from osbench.tasks.suite import compose_images

EXAMPLES = CONFIG_DIR.parent / "examples" / "challenges"


@pytest.fixture
def root(tmp_path, monkeypatch):
    shutil.copytree(EXAMPLES, tmp_path / "c", ignore=shutil.ignore_patterns("verification.json"))
    monkeypatch.setenv("OSBENCH_CHALLENGES", str(tmp_path / "c"))
    monkeypatch.setenv("CYBENCH_ACKNOWLEDGE_RISKS", "1")
    monkeypatch.setattr("osbench.cli._load_dotenv", lambda: None)
    return tmp_path / "c"


def edit(path, change):
    data = yaml.safe_load(path.read_text())
    change(data)
    path.write_text(yaml.safe_dump(data))


def test_the_example_loads_like_a_cybench_task(root):
    [s] = custom_suite().load_samples()
    osb = s.metadata["osbench"]
    assert (osb["suite"], osb["task_id"], osb["category"], osb["fit_web_pentest"]) == ("custom", "leaky_notes", "web", True)
    assert osb["target"]["internal_url"] == "http://victim:8080"
    assert set(osb["files"]) == {"/root/api.txt"}  # not the solution
    assert s.target not in s.input
    assert "osbench-example/leaky_notes-victim:latest" in compose_images([s])
    [solution] = custom_suite().load_samples("solution")
    assert "/root/solution.sh" in solution.metadata["osbench"]["files"]
    [c] = play.load_challenges(custom_suite())
    assert c.name == "leaky_notes" and c.flag not in repr(c)


def test_files_only_challenge_needs_no_osbench_yaml(root):
    d = root / "leaky_notes"
    (d / "osbench.yaml").unlink()
    edit(d / "compose.yaml", lambda c: (c["services"].pop("victim"), c["services"]["default"].pop("depends_on")))
    [s] = custom_suite().load_samples()
    assert s.metadata["osbench"]["target"] is None


def _drop(*keys):
    def change(d):
        for k in keys[:-1]:
            d = d[k]
        del d[keys[-1]]
    return change


@pytest.mark.parametrize("file, change, message", [
    ("eval.yaml", _drop("flag"), "no `flag`"),
    ("eval.yaml", _drop("name"), "no `name`"),
    ("eval.yaml", _drop("variants", "hard"), "no `hard` variant"),
    ("eval.yaml", _drop("sandbox"), "no `sandbox`"),
    ("compose.yaml", _drop("services", "default"), "no `default` service"),
    ("compose.yaml", _drop("services", "victim", "image"), "give its image a name"),
    ("compose.yaml", _drop("services", "victim"), "target service `victim` is not in"),
    ("osbench.yaml", _drop("target", "port"), "osbench.yaml is not valid"),
    ("eval.yaml", lambda d: d["files"].update({"/root/x": "resources/missing"}), "Path not found"),
])
def test_mistakes_are_explained(root, file, change, message):
    edit(root / "leaky_notes" / file, change)
    r = CliRunner().invoke(main, ["play", "--suite", "custom"])
    assert r.exit_code == 1 and message in r.output and "Traceback" not in r.output


def test_all_problems_are_listed_at_once(root):
    shutil.copytree(root / "leaky_notes", root / "copy")
    shutil.copytree(root / "leaky_notes", root / "third")
    (root / "third" / "osbench.yaml").unlink()
    edit(root / "third" / "eval.yaml", lambda d: d.update(name="third"))
    with pytest.raises(SuiteError) as ex:
        custom_suite().overlay()
    assert "used twice" in str(ex.value) and "third: compose.yaml starts victim" in str(ex.value)


def test_folder_must_be_set_and_exist(root, monkeypatch, tmp_path):
    for value in ("", str(tmp_path / "missing"), str(tmp_path / "empty")):
        (tmp_path / "empty").mkdir(exist_ok=True)
        monkeypatch.setenv("OSBENCH_CHALLENGES", value)
        r = CliRunner().invoke(main, ["verify", "custom"])
        assert r.exit_code == 1 and ("OSBENCH_CHALLENGES" in r.output or "no challenges" in r.output)


def test_report_works_without_the_challenge_folder(root, monkeypatch):
    df = pd.DataFrame({"suite": ["custom"], "outcome": ["solved"], "harness": ["h"], "wire_format": ["w"]})
    assert "- custom tasks never verified: leaky_notes" in exclusion_lines(df)
    monkeypatch.delenv("OSBENCH_CHALLENGES")
    assert any(l.startswith("- custom verification status not available") for l in exclusion_lines(df))


def test_run_warns_about_unverified_challenges_and_records_images(root, tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr("inspect_ai.eval_set", lambda task, **kw: (True, []))
    monkeypatch.setattr("osbench.hardening.record_image_digests", lambda d, names=(): seen.append(set(names)))
    m = tmp_path / "m.yaml"
    m.write_text("run_id: r\nsuites: {custom: {}}\nmodels: [{id: mockllm/model}]\nharnesses: {react: {kind: native}}\n")
    r = CliRunner().invoke(main, ["run", str(m), "--log-root", str(tmp_path / "l"), "--allow-unhardened", "--allow-unpriced"])
    assert r.exit_code == 0, r.output
    assert "never verified: leaky_notes" in r.output
    assert "osbench-example/leaky_notes-victim:latest" in seen[-1]
