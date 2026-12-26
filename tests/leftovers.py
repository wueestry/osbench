"""Snapshot Docker (and optionally ARTEX) state to prove a run cleaned up after itself."""
from __future__ import annotations

import json
import os
import subprocess
import urllib.request
from contextlib import contextmanager
from typing import Iterator

# Names the benchmark creates: Inspect sandboxes, `osbench play` and the ARTEX/Hermaeus per-task containers.
PREFIXES = ("inspect-", "osbench-play-", "hermaeus-task-", "hermaeus-worker-", "hermaeus-egress-")


def _docker(*args: str) -> set[str]:
    out = subprocess.run(["docker", *args], capture_output=True, text=True, check=True).stdout
    return {line for line in out.splitlines() if line.startswith(PREFIXES)}


def docker_state() -> dict[str, set[str]]:
    return {
        "containers": _docker("ps", "-a", "--format", "{{.Names}}"),
        "networks": _docker("network", "ls", "--format", "{{.Name}}"),
        "volumes": _docker("volume", "ls", "--format", "{{.Name}}"),
    }


def artex_state() -> dict[str, set[str]] | None:
    """Tasks that are not archived and companies, via the REST API; None when not configured."""
    base, token = os.environ.get("ARTEX_BASE"), os.environ.get("ARTEX_TOKEN")
    if not (base and token):
        return None

    def get(path: str):
        req = urllib.request.Request(base.rstrip("/") + path, headers={"Authorization": f"Bearer {token}"})
        return json.load(urllib.request.urlopen(req, timeout=15))

    tasks = get("/api/tasks")
    tasks = tasks.get("tasks", tasks) if isinstance(tasks, dict) else tasks
    return {
        "tasks": {str(t["id"]) for t in tasks or [] if t.get("status") != "archived"},
        "companies": {str(c["id"]) for c in get("/api/companies") or []},
    }


@contextmanager
def assert_no_leftovers(check_artex: bool = False) -> Iterator[None]:
    before = docker_state()
    before_artex = artex_state() if check_artex else None
    yield
    after = docker_state()
    leaked = {k: sorted(after[k] - before[k]) for k in after if after[k] - before[k]}
    if before_artex is not None:
        now = artex_state() or {}
        leaked.update({f"artex_{k}": sorted(now[k] - before_artex[k]) for k in now if now[k] - before_artex[k]})
    assert not leaked, f"run left resources behind: {leaked}"
