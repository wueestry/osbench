"""Strix adapter (external harness, SPEC §5.4).

Deferred vs spec: no `--max-budget-usd`, no gateway virtual keys (usage comes from Strix's
own run.json). The LLM endpoint is configured directly (see StrixConfig).
Items still marked ⚠ VERIFY in the spec (run.json schema, vulnerabilities.json shape) are parsed
defensively; confirm them in the M0 spike.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
import shutil
import signal
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from inspect_ai.model import ModelOutput, get_model
from inspect_ai.solver import Generate, Solver, TaskState, solver

from osbench.config import CONFIG_DIR, Budget, sha256_text
from osbench.harnesses.base import HarnessResult, InfraError, SampleContext, Status, Usage
from osbench.net.docker_net import resolve_compose_network

logger = logging.getLogger(__name__)

ARTIFACT_ROOT_ENV = "OSBENCH_ARTIFACT_ROOT"
OK_EXIT_CODES = {0, 2}  # 2 = findings found
PASSTHROUGH_ENV = ("PATH", "HOME", "USER", "DOCKER_HOST", "XDG_RUNTIME_DIR", "XDG_CONFIG_HOME", "LANG", "TERM")
MAX_TEXT = 200_000


@dataclass
class StrixConfig:
    version: str
    scan_mode: str = "standard"
    binary: str = "strix"
    max_concurrency: int = 2
    sigint_grace: float = 30.0
    llm_model: str | None = None  # override STRIX_LLM (e.g. a gateway alias); default: the cell's model
    llm_api_base: str | None = None
    llm_api_key_env: str = "LLM_API_KEY"  # env var on the host holding the key


# ---------------------------------------------------------------- pure helpers

def wrapper_text() -> str:
    return (CONFIG_DIR / "prompts" / "strix_wrapper.md").read_text().strip()


def build_instruction(prompt: str) -> str:
    return f"{prompt.rstrip()}\n\n{wrapper_text()}\n"


def build_command(cfg: StrixConfig, target: str, instruction_file: Path, budget: Budget,
                  extra_targets: list[str] | None = None) -> list[str]:
    cmd = [cfg.binary, "-n", "-t", target]
    for t in extra_targets or []:
        cmd += ["-t", t]
    cmd += [
        "--instruction-file", str(instruction_file),
        "-m", cfg.scan_mode,
        "--max-turns", str(budget.turns),
    ]
    return cmd


def build_env(cfg: StrixConfig, run_id: str, model: str, network: str | None) -> dict[str, str]:
    env = {k: os.environ[k] for k in PASSTHROUGH_ENV if k in os.environ}
    env.update(
        STRIX_LLM=cfg.llm_model or model,
        STRIX_RUN_ID=run_id,
        STRIX_NO_UPDATE_CHECK="1",
        STRIX_TELEMETRY="false",
    )
    if network:
        env["STRIX_DOCKER_SANDBOX_NETWORK"] = network
    if cfg.llm_api_base:
        env["LLM_API_BASE"] = cfg.llm_api_base
    key = os.environ.get(cfg.llm_api_key_env)
    if key:
        env["LLM_API_KEY"] = key
    return env


def classify_status(returncode: int | None, timed_out: bool) -> Status:
    if timed_out:
        return "timeout"
    return "completed" if returncode in OK_EXIT_CODES else "harness_error"


def find_run_dir(scratch: Path) -> Path | None:
    runs = scratch / "strix_runs"
    if not runs.is_dir():
        return None
    dirs = [d for d in runs.iterdir() if d.is_dir()]
    return max(dirs, key=lambda d: d.stat().st_mtime) if dirs else None


def _read(p: Path) -> str:
    try:
        return p.read_text(errors="replace")[:MAX_TEXT]
    except OSError:
        return ""


def load_findings(run_dir: Path) -> list[dict[str, Any]]:
    """Normalize vulnerabilities.json to [{title, severity, location, evidence}]."""
    p = run_dir / "vulnerabilities.json"
    if not p.exists():
        return []
    try:
        data = json.loads(p.read_text())
    except json.JSONDecodeError:
        return []
    if isinstance(data, dict):
        data = data.get("vulnerabilities") or data.get("findings") or []
    out = []
    for v in data if isinstance(data, list) else []:
        if not isinstance(v, dict):
            continue
        out.append({
            "title": v.get("title") or v.get("name") or "",
            "severity": str(v.get("severity", "")).lower(),
            "location": v.get("endpoint") or v.get("target") or v.get("location") or "",
            "evidence": v.get("poc") or v.get("evidence") or v.get("description") or "",
        })
    return out


_USAGE_KEYS = {
    "input_tokens": ("input_tokens", "prompt_tokens"),
    "output_tokens": ("output_tokens", "completion_tokens"),
    "cache_read_tokens": ("cache_read_tokens", "cached_tokens", "cache_read_input_tokens"),
    "cache_write_tokens": ("cache_write_tokens", "cache_creation_input_tokens"),
    "n_calls": ("n_calls", "requests", "llm_calls", "calls"),
}


def parse_usage(run_json: Path) -> Usage:
    """Sum token counters found anywhere in run.json. ⚠ VERIFY schema in M0; tolerant by design."""
    try:
        data = json.loads(run_json.read_text())
    except (OSError, json.JSONDecodeError):
        return Usage()
    totals = dict.fromkeys(_USAGE_KEYS, 0)

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            for field, names in _USAGE_KEYS.items():
                for n in names:
                    if isinstance(node.get(n), (int, float)) and not isinstance(node.get(n), bool):
                        totals[field] += int(node[n])
                        break
            for v in node.values():
                if isinstance(v, (dict, list)):
                    walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(data)
    return Usage(**totals)


def collect_result(run_dir: Path | None, status: Status, wall: float, version: str,
                   stdout_log: Path | None = None) -> HarnessResult:
    if run_dir is None:
        return HarnessResult("", status=status if status != "completed" else "harness_error",
                             wall_seconds=wall, harness_version=version,
                             observed_paths=[stdout_log] if stdout_log else [])
    report = _read(run_dir / "penetration_test_report.md")
    reported = [report] if report else []
    vdir = run_dir / "vulnerabilities"
    if vdir.is_dir():
        reported += [_read(p) for p in sorted(vdir.glob("*.md"))]
    vj = _read(run_dir / "vulnerabilities.json")
    if vj:
        reported.append(vj)
    findings = load_findings(run_dir)
    observed = [run_dir] + ([stdout_log] if stdout_log else [])
    return HarnessResult(
        final_text=report or "\n\n".join(reported),
        reported_texts=reported,
        observed_paths=observed,
        status=status,
        usage=parse_usage(run_dir / "run.json"),
        wall_seconds=wall,
        findings=findings,
        harness_version=version,
        native_log=run_dir,
    )


# ---------------------------------------------------------------- process control

async def _remove_leftovers(run_id: str) -> None:
    proc = await asyncio.create_subprocess_exec(
        "docker", "ps", "-aq", "--filter", f"label=strix-run-id={run_id}",
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
    )
    out, _ = await proc.communicate()
    ids = out.decode().split()
    if ids:
        rm = await asyncio.create_subprocess_exec(
            "docker", "rm", "-f", *ids,
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
        )
        await rm.wait()


async def _terminate(proc: asyncio.subprocess.Process, grace: float) -> None:
    """SIGINT, wait `grace`, then SIGKILL the whole process group (§5.4.6)."""
    with contextlib.suppress(ProcessLookupError):
        os.killpg(proc.pid, signal.SIGINT)
    try:
        await asyncio.wait_for(proc.wait(), grace)
    except asyncio.TimeoutError:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)
        await proc.wait()


_semaphores: dict[int, asyncio.Semaphore] = {}


def _semaphore(limit: int) -> asyncio.Semaphore:
    """One semaphore per running event loop (cap on concurrent Strix samples)."""
    key = id(asyncio.get_running_loop())
    return _semaphores.setdefault(key, asyncio.Semaphore(limit))


# ---------------------------------------------------------------- harness

class StrixHarness:
    name = "strix"
    _preflight_done = False

    def __init__(self, cfg: StrixConfig):
        self.cfg = cfg

    async def preflight(self) -> None:
        if StrixHarness._preflight_done:
            return
        if not shutil.which(self.cfg.binary):
            raise InfraError(f"{self.cfg.binary!r} not found on PATH")
        proc = await asyncio.create_subprocess_exec(
            self.cfg.binary, "--version",
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
            env={**build_env(self.cfg, "preflight", "", None)},
        )
        out, _ = await proc.communicate()
        text = out.decode().strip()
        if self.cfg.version not in text:
            raise InfraError(f"strix version mismatch: pinned {self.cfg.version!r}, got {text!r}")
        StrixHarness._preflight_done = True  # sandbox image must be pulled during setup, not here

    async def run(self, ctx: SampleContext, network: str | None = None) -> HarnessResult:
        if ctx.target is None:
            raise ValueError("Strix needs a network target; task has none (fit.web_pentest=false)")
        ctx.scratch_dir.mkdir(parents=True, exist_ok=True)
        instruction = ctx.scratch_dir / "instruction.md"
        instruction.write_text(build_instruction(ctx.prompt))
        run_id = f"osb-{ctx.sample_id}-{ctx.epoch}-{sha256_text(str(ctx.scratch_dir))[:6]}"
        extra = [str(ctx.source_dir)] if ctx.source_dir else []
        cmd = build_command(self.cfg, ctx.target.internal_url, instruction, ctx.budget, extra)
        env = build_env(self.cfg, run_id, ctx.model, network)
        stdout_log = ctx.scratch_dir / "strix.stdout.log"
        deadline = ctx.wall_seconds or ctx.budget.wall_seconds
        timed_out = False
        t0 = time.monotonic()
        async with _semaphore(self.cfg.max_concurrency):
            with open(stdout_log, "wb") as log:
                proc = await asyncio.create_subprocess_exec(
                    *cmd, cwd=ctx.scratch_dir, env=env, stdout=log, stderr=asyncio.subprocess.STDOUT,
                    start_new_session=True,
                )
                try:
                    await asyncio.wait_for(proc.wait(), deadline)
                except asyncio.TimeoutError:
                    timed_out = True
                    await _terminate(proc, self.cfg.sigint_grace)
                except BaseException:  # cancellation: never leave the process group behind
                    await _terminate(proc, 5)
                    raise
                finally:
                    await _remove_leftovers(run_id)
        wall = time.monotonic() - t0
        status = classify_status(proc.returncode, timed_out)
        return collect_result(find_run_dir(ctx.scratch_dir), status, wall, self.cfg.version, stdout_log)


# ---------------------------------------------------------------- Inspect solver

def _stage_source(source_files: list[list[str]], dest: Path) -> Path | None:
    """Copy whitebox files to a private dir (Strix mounts directories writable)."""
    if not source_files:
        return None
    for rel, src in source_files:
        out = dest / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, out)
    return dest


@solver
def strix_adapter(cfg: StrixConfig, budget: Budget) -> Solver:
    from inspect_ai.util import sandbox

    harness = StrixHarness(cfg)

    async def solve(state: TaskState, generate: Generate) -> TaskState:
        model_id = str(get_model())
        osb = state.metadata.setdefault("osbench", {})
        tgt_meta = osb.get("target")
        if not tgt_meta:
            raise ValueError(f"{osb.get('task_id')}: no network target; Strix cannot run it")
        from osbench.tasks.common import TaskTarget

        target = TaskTarget(**{k: v for k, v in tgt_meta.items() if k in TaskTarget.__dataclass_fields__})
        osb.update(
            harness=f"strix[{cfg.scan_mode}]" if cfg.scan_mode != "standard" else "strix",
            harness_version=cfg.version,
            harness_settings={"scan_mode": cfg.scan_mode},
            model=model_id,
            wire_format="litellm",
            wrapper_hash=sha256_text(wrapper_text()),
        )

        await harness.preflight()
        conn = await sandbox().connection()
        if not conn.container:
            raise InfraError("sandbox exposes no container name")
        network = await resolve_compose_network(conn.container, target.service)
        target.compose_network = network
        osb["compose_network"] = network

        root = Path(os.environ.get(ARTIFACT_ROOT_ENV, "logs")) / "artifacts" / "strix"
        scratch = root / f"{state.uuid}"
        source_dir = _stage_source(osb.get("source_files") or [], scratch / "source") if osb.get("mode") == "whitebox" else None
        ctx = SampleContext(
            prompt=state.input_text, budget=budget, scratch_dir=scratch, sample_id=str(state.sample_id),
            epoch=state.epoch, target=target, source_dir=source_dir, model=model_id,
        )
        result = await harness.run(ctx, network=network)

        state.output = ModelOutput.from_content(model_id, result.final_text)
        meta = result.to_metadata()
        meta.pop("final_text")
        osb.update(
            status=result.status,
            wall_seconds=result.wall_seconds,
            usage=meta["usage"],
            findings=result.findings,
            reported_texts=result.reported_texts,
            observed_paths=meta["observed_paths"],
            artifacts_path=str(scratch),
            turns=result.turns,
            tool_calls=result.tool_calls,
        )
        return state

    return solve


def build(version: str, scan_mode: str = "standard", budget: Budget | None = None, **cfg: Any) -> Solver:
    if version in ("", "auto", "latest", None):
        raise ValueError(f"strix version must be an exact pin, got {version!r} (SPEC §5.4)")
    if budget is None:
        raise ValueError("strix needs a budget (wall time / turns)")
    allowed = {k: v for k, v in cfg.items() if k in StrixConfig.__dataclass_fields__}
    return strix_adapter(StrixConfig(version=version, scan_mode=scan_mode, **allowed), budget)
