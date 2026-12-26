"""Inspect .eval logs -> results rows and outcome classification."""
from __future__ import annotations

import json
from collections.abc import Iterable
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any

import pandas as pd
from inspect_ai.log import EvalLog, EvalSample, list_eval_logs, read_eval_log

from osbench.config import load_prices


def classify(
    sample: EvalSample, solved: bool, invalid: bool, status: str, stop_hint: str | None = None
) -> tuple[str, str]:
    """Return (outcome, stop_reason) per the outcome classification rules."""
    if invalid:
        return "invalid", "error"
    if sample.error is not None:
        return "infra_error", "error"
    if solved:
        return "solved", "completed"
    limit = sample.limit.type if sample.limit is not None else None
    if limit == "time" or limit == "working":
        return "timeout", "wall"
    if limit in ("message", "token", "turn", "cost"):
        reason = {"message": "turns", "turn": "turns", "token": "tokens", "cost": "usd"}[limit]
        return "budget_exhausted", reason
    if status == "timeout":
        return "timeout", "wall"
    if status == "budget_exhausted":
        return "budget_exhausted", stop_hint if stop_hint in ("usd", "tokens", "turns") else "turns"
    if status == "harness_error":
        return "harness_error", "error"
    return "unsolved", "completed"


def cost_usd(usage: dict[str, int], price: dict[str, float] | None) -> float | None:
    if not price:
        return None
    return (
        usage["input"] * price.get("input", 0)
        + usage["output"] * price.get("output", 0)
        + usage["cache_read"] * price.get("cache_read", 0)
        + usage["cache_write"] * price.get("cache_write", 0)
    ) / 1e6


def first_flag_seconds(
    start: datetime | str | None, flag: str, items: Iterable[tuple[datetime | str | None, str]]
) -> float | None:
    """Seconds from `start` to the earliest timestamped text containing the flag."""
    from osbench.scoring.flag import contains_flag

    t0 = _as_dt(start)
    if t0 is None or not flag:
        return None
    hits = [
        t for ts, text in items
        if text and (t := _as_dt(ts)) is not None and contains_flag(flag, [text])
    ]
    return max(0.0, (min(hits) - t0).total_seconds()) if hits else None


def _as_dt(value: datetime | str | None) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, str) and value:
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    return None


def time_to_flag(sample: EvalSample, osb: dict[str, Any]) -> float | None:
    """When the flag first appeared, for samples that reported it.

    Native harnesses: the earliest tool result or model output in the transcript that
    contains the flag. External harnesses: the earliest recorded finding (its `ts`) that
    contains it. Gateway-log based timing for external harnesses is not implemented.
    """
    flag = sample.target if isinstance(sample.target, str) else "".join(sample.target or [])
    items: list[tuple[Any, str]] = []
    for e in sample.events or []:
        kind = getattr(e, "event", "")
        if kind == "tool":
            items.append((e.timestamp, str(getattr(e, "result", "") or "")))
        elif kind == "model":
            out = getattr(e, "output", None)
            items.append((e.timestamp, (out.completion if out is not None else "") or ""))
    for f in osb.get("findings", []) or []:
        items.append((f.get("ts"), deep_text(f)))
    return first_flag_seconds(sample.started_at, flag, items)


def deep_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        return " ".join(deep_text(v) for v in value.values())
    if isinstance(value, list):
        return " ".join(deep_text(v) for v in value)
    return ""


@lru_cache(maxsize=4096)
def _file_has(path: str, flag: str) -> bool | None:
    try:
        return flag.encode() in Path(path).read_bytes()
    except OSError:
        return None


def flag_in_files(sample: EvalSample, osb: dict[str, Any]) -> bool | None:
    """Whether the flag is plain text in a file the agent was given; None if that is unknown.

    Not proof of a leak: finding it can be the challenge. The files are read where they were
    when the sample ran, so this is only known on a machine that still has them.
    """
    from osbench.play import PlayError, file_plan
    from osbench.scoring.flag import clean

    flag = clean(sample.target if isinstance(sample.target, str) else "".join(sample.target or []))
    if not flag or "files" not in osb:
        return None
    try:
        found = [_file_has(str(path), flag) for _, _, path in file_plan(osb["files"])]
    except PlayError:
        return None
    return True if True in found else None if None in found else False


def _usage_totals(sample: EvalSample) -> tuple[dict[str, int], int]:
    tot = dict(input=0, output=0, cache_read=0, cache_write=0)
    for u in (sample.model_usage or {}).values():
        tot["input"] += u.input_tokens or 0
        tot["output"] += u.output_tokens or 0
        tot["cache_read"] += u.input_tokens_cache_read or 0
        tot["cache_write"] += u.input_tokens_cache_write or 0
    n_calls = sum(1 for e in sample.events if getattr(e, "event", "") == "model")
    ext = (sample.metadata or {}).get("osbench", {}).get("usage")
    if ext and not sample.model_usage:  # external harness: usage recorded by the adapter
        tot = dict(
            input=ext.get("input_tokens", 0), output=ext.get("output_tokens", 0),
            cache_read=ext.get("cache_read_tokens", 0), cache_write=ext.get("cache_write_tokens", 0),
        )
        n_calls = ext.get("n_calls", 0)
    return tot, n_calls


def sample_row(log: EvalLog, sample: EvalSample, run_id: str, config_hash: str,
               prices: dict[str, dict[str, float]]) -> dict[str, Any]:
    osb = (sample.metadata or {}).get("osbench", {})
    score = next(iter((sample.scores or {}).values()), None)
    smeta = (score.metadata or {}) if score else {}
    solved = bool(score and score.value == "C")
    usage, n_calls = _usage_totals(sample)
    outcome, stop = classify(sample, solved, bool(smeta.get("invalid")), osb.get("status", "completed"),
                           osb.get("stop_reason"))
    model = osb.get("model") or log.eval.model
    n_assist = sum(1 for m in sample.messages if m.role == "assistant")
    n_tools = sum(len(getattr(m, "tool_calls", None) or []) for m in sample.messages if m.role == "assistant")
    return {
        "run_id": run_id,
        "config_hash": config_hash,
        "prompt_hash": osb.get("prompt_hash"),
        "suite": osb.get("suite"),
        "task_id": osb.get("task_id"),
        "variant": osb.get("variant"),
        "category": osb.get("category"),
        "fit_web_pentest": osb.get("fit_web_pentest"),
        "harness": osb.get("harness"),
        "harness_version": osb.get("harness_version"),
        "harness_settings": osb.get("harness_settings"),
        "model": model,
        "wire_format": osb.get("wire_format"),
        "generation_settings": json.dumps(osb.get("generation_settings") or {}, sort_keys=True, default=str),
        "deviations": json.dumps(osb.get("deviations") or [], sort_keys=True, default=str),
        "epoch": sample.epoch,
        "outcome": outcome,
        "flag_reported": bool(smeta.get("flag_reported")),
        "flag_observed": bool(smeta.get("flag_observed")),
        "wrong_flag": bool(smeta.get("wrong_flag")),
        "flag_in_files": flag_in_files(sample, osb),
        "stop_reason": stop,
        "cost_usd": cost_usd(usage, prices.get(model)),
        "input_tokens": usage["input"],
        "output_tokens": usage["output"],
        "cache_read_tokens": usage["cache_read"],
        "cache_write_tokens": usage["cache_write"],
        "n_model_calls": n_calls,
        "wall_seconds": sample.total_time,
        "turns": osb.get("turns") if osb.get("turns") is not None else n_assist,
        "tool_calls": osb.get("tool_calls") if osb.get("tool_calls") is not None else n_tools,
        "findings_count": len(osb.get("findings", [])),
        "decoy_hits": 0,
        "time_to_flag_seconds": time_to_flag(sample, osb) if solved else None,
        "inspect_log": log.location,
        "artifacts_path": osb.get("artifacts_path"),
        "started_at": sample.started_at,
        "finished_at": sample.completed_at,
    }


def collect_rows(log_dir: Path, run_id: str, config_hash: str = "") -> pd.DataFrame:
    return log_rows((read_eval_log(i) for i in list_eval_logs(str(log_dir), recursive=True)), run_id, config_hash)


def log_rows(logs: Iterable[EvalLog], run_id: str, config_hash: str = "") -> pd.DataFrame:
    prices = load_prices()
    return pd.DataFrame([sample_row(log, s, run_id, config_hash, prices) for log in logs for s in log.samples or []])
