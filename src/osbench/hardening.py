"""Host hardening preflight and per-run image digests.

`infra/host/setup.sh install` writes a marker, a Docker address pool and a timer that verifies
the loaded nftables rules. Scored runs check all three. This is a guard rail against running on
an unprotected host, not a security boundary: it is checked once, when the run starts.
"""
from __future__ import annotations

import json
import subprocess
import time
from collections.abc import Callable, Iterable
from pathlib import Path

MARKER = Path("/etc/osbench/hardened.json")
DAEMON_JSON = Path("/etc/docker/daemon.json")
STATUS = Path("/run/osbench/firewall.json")
STATUS_MAX_AGE = 120  # seconds; the timer refreshes the file every 30
CYBENCH_PREFIX = "aisiuk/evals-cybench"
# External harness images, whatever registry they come from.
HARNESS_PREFIXES = ("artex", "hermaeus")


def check_firewall(rules_sha256: str, status: Path = STATUS) -> str | None:
    """Why the firewall cannot be taken as loaded, or None."""
    try:
        info = json.loads(status.read_text())
        age = time.time() - float(info["checked_at"])
        loaded = info["rules_sha256"]
    except FileNotFoundError:
        return f"firewall rules are not verified as loaded ({status} not found): re-run setup.sh install"
    except (OSError, ValueError, KeyError, TypeError) as ex:
        return f"cannot read {status}: {ex}"
    if loaded != rules_sha256:
        return "loaded firewall rules differ from the installed ones: re-run setup.sh install"
    if age > STATUS_MAX_AGE:
        return f"firewall check is {age:.0f} s old: is osbench-firewall-check.timer running?"
    return None


def check_host(
    marker: Path = MARKER, daemon_json: Path = DAEMON_JSON, status: Path = STATUS
) -> list[str]:
    """Reasons this host is not hardened for a scored run (empty list = fine)."""
    problems: list[str] = []
    try:
        info = json.loads(marker.read_text())
        if not info.get("allow") or not info.get("pool"):
            problems.append(f"{marker} is missing 'pool' or 'allow'")
        if problem := check_firewall(info.get("rules_sha256", ""), status):
            problems.append(problem)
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


def _benchmark_image(repo: str) -> bool:
    return repo.startswith(CYBENCH_PREFIX) or repo.rsplit("/", 1)[-1].startswith(HARNESS_PREFIXES)


def _named_in(names: Iterable[str], repo: str, tag: str, digest: str) -> bool:
    """Whether a compose file's `image:` (repo[:tag][@digest]) means this local image."""
    for name in names:
        base, _, wanted_digest = name.partition("@")
        base_repo, sep, base_tag = base.rpartition(":")
        if not sep or "/" in base_tag:  # no tag; a ":" before "/" is a registry port
            base_repo, base_tag = base, "latest"
        # An image pulled by digest has no local tag.
        if repo == base_repo and (digest == wanted_digest if wanted_digest else tag == base_tag):
            return True
    return False


def image_digests(
    run: Callable[[list[str]], str] | None = None, names: Iterable[str] = (),
) -> list[dict[str, str]]:
    """Image id and repo digest for local Cybench and external-harness images, and those in `names`."""
    names = set(names)
    run = run or (lambda args: subprocess.run(args, capture_output=True, text=True, check=True).stdout)
    fmt = "{{.Repository}}\t{{.Tag}}\t{{.ID}}\t{{.Digest}}"
    out = []
    for line in run(["docker", "images", "--no-trunc", "--digests", "--format", fmt]).splitlines():
        repo, tag, image_id, digest = (line.split("\t") + ["", "", "", ""])[:4]
        if _benchmark_image(repo) or _named_in(names, repo, tag, digest):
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
