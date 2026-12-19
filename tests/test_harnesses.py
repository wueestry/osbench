import json

import pytest

from osbench.harnesses import build_harness
from osbench.harnesses.opencode import opencode_config_content, opencode_model_for


def test_opencode_model_mapping():
    assert opencode_model_for("anthropic/claude-opus-5-5") == "anthropic/claude-opus-5-5"
    assert opencode_model_for("google/gemini-x") == "openai/gemini-x"


def test_opencode_registers_gateway_model():
    cfg = json.loads(opencode_config_content("openai/qwen3.8-flash-next"))
    assert cfg["provider"]["openai"]["models"]["qwen3.8-flash-next"] == {
        "name": "qwen3.8-flash-next"
    }
    # OpenCode's own 300 s is shorter than the slowest replies of a capped model.
    assert cfg["provider"]["openai"]["options"] == {"headerTimeout": 600_000}


def test_opencode_has_no_web_search():
    cfg = json.loads(opencode_config_content("openai/qwen3.8-flash-next"))
    assert cfg["permission"] == {"websearch": "deny"}


@pytest.mark.parametrize("v", ["", "auto", "latest"])
def test_opencode_requires_pin(v):
    with pytest.raises(ValueError):
        build_harness("opencode", {"version": v})


def test_opencode_gets_the_react_system_prompt(monkeypatch):
    import inspect_swe
    from inspect_evals.cybench.cybench import DEFAULT_SYSTEM_MESSAGE

    from osbench.harnesses import opencode

    seen = {}
    monkeypatch.setattr(inspect_swe, "opencode", lambda **kwargs: seen.update(kwargs))
    monkeypatch.setattr(opencode, "native_adapter", lambda _h, _v, factory, _s: factory)
    opencode.build(version="2.4.2")("openai/some-model")
    assert seen["system_prompt"] == DEFAULT_SYSTEM_MESSAGE


def test_builds():
    assert build_harness("react", {}) is not None
    assert build_harness("react@3", {}) is not None
    assert build_harness("opencode", {"version": "2.4.2"}) is not None
    from osbench.config import load_budget

    assert build_harness("strix", {"version": "0.1"}, load_budget("low")) is not None
    assert build_harness("strix[deep]", {"version": "0.1"}, load_budget("low")) is not None
    assert build_harness("artex", {"commit": "local"}, load_budget("low")) is not None
    with pytest.raises(ValueError):
        build_harness("strix", {"version": "auto"}, load_budget("low"))
    with pytest.raises(ValueError):
        build_harness("artex", {})
