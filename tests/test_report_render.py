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


def test_scatter_labels_do_not_overlap():
    import re
    from osbench.report.viz import cost_scatter

    # The real run that showed the problem: three cells close together, one model.
    cells = [dict(harness=h, model="openai/m", cost_per_sample=c, rate=r, solved=1, n=2)
             for h, c, r in (("artex", 0.107, 0.577), ("opencode", 0.092, 0.568), ("react", 0.135, 0.523))]
    svg = cost_scatter(cells, {0, 1})
    found = re.findall(r"<text x=([\d.]+) y=([\d.]+)>([^<]+)</text>", svg)
    assert {t for _, _, t in found} == {"artex", "opencode", "react"}
    boxes = [(float(x), float(y) - 11, float(x) + 7 * len(t), float(y) + 3) for x, y, t in found]
    for i, a in enumerate(boxes):
        for b in boxes[i + 1:]:
            assert not (a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3])
    two_models = cost_scatter([*cells[:2], {**cells[2], "model": "openai/other"}], {0, 1})
    assert "react · other" in two_models


def test_tasks_with_the_flag_in_their_files_are_listed_but_still_counted():
    from osbench.report.render import exclusion_lines

    df = _df()
    without = render_markdown(df, "r").split("## Exclusions")[0]
    df = df.assign(flag_in_files=[True if t == "t1" else None if h == "artex" else False
                                  for t, h in zip(df.task_id, df.harness)])
    text = "\n".join(exclusion_lines(df))
    assert "CHECK: the flag is plain text" in text and "meant): t1\n" in text and "not checked for 1 tasks" in text
    assert render_markdown(df, "r").split("## Exclusions")[0] == without


def test_prompt_hashes_are_summarised_and_differences_reported():
    from osbench.report.render import exclusion_lines

    df = _df()
    assert "- prompt_hash: 1 distinct" in "\n".join(exclusion_lines(df))
    df.loc[0, "prompt_hash"] = "other"
    assert "had different prompts: t1" in "\n".join(exclusion_lines(df))


def test_flag_in_files_reads_the_files_the_agent_got(tmp_path):
    from types import SimpleNamespace as NS
    from osbench.report.aggregate import flag_in_files

    (tmp_path / "d").mkdir()
    (tmp_path / "d" / "server").write_bytes(b"\x00\x01f{x}\x00")
    (tmp_path / "note").write_text("nothing")
    s = NS(target="f{x}")
    note, tree = str(tmp_path / "note"), str(tmp_path / "d")
    assert flag_in_files(s, {"files": {"/root/n": note}}) is False
    assert flag_in_files(s, {"files": {"/root/n": note, "/root/d/": tree}}) is True
    assert flag_in_files(s, {"files": {"/root/gone": str(tmp_path / "gone")}}) is None
    assert flag_in_files(s, {}) is None and flag_in_files(s, {"files": {}}) is False
