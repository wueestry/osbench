"""OpenCode failures keep the reason, which is at the end of the output."""
import json
from importlib import import_module

from osbench.harnesses.opencode import build, summarize_opencode_error

ERROR = {"type": "output-limit", "message": "Response still truncated"}


def _stdout() -> str:
    filler = [json.dumps({"type": "text", "part": {"text": "x" * 500}})] * 20
    return "\n".join([*filler, json.dumps({"type": "error", "error": ERROR})])


def test_error_event_at_the_end_survives_truncation():
    message = summarize_opencode_error(_stdout(), "boom on stderr")
    assert len(message) <= 1800
    assert message.startswith('errors: {"type":"output-limit"')
    assert "boom on stderr" in message
    assert message.endswith(json.dumps({"type": "error", "error": ERROR})[-80:])


def test_output_without_error_events_or_json():
    message = summarize_opencode_error("not json\n[1]\nlast line", "")
    assert "errors: none reported" in message
    assert "stderr: empty" in message
    assert message.endswith("last line")


def test_build_installs_the_summary_in_inspect_swe():
    build(version="2.4.2")
    module = import_module("inspect_swe._opencode.opencode")
    assert module._clean_opencode_error is summarize_opencode_error
