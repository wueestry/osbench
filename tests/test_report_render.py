import pandas as pd

from osbench.report.render import render_html, render_markdown
from osbench.report import summary


def _df():
    rows = []
    for h, m, solve in (("react", "openai/a", 1), ("opencode", "openai/a", 0), ("artex", "openai/b", 1)):
        for t in ("t1", "t2"):
            for e in (1, 2, 3):
                ok = bool(solve) or (t == "t1" and e == 1)
                rows.append(dict(
                    suite="cybench", harness=h, model=m, task_id=t, category="web", epoch=e,
                    outcome="solved" if ok else "unsolved", cost_usd=0.01 * (1 + (h == "artex")),
                    wall_seconds=10.0 + e, time_to_flag_seconds=5.0 + e if ok else None,
                    flag_observed=ok, flag_reported=ok, wrong_flag=False,
                    harness_version="v", prompt_hash="p", wire_format="w" + h,
                ))
    return pd.DataFrame(rows)


def test_cells_and_matrix_sort():
    df = _df()
    cells = summary.headline_cells(df)
    assert {(c["harness"], c["model"]) for c in cells} == {("react", "openai/a"), ("opencode", "openai/a"), ("artex", "openai/b")}
    priced, front = summary.pareto_cells(cells)
    assert front and all(0 <= i < len(priced) for i in front)
    m = summary.outcome_matrix(df)
    assert list(m.task) == ["t1", "t2"]  # t1 is solved earlier by some cell, both solved by react
    assert not summary.pairwise_table(df).empty


def test_html_is_escaped_and_complete():
    df = _df().assign(model=lambda d: d.model.replace("openai/a", "openai/<script>alert(1)</script>"))
    html = render_html(df, "run<1>")
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;" in html and "<svg" in html and "Table view" in html
    md = render_markdown(df, "r")
    assert "Pairwise comparisons" in md and "Exclusions and deviations" in md and "DEVIATION" in md


def test_deviations_and_settings_render():
    import json
    from osbench.report.render import deviations_table, settings_table

    dev = [{"setting": "temperature", "requested": 0.2, "status": "not_applied", "detail": "no knob"}]
    df = _df().assign(
        generation_settings=json.dumps({"temperature": 0.2}),
        deviations=lambda d: [json.dumps(dev) if h == "artex" else "[]" for h in d.harness],
    )
    t = deviations_table(df)
    assert list(t.harness.unique()) == ["artex"] and t.samples.iloc[0] == 6
    assert "temperature=0.2" in settings_table(df)["requested settings"].iloc[0]
    assert "Settings not equalised" in render_markdown(df, "r")
    assert "Settings not equalised" in render_html(df, "r")
