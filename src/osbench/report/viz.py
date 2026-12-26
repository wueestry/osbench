"""Self-contained HTML/SVG for the report: heatmap table, cost-vs-solve scatter, matrix.

Palette: the validated default (categorical slots 1-3 pass the all-pairs gates in both
modes; sequential is the one-hue blue ramp). Colors live in CSS custom properties so the
light/dark values swap in one place. Every chart has a table view and direct labels
(the light-mode orange/aqua sit under 3:1 on white, so labels are not optional).
"""
from __future__ import annotations

import html
import math
from typing import Any

import pandas as pd

from osbench.report.summary import cell_label, cell_text

CATEGORICAL = 3  # harnesses beyond this fold into a neutral "Other" (all-pairs cap)

CSS = """
:root{color-scheme:light;--surface:#fff;--ink:#191919;--ink2:#666;--grid:#e6e6e6;--rule:#d0d0d0;
--s1:#257de0;--s2:#f47230;--s3:#00b894;--other:#8a8a8a;
--h0:#cce3fd;--h1:#9dc8f7;--h2:#6aabf1;--h3:#338ced;--h4:#2370cd;--h5:#1757ac;--h6:#0e3d7e;
--t0:#191919;--t1:#191919;--t2:#191919;--t3:#191919;--t4:#fff;--t5:#fff;--t6:#fff}
@media (prefers-color-scheme:dark){:root:where(:not([data-theme=light])){color-scheme:dark;
--surface:#191919;--ink:#efefef;--ink2:#9c9c9c;--grid:#2e2e2e;--rule:#444;
--s1:#338ced;--s2:#e76624;--s3:#00a888;--other:#8a8a8a;
--h0:#0e3d7e;--h1:#0f4a96;--h2:#1757ac;--h3:#2370cd;--h4:#338ced;--h5:#6aabf1;--h6:#9dc8f7;
--t0:#fff;--t1:#fff;--t2:#fff;--t3:#fff;--t4:#191919;--t5:#191919;--t6:#191919}}
:root[data-theme=dark]{color-scheme:dark;--surface:#191919;--ink:#efefef;--ink2:#9c9c9c;--grid:#2e2e2e;--rule:#444;
--s1:#338ced;--s2:#e76624;--s3:#00a888;--other:#8a8a8a;
--h0:#0e3d7e;--h1:#0f4a96;--h2:#1757ac;--h3:#2370cd;--h4:#338ced;--h5:#6aabf1;--h6:#9dc8f7;
--t0:#fff;--t1:#fff;--t2:#fff;--t3:#fff;--t4:#191919;--t5:#191919;--t6:#191919}
body{font:14px/1.5 system-ui,sans-serif;background:var(--surface);color:var(--ink);max-width:68rem;margin:2rem auto;padding:0 1rem}
h1{font-size:1.5rem;margin:0 0 .25rem}h2{font-size:1.2rem;margin:2.2rem 0 .5rem;border-top:1px solid var(--rule);padding-top:1rem}
h3{font-size:1rem;margin:1.4rem 0 .4rem}p.note,.note{color:var(--ink2);font-size:13px;margin:.25rem 0 .75rem}
table{border-collapse:separate;border-spacing:2px;font-variant-numeric:tabular-nums}
th{font-weight:600;text-align:left;padding:.3rem .5rem;color:var(--ink2)}
td{padding:.35rem .6rem;border-radius:4px}
td.n{text-align:right}table.plain td{border-radius:0;border-bottom:1px solid var(--grid)}
.hm td.c{min-width:9rem;text-align:center;line-height:1.3}.hm small{display:block;opacity:.85}
""" + "".join(f".h{i}{{background:var(--h{i});color:var(--t{i})}}" for i in range(7)) + """
svg{max-width:680px;width:100%;height:auto}.scroll{overflow-x:auto}svg text{fill:var(--ink);font:12px system-ui,sans-serif}
svg .sub{fill:var(--ink2)}svg .grid{stroke:var(--grid);stroke-width:1}
svg .ref{stroke:var(--ink2);stroke-width:2;fill:none}svg .pt{stroke:var(--surface);stroke-width:2}
svg .hit{fill:transparent}svg .hit:hover+.pt,svg .hit:focus+.pt{stroke:var(--ink)}
.legend{display:flex;gap:1rem;flex-wrap:wrap;margin:.25rem 0;color:var(--ink2);font-size:13px}
.legend i{display:inline-block;width:10px;height:10px;border-radius:50%;margin-right:.35rem}
details{margin:.4rem 0 1rem}summary{cursor:pointer;color:var(--ink2);font-size:13px}
#tip{position:fixed;pointer-events:none;background:var(--surface);color:var(--ink);border:1px solid var(--rule);
border-radius:6px;padding:.4rem .6rem;font-size:12px;box-shadow:0 2px 8px #0003;display:none;max-width:22rem}
#tip b{display:block;font-size:14px}
"""

JS = """
const tip=document.getElementById('tip');
function show(t,e){tip.replaceChildren();const v=document.createElement('b');v.textContent=t.dataset.v||'';
const l=document.createElement('span');l.textContent=t.dataset.l||'';tip.append(v,l);tip.style.display='block';
tip.style.left=Math.min(e.clientX+12,innerWidth-tip.offsetWidth-8)+'px';tip.style.top=(e.clientY+12)+'px'}
document.addEventListener('pointermove',e=>{const t=e.target.closest('[data-v]');t?show(t,e):tip.style.display='none'});
document.addEventListener('focusin',e=>{const t=e.target.closest('[data-v]');if(t){const r=t.getBoundingClientRect();
show(t,{clientX:r.left,clientY:r.bottom})}});document.addEventListener('focusout',()=>tip.style.display='none');
"""


def esc(x: Any) -> str:
    return html.escape(str(x), quote=True)


def heat_step(rate: float) -> int:
    return max(0, min(6, round(rate * 6)))


def usd(x: float | None, digits: int | None = None) -> str:
    """Dollars; sub-dime amounts get 4 decimals so cheap models do not read as $0.00."""
    if x is None:
        return "n/a"
    d = digits if digits is not None else (4 if abs(x) < 0.1 else 2)
    return f"${x:,.{d}f}"


def headline_heatmap(cells: list[dict[str, Any]]) -> str:
    """Rows = harness, columns = model; fill = solve rate; text = rate, cost/solve, median wall."""
    harnesses = sorted({c["harness"] for c in cells})
    models = sorted({c["model"] for c in cells})
    by = {(c["harness"], c["model"]): c for c in cells}
    head = "".join(f"<th>{esc(m.split('/')[-1])}</th>" for m in models)
    rows = []
    for h in harnesses:
        tds = []
        for m in models:
            c = by.get((h, m))
            if not c:
                tds.append("<td class=c>–</td>")
                continue
            tip = (f"{c['solved']}/{c['n']} solved, 95% CI {c['ci_lo']:.0%}–{c['ci_hi']:.0%}; "
                   f"total {usd(c['cost_total'])}")
            tds.append(
                f"<td class='c h{heat_step(c['rate'])}' tabindex=0 data-v='{esc(f'{c['rate']:.0%} solved')}' "
                f"data-l='{esc(tip)}'><b>{c['rate']:.0%}</b>"
                f"<small>{esc(usd(c['cost_per_solve']))}/solve · {c['median_wall_s']:.0f}s median</small></td>"
            )
        rows.append(f"<tr><th>{esc(h)}</th>{''.join(tds)}</tr>")
    return f"<table class=hm><tr><th></th>{head}</tr>{''.join(rows)}</table>"


def cost_scatter(cells: list[dict[str, Any]], front: set[int], width: int = 680, height: int = 380) -> str:
    """Solve rate vs cost per sample. Colour = harness (first 3 slots, rest 'Other').

    Labels leave out the model when there is only one, and a label that fits nowhere is dropped
    (the tooltip and table view still have it); frontier cells are placed first.
    """
    if not cells:
        return "<p class=note>No priced cells: fill configs/prices.yaml to see cost.</p>"
    L, R, T, B = 52, 24, 34, 44
    pw, ph = width - L - R, height - T - B
    xmax = max(c["cost_per_sample"] for c in cells) or 1e-9
    xmax = _nice_ceil(xmax * 1.1)
    X = lambda v: L + pw * v / xmax
    Y = lambda v: T + ph * (1 - v)
    harnesses = sorted({c["harness"] for c in cells})
    slot = {h: (i + 1 if i < CATEGORICAL else 0) for i, h in enumerate(harnesses)}
    color = lambda h: f"var(--s{slot[h]})" if slot[h] else "var(--other)"
    out = [f"<svg viewBox='0 0 {width} {height}' role=img aria-label='Solve rate versus cost per sample'>"]
    for i in range(0, 6):  # y grid at 0..100%
        v = i / 5
        out.append(f"<line class=grid x1={L} x2={L + pw} y1={Y(v):.1f} y2={Y(v):.1f} />"
                   f"<text class=sub x={L - 8} y={Y(v) + 4:.1f} text-anchor=end>{v:.0%}</text>")
    for i in range(0, 5):
        v = xmax * i / 4
        out.append(f"<text class=sub x={X(v):.1f} y={T + ph + 18} text-anchor=middle>{usd(v, 3 if xmax < 1 else 2)}</text>")
    out.append(f"<text class=sub x={L + pw / 2:.0f} y={height - 6} text-anchor=middle>Cost per sample</text>")
    out.append(f"<text class=sub transform='translate(14 {T + ph / 2:.0f}) rotate(-90)' text-anchor=middle>Solve rate</text>")
    fpts = sorted((c for i, c in enumerate(cells) if i in front), key=lambda c: c["cost_per_sample"])
    if len(fpts) > 1:
        d = "M" + " L".join(f"{X(c['cost_per_sample']):.1f},{Y(c['rate']):.1f}" for c in fpts)
        out.append(f"<path class=ref d='{d}' stroke-linejoin=round stroke-linecap=round />")
    points = [(X(c["cost_per_sample"]), Y(c["rate"])) for c in cells]
    one_model = len({c["model"] for c in cells}) == 1
    labels = [c["harness"] if one_model else cell_label(c["harness"], c["model"]) for c in cells]
    spots = _place_labels(points, labels, sorted(range(len(cells)), key=lambda i: i not in front), L + pw)
    for i, c in enumerate(cells):
        cx, cy = points[i]
        tip = f"{c['solved']}/{c['n']} solved · {usd(c['cost_per_sample'], 4)} per sample" + (" · on frontier" if i in front else "")
        out.append(
            f"<g tabindex=0 data-v='{esc(cell_label(c['harness'], c['model']))}' data-l='{esc(tip)}'>"
            f"<circle class=hit cx={cx:.1f} cy={cy:.1f} r=14 /><circle class=pt cx={cx:.1f} cy={cy:.1f} r=5 fill='{color(c['harness'])}' /></g>"
        )
        if i in spots:
            x, y = spots[i]
            out.append(f"<text x={x:.1f} y={y:.1f}>{esc(labels[i])}</text>")
    out.append("</svg>")
    legend = "".join(
        f"<span><i style='background:{color(h) if slot[h] else 'var(--other)'}'></i>{esc(h)}</span>"
        for h in harnesses if slot[h]
    ) + ("<span><i style='background:var(--other)'></i>Other</span>" if any(not slot[h] for h in harnesses) else "")
    return f"<div class=legend>{legend}<span>Line: Pareto frontier</span></div>{''.join(out)}"


def _place_labels(
    points: list[tuple[float, float]], labels: list[str], order: list[int], right: float,
) -> dict[int, tuple[float, float]]:
    """Baseline start (x, y) per label, so that no label covers a point or another label."""
    taken = [(x - 7, y - 7, x + 7, y + 7) for x, y in points]
    out: dict[int, tuple[float, float]] = {}
    for i in order:
        (cx, cy), w = points[i], 7 * len(labels[i])  # 12px text: 7px per character is generous
        for dy in (-11, 20, -26, 35):
            for x in (cx - w / 2, cx + 9, cx - 9 - w):
                box = (x, cy + dy - 11, x + w, cy + dy + 3)
                if x >= 0 and box[2] <= right and not any(
                    box[0] < t[2] and t[0] < box[2] and box[1] < t[3] and t[1] < box[3] for t in taken
                ):
                    taken.append(box)
                    out[i] = (x, cy + dy)
                    break
            if i in out:
                break
    return out


def _nice_ceil(v: float) -> float:
    exp = 10 ** math.floor(math.log10(v))
    for m in (1, 2, 2.5, 5, 10):
        if v <= m * exp:
            return m * exp
    return 10 * exp


def outcome_matrix_html(matrix: pd.DataFrame) -> str:
    cols = [c for c in matrix.columns if c != "task"]
    head = "".join(f"<th>{esc(c)}</th>" for c in cols)
    rows = []
    for _, r in matrix.iterrows():
        tds = []
        for c in cols:
            v = r[c]
            if not isinstance(v, dict):
                tds.append("<td class=c>–</td>")
                continue
            tds.append(f"<td class='c h{heat_step(v['k'] / v['n'])}' style='text-align:center'>{esc(cell_text(v))}</td>")
        rows.append(f"<tr><th>{esc(r['task'])}</th>{''.join(tds)}</tr>")
    return f"<table class=hm><tr><th>task</th>{head}</tr>{''.join(rows)}</table>"


def table_html(df: pd.DataFrame, fmt: dict[str, str] | None = None) -> str:
    if df.empty:
        return "<p class=note>no data</p>"
    d = df.copy()
    for col, f in (fmt or {}).items():
        if col in d:
            d[col] = d[col].map(lambda x, f=f: "n/a" if pd.isna(x) else f.format(x))
    return "<div class=scroll>" + d.to_html(index=False, escape=True, classes="plain", border=0) + "</div>"
