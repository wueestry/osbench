"""Terminal progress line for `osbench run`.

Inspect's `plain` display (the default, see `cli.display_option`) redraws one status line in
place, which is invisible when output is piped or the terminal does not repaint, so a long
run looks hung. This prints a plain line whenever a sample finishes and a heartbeat every
`HEARTBEAT` seconds while samples run:

    [osbench 00:12:40] 14/111 samples done (5 solved, 1 errors), 8 running, $0.21

Cost uses `configs/prices.yaml`; it is omitted for a model without a price. The counters
live in one process-wide `Progress`; Inspect runs the eval in-process, so hooks see every
sample.
"""

from __future__ import annotations

import sys
import threading
import time
from typing import Any, Callable, TextIO

from inspect_ai.hooks import Hooks, SampleEnd, SampleStart, TaskStart, hooks

HEARTBEAT = 60.0


def _solved(scores: dict[str, Any] | None) -> bool:
    return any(getattr(s, "value", None) in ("C", 1, 1.0, True) for s in (scores or {}).values())


class Progress:
    def __init__(self, prices: dict[str, dict[str, float]] | None = None,
                 out: TextIO | None = None, clock: Callable[[], float] = time.monotonic):
        self.prices = prices or {}
        self.out = out
        self.clock = clock
        self.t0 = clock()
        self.total = self.done = self.solved = self.errors = self.running = 0
        self.usd = 0.0
        self.priced = False
        self._seen: set[str] = set()
        self._lock = threading.Lock()

    def add_task(self, task_id: str, samples: int, epochs: int) -> None:
        with self._lock:
            if task_id not in self._seen:
                self._seen.add(task_id)
                self.total += samples * epochs

    def started(self) -> None:
        with self._lock:
            self.running += 1

    def finished(self, sample: Any) -> None:
        with self._lock:
            self.running = max(0, self.running - 1)
            self.done += 1
            self.solved += _solved(getattr(sample, "scores", None))
            self.errors += getattr(sample, "error", None) is not None
            for model, u in (getattr(sample, "model_usage", None) or {}).items():
                price = self.prices.get(model) or self.prices.get(model.split("/", 1)[-1])
                if not price:
                    continue
                self.priced = True
                cr, cw = u.input_tokens_cache_read or 0, u.input_tokens_cache_write or 0
                self.usd += (u.input_tokens * price.get("input", 0) + u.output_tokens * price.get("output", 0)
                             + cr * price.get("cache_read", 0) + cw * price.get("cache_write", 0)) / 1e6
        self.emit()

    def line(self) -> str:
        e = int(self.clock() - self.t0)
        parts = [f"{self.done}/{self.total or '?'} samples done ({self.solved} solved"
                 + (f", {self.errors} errors" if self.errors else "") + f"), {self.running} running"]
        if self.priced:
            parts.append(f"${self.usd:.2f}")
        return f"[osbench {e // 3600:02d}:{e % 3600 // 60:02d}:{e % 60:02d}] " + ", ".join(parts)

    def emit(self) -> None:
        with self._lock:
            text = self.line()
        print(text, file=self.out or sys.stderr, flush=True)


_progress: Progress | None = None
_thread: threading.Thread | None = None


def start(prices: dict[str, dict[str, float]] | None = None, heartbeat: float = HEARTBEAT) -> Progress:
    """Reset the counters and start the heartbeat thread (idempotent)."""
    global _progress, _thread
    _progress = Progress(prices)
    if _thread is None or not _thread.is_alive():
        def beat() -> None:
            while True:
                time.sleep(heartbeat)
                if _progress is not None and _progress.running:
                    _progress.emit()

        _thread = threading.Thread(target=beat, name="osbench-progress", daemon=True)
        _thread.start()
    return _progress


@hooks(name="osbench_progress", description="Prints osbench progress lines")
class ProgressHooks(Hooks):
    def enabled(self) -> bool:
        return _progress is not None

    async def on_task_start(self, data: TaskStart) -> None:
        if _progress is not None:
            ds, cfg = data.spec.dataset, data.spec.config
            n = ds.samples or 0
            lim = cfg.limit
            if isinstance(lim, tuple):  # (start, end) slice, as osbench's --batch passes
                n = max(0, min(n, lim[1]) - lim[0])
            elif isinstance(lim, int):
                n = min(n, lim)
            _progress.add_task(data.eval_id, n, cfg.epochs or 1)

    async def on_sample_start(self, data: SampleStart) -> None:
        if _progress is not None:
            _progress.started()

    async def on_sample_end(self, data: SampleEnd) -> None:
        if _progress is not None:
            _progress.finished(data.sample)
