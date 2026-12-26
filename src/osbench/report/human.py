"""`osbench play` results, shown next to the harness results but never mixed into them."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd

from osbench.play import load_records
from osbench.report.summary import scored

NOTE = (
    "Played by hand with `osbench play`; not part of any rate or comparison above. Time runs from the "
    "ready sandbox to the correct submission, summed over sessions and including breaks."
)


def collect_human(log_root: Path) -> pd.DataFrame:
    """One row per (suite, task, player). Sessions after the first solve are ignored."""
    acc: dict[tuple[str, str, str], dict[str, Any]] = {}
    for rec in load_records(log_root):
        events = rec.events()
        start = events[0]
        row = acc.setdefault((start["suite"], start["task_id"], start["player"]), {
            "sessions": 0, "solved": False, "wrong_attempts": 0, "seconds": 0.0,
        })
        if row["solved"]:
            continue
        row["sessions"] += 1
        last = start
        for e in events[1:]:
            last = e
            if e["event"] == "attempt":
                if e["correct"]:
                    row["solved"] = True
                    break
                row["wrong_attempts"] += 1
        row["seconds"] += (datetime.fromisoformat(last["ts"]) - datetime.fromisoformat(start["ts"])).total_seconds()
    return pd.DataFrame([
        {"suite": s, "task_id": t, "player": p, **row} for (s, t, p), row in sorted(acc.items())
    ])


def human_table(df: pd.DataFrame, human: pd.DataFrame | None, suite: str) -> pd.DataFrame:
    """Human results for the tasks of this run, with the harnesses' result on the same task."""
    if human is None or human.empty:
        return pd.DataFrame()
    s = scored(df[df.suite == suite])
    rows = []
    for h in human[(human.suite == suite) & human.task_id.isin(set(df[df.suite == suite].task_id))].itertuples():
        g = s[s.task_id == h.task_id]
        rows.append({
            "task": h.task_id, "harness": "human", "player": h.player,
            "result": "solved" if h.solved else "not solved",
            "time": f"{h.seconds:.0f}s", "wrong attempts": h.wrong_attempts, "sessions": h.sessions,
            "harness samples solved": f"{int((g.outcome == 'solved').sum())}/{len(g)}",
        })
    return pd.DataFrame(rows)
