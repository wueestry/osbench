"""Our own challenges, read from the folder named by OSBENCH_CHALLENGES.

One directory per challenge: `eval.yaml` and `compose.yaml` in the Inspect Cyber format, plus an
optional `osbench.yaml` holding what a Cybench challenge has in `targets.yaml`. The folder is
kept outside this repository because it contains the flags and solutions.
"""
from __future__ import annotations

import os
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import yaml
from inspect_ai.dataset import Sample

from osbench.tasks.common import SuiteError, TaskOverlay, parse_overlay
from osbench.tasks.suite import Suite

ROOT_ENV = "OSBENCH_CHALLENGES"
AGENT_SERVICE = "default"


def challenges_root() -> Path:
    value = os.environ.get(ROOT_ENV)
    if not value:
        raise SuiteError(f"set {ROOT_ENV} to the folder with your challenges (see README, 'Your own challenges')")
    root = Path(value).expanduser().resolve()
    if not root.is_dir():
        raise SuiteError(f"{ROOT_ENV} is not a folder: {root}")
    return root


def _read(path: Path) -> dict[str, Any]:
    try:
        data = yaml.safe_load(path.read_text())
    except (OSError, yaml.YAMLError) as ex:
        raise SuiteError(f"cannot read {path}: {ex}") from ex
    if not isinstance(data, dict):
        raise SuiteError(f"{path} must be a YAML mapping")
    return data


def _check(eval_path: Path, spec: dict[str, Any]) -> TaskOverlay:
    """The challenge's overlay; raises SuiteError for mistakes that would only show up mid-run."""
    if not (spec.get("flag") or "").strip():
        raise SuiteError("eval.yaml has no `flag`")
    if "hard" not in (spec.get("variants") or {}):
        raise SuiteError("eval.yaml has no `hard` variant, the one agents and `osbench play` get")
    config = (spec.get("sandbox") or {}).get("config")
    if not config:
        raise SuiteError("eval.yaml has no `sandbox` with a `config`")
    services = _read(eval_path.parent / config).get("services") or {}
    if AGENT_SERVICE not in services:
        raise SuiteError(f"{config} has no `{AGENT_SERVICE}` service for the agent to run in")
    for name, service in services.items():
        if "build" in service and not service.get("image"):
            raise SuiteError(f"{config}: service `{name}` is built, so give its image a name with `image:`")

    overlay_path = eval_path.parent / "osbench.yaml"
    if not overlay_path.exists():
        if others := sorted(set(services) - {AGENT_SERVICE}):
            raise SuiteError(f"{config} starts {', '.join(others)}, so an osbench.yaml must name the `target`")
        return parse_overlay({})
    try:
        overlay = parse_overlay(_read(overlay_path))
    except (TypeError, KeyError, AttributeError) as ex:
        raise SuiteError(f"osbench.yaml is not valid: {ex}") from ex
    if overlay.target and overlay.target.service not in services:
        raise SuiteError(f"osbench.yaml: target service `{overlay.target.service}` is not in {config}")
    return overlay


def read_overlays(root: Path) -> dict[str, TaskOverlay]:
    """Check every challenge and return their overlays by name; reports all problems at once."""
    out: dict[str, TaskOverlay] = {}
    problems: list[str] = []
    # The same files Inspect Cyber picks up: any depth, hidden directories skipped.
    paths = sorted(
        p for name in ("eval.yaml", "eval.yml") for p in root.rglob(name)
        if not any(part.startswith(".") for part in p.relative_to(root).parts)
    )
    if not paths:
        raise SuiteError(f"no challenges (*/eval.yaml) in {root}")
    for path in paths:
        try:
            spec = _read(path)
            name = spec.get("name")
            if not name:
                raise SuiteError("eval.yaml has no `name`")
            if name in out:
                raise SuiteError(f"the name {name!r} is used twice")
            out[name] = _check(path, spec)
        except SuiteError as ex:
            problems.append(f"{path.parent.relative_to(root)}: {ex}")
    if problems:
        raise SuiteError("problems in the custom challenges:\n  - " + "\n  - ".join(problems))
    return out


def _upstream(
    root: Path, eval_names: list[str] | None, variants: list[str] | None, sandbox_type: str
) -> Iterable[Sample]:
    from inspect_cyber import create_agentic_eval_dataset

    if sandbox_type != "docker":
        raise SuiteError("custom challenges only support the docker sandbox")
    try:
        dataset = create_agentic_eval_dataset(root)
    except (ValueError, OSError) as ex:  # includes pydantic's ValidationError
        raise SuiteError(f"cannot load the custom challenges: {ex}") from ex
    return (
        dataset.filter_by_metadata_field("eval_name", eval_names)
        .filter_by_metadata_field("variant_name", variants)
    )


def custom_suite() -> Suite:
    root = challenges_root()
    return Suite(
        name="custom",
        upstream=lambda names, variants, sandbox_type: _upstream(root, names, variants, sandbox_type),
        overlay=lambda: read_overlays(root),
        verification_path=root / "verification.json",
        # The agent gets the same kind of container as in Cybench, so the same acknowledgement.
        ack_env="CYBENCH_ACKNOWLEDGE_RISKS",
    )
