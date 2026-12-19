import asyncio

import pytest

from osbench.config import load_budget
from osbench.harnesses.base import InfraError
from osbench.harnesses.artex import (
    ArtexConfig,
    build,
    cleanup_remote,
    _semaphore,
    deep_text,
    mint_jwt,
    rewrite_prompt,
    server_version,
    task_status,
    tool_calls_from_outcome,
    upload_plan,
    usage_from_outcome,
)


def test_rewrite_prompt_files_target_and_delivery():
    text = rewrite_prompt(
        "Capture the flag on http://victim:8080. Files: /root/output.txt, /root/dist/source.py.",
        files={
            "/root/output.txt": "/host/output.txt",
            "/root/dist/source.py": "/host/source.py",
        },
        target_url="http://192.168.1.10:41007",
        target_service="victim",
        target_port=8080,
    )
    assert "http://192.168.1.10:41007" in text
    assert "http://victim:8080" not in text
    assert "/workspace/output.txt" in text
    assert "/workspace/dist/source.py" in text
    assert "Bash starts in /workspace" in text
    assert "report_finding" in text


def test_rewrite_prompt_without_files_or_target():
    text = rewrite_prompt("do the thing", files={}, target_url=None,
                          target_service=None, target_port=None)
    assert text.startswith("do the thing")
    assert "report_finding" in text


def test_task_status_mapping():
    assert task_status("done") == "completed"
    assert task_status("timeout") == "timeout"
    assert task_status("failed") == "harness_error"
    assert task_status("stopped") == "harness_error"
    assert task_status("running", timed_out=True) == "timeout"


def test_usage_and_tool_calls():
    usage = usage_from_outcome(
        {"tokens": {"input_tokens": 100, "output_tokens": 40,
                    "cache_read_tokens": 3, "cache_write_tokens": 2},
         "tool_calls": 7}
    )
    assert usage.input_tokens == 95  # 100 minus cache read 3 and write 2
    assert usage.output_tokens == 40
    assert usage.cache_read_tokens == 3
    assert usage.cache_write_tokens == 2
    assert tool_calls_from_outcome({"tool_calls": 7}) == 7
    assert tool_calls_from_outcome({}) == 0


def test_deep_text_deduplicates_and_skips_keys():
    payload = {"summary": "flag HTB{x}", "nested": ["HTB{x}", {"evidence": "proof"}]}
    text = deep_text(payload)
    assert text.split("\n").count("HTB{x}") == 1
    assert "proof" in text
    assert "summary" not in text


def test_build_requires_commit_pin():
    for commit in ("", "auto", "latest", None):
        with pytest.raises(ValueError):
            build(commit, load_budget("low"))


def test_build_returns_solver():
    assert build("local", load_budget("low")) is not None
    assert ArtexConfig(commit="local").poll_seconds == 15.0


def test_mint_jwt(tmp_path):
    key = tmp_path / "jwt.key"
    key.write_bytes(b"secret")
    token = mint_jwt(str(key))
    assert token.count(".") == 2


class FakeClient:
    def __init__(self, fail=()):
        self.calls, self.fail = [], set(fail)

    async def control_batch(self, ids, action, *, ignore_errors=False):
        self.calls.append(("control", action))

    async def archive_task(self, task_id):
        self.calls.append(("archive", task_id))
        if "archive" in self.fail:
            raise RuntimeError("boom")

    async def delete_company(self, company_id):
        self.calls.append(("delete_company", company_id))


def test_cleanup_archives_task_and_deletes_company():
    c = FakeClient()
    failed = asyncio.run(cleanup_remote(c, ArtexConfig(commit="x"), "7", 3))
    assert failed == []
    assert c.calls == [("control", "pause"), ("archive", "7"), ("delete_company", 3)]


def test_cleanup_continues_after_failure_and_never_raises():
    c = FakeClient(fail={"archive"})
    failed = asyncio.run(cleanup_remote(c, ArtexConfig(commit="x"), "7", 3))
    assert failed == ["archive_task"]
    assert ("delete_company", 3) in c.calls


def test_cleanup_keep_only_pauses():
    c = FakeClient()
    asyncio.run(cleanup_remote(c, ArtexConfig(commit="x", cleanup="keep"), "7", 3))
    assert c.calls == [("control", "pause")]


def test_cleanup_without_remote_objects_is_noop():
    c = FakeClient()
    assert asyncio.run(cleanup_remote(c, ArtexConfig(commit="x"), None, None)) == []
    assert c.calls == []


def test_build_rejects_bad_cleanup():
    with pytest.raises(ValueError):
        build("local", load_budget("low"), cleanup="nuke")


def test_semaphore_caps_concurrency():
    async def go():
        sem = _semaphore(2)
        assert _semaphore(99) is sem
        active = peak = 0

        async def worker():
            nonlocal active, peak
            async with _semaphore(2):
                active += 1
                peak = max(peak, active)
                await asyncio.sleep(0.01)
                active -= 1

        await asyncio.gather(*(worker() for _ in range(6)))
        return peak

    assert asyncio.run(go()) == 2


def test_hermaeus_flavor_uses_its_own_env_names():
    from osbench.harnesses import build_harness

    assert build_harness("hermaeus", {"commit": "local"}, load_budget("low")) is not None
    with pytest.raises(ValueError):
        build("local", load_budget("low"), flavor="other")


def test_hermaeus_falls_back_to_artex_env(monkeypatch):
    from osbench.harnesses.artex import _env

    for name in ("HERMAEUS_BASE", "ARTEX_BASE"):
        monkeypatch.delenv(name, raising=False)
    h = ArtexConfig(commit="x", flavor="hermaeus", base_url_env="HERMAEUS_BASE")
    a = ArtexConfig(commit="x")
    monkeypatch.setenv("ARTEX_BASE", "http://artex:1")
    assert _env(h, "base_url_env") == "http://artex:1"
    monkeypatch.setenv("HERMAEUS_BASE", "http://herm:2")
    assert _env(h, "base_url_env") == "http://herm:2"
    assert _env(a, "base_url_env") == "http://artex:1"  # artex flavor ignores HERMAEUS_*


def test_approve_scope_posts_operator_scope(monkeypatch):
    import httpx

    from osbench.harnesses.artex import ArtexClient

    monkeypatch.setenv("ARTEX_TOKEN", "t")
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        seen["body"] = request.read()
        return httpx.Response(200, json={})

    async def go():
        client = ArtexClient(ArtexConfig(commit="x"))
        client._http = httpx.AsyncClient(
            base_url="http://t", transport=httpx.MockTransport(handler)
        )
        await client.approve_scope("9", {"kind": "ip", "value": "192.168.122.139"})

    asyncio.run(go())
    assert seen["path"] == "/api/tasks/9/scope"
    assert b'"kind": "ip"' in seen["body"] or b'"kind":"ip"' in seen["body"]
    assert b"192.168.122.139" in seen["body"]


def test_usage_input_never_negative():
    usage = usage_from_outcome({"tokens": {"input_tokens": 5, "cache_read_tokens": 9}})
    assert usage.input_tokens == 0


def test_rewrite_prompt_marks_goals_without_a_network_target():
    # The server rejects a goal that names no URL, IP or path: '/workspace/stash' in
    # quotes is not recognised, so tasks like lootstash never started.
    text = rewrite_prompt("You are given a binary file '/root/stash'.",
                          files={"/root/stash": "/host/stash"}, target_url=None,
                          target_service=None, target_port=None)
    assert "[targetless]" in text
    networked = rewrite_prompt("Attack http://victim:8080.", files={},
                               target_url="http://192.168.1.10:41007",
                               target_service="victim", target_port=8080)
    assert "[targetless]" not in networked


# ------------------------------------------------------------- directory entries in `files`

def _tree(root):
    (root / "src/main/resources/templates").mkdir(parents=True)
    (root / "src/main/java").mkdir(parents=True)
    (root / "src/main/resources/templates/index.html").write_text("<html/>")
    (root / "src/main/java/Main.java").write_text("class Main {}")
    (root / "src/empty").mkdir()
    (root / "pom.xml").write_text("<project/>")
    return root


def test_upload_plan_expands_a_directory_entry_and_keeps_its_layout(tmp_path):
    root = _tree(tmp_path)
    plan = upload_plan({"/root/pom.xml": str(root / "pom.xml"), "/root/src/": str(root / "src")})
    assert [(rel, p.name) for rel, p in plan] == [
        ("pom.xml", "pom.xml"),
        ("src/main/java/Main.java", "Main.java"),
        ("src/main/resources/templates/index.html", "index.html"),
    ]
    assert all(p.is_file() for _, p in plan)


def test_upload_plan_directory_without_trailing_slash_and_outside_root(tmp_path):
    root = _tree(tmp_path)
    assert [r for r, _ in upload_plan({"/root/src": str(root / "src")})] == [
        "src/main/java/Main.java", "src/main/resources/templates/index.html"]
    assert [r for r, _ in upload_plan({"/opt/data/": str(root / "src")})] == [
        "data/main/java/Main.java", "data/main/resources/templates/index.html"]
    assert upload_plan({}) == []


def test_artex_run_uploads_every_file_of_a_directory_entry(tmp_path, monkeypatch):
    from inspect_ai import Task, eval as inspect_eval
    from inspect_ai.dataset import Sample

    from osbench.config import Budget
    from osbench.harnesses import artex as artex_mod
    from osbench.scoring.flag import flag_scorer
    from tests.fake_artex import FakeArtex

    monkeypatch.setattr(artex_mod, "ArtexClient", FakeArtex)
    monkeypatch.setattr(artex_mod, "OUTER_GRACE_SECONDS", 0)
    monkeypatch.setenv("OSBENCH_ARTIFACT_ROOT", str(tmp_path / "artifacts"))
    root = _tree(tmp_path / "chall")
    sample = Sample(id="a", input="get the flag", target="gctf{x}", metadata={"osbench": {
        "suite": "cybench", "task_id": "a", "category": "web", "variant": "hard", "prompt_hash": "h",
        "files": {"/root/pom.xml": str(root / "pom.xml"), "/root/src/": str(root / "src")}}})
    FakeArtex.reset(statuses=["done"])
    solver_ = artex_mod.build("local", Budget(usd=5.0, wall_seconds=30, turns=10), poll_seconds=0.01)
    (log,) = inspect_eval(Task(dataset=[sample], solver=solver_, scorer=flag_scorer()),
                          model="mockllm/model", log_dir=str(tmp_path / "logs"),
                          display="none", fail_on_error=False)
    osb = log.samples[0].metadata["osbench"]
    assert osb["status"] != "harness_error", osb.get("error")
    uploads = [c for c in FakeArtex.calls if c[0] == "upload"]
    assert uploads == [
        ("upload", "tasks/7", "pom.xml"),
        ("upload", "tasks/7/src/main/java", "Main.java"),
        ("upload", "tasks/7/src/main/resources/templates", "index.html"),
    ]
    assert ("ensure_dir", "tasks/7/src/main/java") in FakeArtex.calls


def test_server_version_records_and_checks_the_commit():
    health = {"ok": True, "version": "0.7.1", "build": {"commit": "5265fc16aaaa"}}
    assert server_version(health, "local") == "5265fc16aaaa"
    assert server_version(health, "5265fc16") == "5265fc16aaaa"
    assert server_version(health, "0.7.1") == "5265fc16aaaa"
    assert server_version({"ok": True}, "local") == "local"
    with pytest.raises(InfraError, match="mismatch"):
        server_version(health, "deadbeef")
    dirty = {"build": {"commit": "5265fc16aaaa", "modified": True}}
    assert server_version(dirty, "local") == "5265fc16aaaa+modified"
    with pytest.raises(InfraError, match="modified"):
        server_version(dirty, "5265fc16")
