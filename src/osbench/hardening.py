"""Host hardening preflight and per-run image digests.

`infra/host/setup.sh install` writes a marker and a Docker address pool; scored runs check
for both. This is a guard rail against forgetting the setup, not a security boundary: the
marker proves the script ran, not that the rules are still loaded.
"""
from __future__ import annotations

import json
import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path

MARKER = Path("/etc/osbench/hardened.json")
DAEMON_JSON = Path("/etc/docker/daemon.json")
IMAGE_PREFIXES = ("aisiuk/evals-cybench", "hermaeus", "ghcr.io/wueestry/hermaeus")


def check_host(marker: Path = MARKER, daemon_json: Path = DAEMON_JSON) -> list[str]:
    """Reasons this host is not hardened for a scored run (empty list = fine)."""
    problems: list[str] = []
    try:
        info = json.loads(marker.read_text())
        if not info.get("allow") or not info.get("pool"):
            problems.append(f"{marker} is missing 'pool' or 'allow'")
    except FileNotFoundError:
        problems.append(f"{marker} not found: run `sudo infra/host/setup.sh install --allow <gateway ips>`")
    except (OSError, ValueError) as ex:
        problems.append(f"cannot read {marker}: {ex}")
    try:
        pools = json.loads(daemon_json.read_text()).get("default-address-pools")
        if not pools:
            problems.append(f"{daemon_json} has no default-address-pools (Docker may reuse LAN ranges)")
    except (OSError, ValueError) as ex:
        problems.append(f"cannot read {daemon_json}: {ex}")
    return problems


def image_digests(
    prefixes: Sequence[str] = IMAGE_PREFIXES,
    run: Callable[[list[str]], str] | None = None,
) -> list[dict[str, str]]:
    """Image id and repo digest for local images whose repository starts with a prefix."""
    run = run or (lambda args: subprocess.run(args, capture_output=True, text=True, check=True).stdout)
    fmt = "{{.Repository}}\t{{.Tag}}\t{{.ID}}\t{{.Digest}}"
    out = []
    for line in run(["docker", "images", "--no-trunc", "--digests", "--format", fmt]).splitlines():
        repo, tag, image_id, digest = (line.split("\t") + ["", "", "", ""])[:4]
        if any(repo.startswith(p) for p in prefixes):
            out.append({"image": f"{repo}:{tag}", "id": image_id, "digest": digest.replace("<none>", "")})
    return sorted(out, key=lambda d: d["image"])


def record_image_digests(run_dir: Path, **kw) -> Path | None:
    """Write run_dir/images.json; returns None (and warns nothing) when docker is unavailable."""
    try:
        data = image_digests(**kw)
    except (OSError, subprocess.CalledProcessError):
        return None
    run_dir.mkdir(parents=True, exist_ok=True)
    path = run_dir / "images.json"
    path.write_text(json.dumps(data, indent=2) + "\n")
    return path
