from inspect_ai.model import GenerateConfig, get_model

from osbench.harnesses.settings import (
    NOT_APPLIED, UNVERIFIED, artex_deviations, native_deviations, requested, wire_format,
)


def test_requested_keeps_only_sampling_fields():
    cfg = GenerateConfig(temperature=0.2, max_tokens=4000, max_retries=9, timeout=10)
    assert requested(cfg) == {"temperature": 0.2, "max_tokens": 4000}
    assert requested({"top_p": 0.9, "timeout": 3}) == {"top_p": 0.9}
    assert requested(GenerateConfig()) == {}


def test_native_deviations():
    s = {"temperature": 0.2}
    assert native_deviations("react", s) == []
    (d,) = native_deviations("opencode", s)
    assert d["setting"] == "temperature" and d["status"] == UNVERIFIED


def test_artex_compares_against_the_profile():
    profile = {"max_tokens": 4000, "reasoning_effort": "low"}
    asked = {"max_tokens": 4000, "reasoning_effort": "high", "temperature": 0.2}
    got = {d["setting"]: d for d in artex_deviations(asked, profile)}
    assert set(got) == {"reasoning_effort", "temperature"}  # max_tokens matches the profile
    assert all(d["status"] == NOT_APPLIED for d in got.values())
    assert "reasoning_effort='low'" in got["reasoning_effort"]["detail"] or "low" in got["reasoning_effort"]["detail"]
    assert artex_deviations({}, profile) == []
    assert artex_deviations({"max_tokens": 10}, None)[0]["status"] == NOT_APPLIED


def test_wire_format():
    m = get_model("openai/some-model", api_key="x", base_url="http://x/v1")
    assert wire_format(m) in {"openai-chat", "openai-responses", "openai-auto"}
    assert wire_format(get_model("mockllm/model")) == "mockllm"
