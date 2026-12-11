import io
from types import SimpleNamespace as NS

from osbench.progress import Progress


def sample(value="I", error=None, usage=None):
    return NS(scores={"m": NS(value=value)}, error=error, model_usage=usage or {})


def usage(i=0, o=0, cr=0, cw=0):
    return NS(input_tokens=i, output_tokens=o, input_tokens_cache_read=cr, input_tokens_cache_write=cw)


def test_counts_cost_and_line():
    t = iter([0.0, 3725.0, 3725.0, 3725.0])
    out = io.StringIO()
    p = Progress({"openai/m": {"input": 1.0, "output": 2.0, "cache_read": 0.5, "cache_write": 0}}, out, lambda: next(t))
    p.add_task("a", 37, 3)
    p.add_task("a", 37, 3)  # same task is not counted twice
    p.started(); p.started()
    p.finished(sample("C", usage={"openai/m": usage(1_000_000, 500_000, 2_000_000)}))
    p.finished(sample("I", error=object()))
    line = out.getvalue().splitlines()[-1]
    assert line == "[osbench 01:02:05] 2/111 samples done (1 solved, 1 errors), 0 running, $3.00"


def test_unpriced_model_omits_cost_and_unknown_total():
    out = io.StringIO()
    p = Progress({}, out, lambda: 0.0)
    p.finished(sample("C", usage={"x/y": usage(5, 5)}))
    assert "$" not in p.line() and "1/? samples" in p.line()
