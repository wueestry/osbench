"""Generation settings per harness, and the ones that cannot be equalised.

The matrix gives every model one `settings` block (Inspect `GenerateConfig` fields). Native
harnesses can honour it; a service harness like ARTEX calls the model from its own LLM profile,
so the block only applies where the profile happens to match. Anything not applied is recorded
per sample (`deviations`) and rendered in the report instead of being silently ignored.
"""
from __future__ import annotations

from typing import Any

# Fields worth equalising. Plumbing (timeouts, retries, connections) is excluded on purpose.
SAMPLING_FIELDS = (
    "temperature", "top_p", "top_k", "max_tokens", "seed", "reasoning_effort", "reasoning_tokens",
    "reasoning_summary", "reasoning_history", "verbosity", "frequency_penalty", "presence_penalty",
    "parallel_tool_calls", "cache_prompt",
)

# GenerateConfig field -> key in an ARTEX/Hermaeus LLM profile (absent = no such knob).
ARTEX_PROFILE_FIELD = {"max_tokens": "max_tokens", "reasoning_effort": "reasoning_effort"}

# Whether a harness applies the matrix settings itself.
APPLIED = "applied"
NOT_APPLIED = "not_applied"
UNVERIFIED = "unverified"
HARNESS_DEFAULT = {
    "react": APPLIED,      # Inspect calls the model with the model's GenerateConfig
    "opencode": UNVERIFIED,  # OpenCode makes its own requests and may set its own sampling values
}


def requested(config: Any) -> dict[str, Any]:
    """Non-default sampling settings from a GenerateConfig (or a plain dict)."""
    raw = config if isinstance(config, dict) else config.model_dump(exclude_none=True)
    return {k: raw[k] for k in SAMPLING_FIELDS if raw.get(k) is not None}


def native_deviations(harness: str, settings: dict[str, Any]) -> list[dict[str, Any]]:
    status = HARNESS_DEFAULT.get(harness, UNVERIFIED)
    if status == APPLIED:
        return []
    detail = "harness makes its own model requests; matrix value may be overridden"
    return [{"setting": k, "requested": v, "status": status, "detail": detail} for k, v in settings.items()]


def artex_deviations(settings: dict[str, Any], profile: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Compare matrix settings with the LLM profile the task will actually use."""
    out = []
    for key, value in settings.items():
        field = ARTEX_PROFILE_FIELD.get(key)
        if field is None:
            out.append({"setting": key, "requested": value, "status": NOT_APPLIED,
                        "detail": "no equivalent knob in the ARTEX LLM profile"})
            continue
        actual = (profile or {}).get(field)
        if actual in (None, "", 0) or str(actual) != str(value):
            out.append({"setting": key, "requested": value, "status": NOT_APPLIED,
                        "detail": f"profile {field}={actual!r}"})
    return out


def wire_format(model: Any) -> str:
    """The wire format Inspect uses for `model` (provider plus API flavour when known)."""
    api = getattr(model, "api", None)
    provider = str(model).split("/", 1)[0]
    if provider == "openai":
        flag = getattr(api, "responses_api", None)
        return {True: "openai-responses", False: "openai-chat"}.get(flag, "openai-auto")
    return provider
