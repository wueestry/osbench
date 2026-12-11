"""OpenCode via Inspect SWE (SPEC §5.3)."""
from __future__ import annotations

import json
from importlib.metadata import version as pkg_version

from inspect_ai.solver import Solver

from osbench.config import ctf_suffix
from osbench.harnesses.adapter import native_adapter

# Providers whose request format OpenCode knows natively. For others we fall back to
# the OpenAI-compatible format. ⚠ VERIFY per provider (SPEC §5.3).
_KNOWN_PROVIDERS = {"anthropic", "openai"}


def opencode_model_for(model_id: str) -> str:
    provider, _, name = model_id.partition("/")
    if provider in _KNOWN_PROVIDERS and name:
        return model_id
    return f"openai/{name or model_id}"


def opencode_config_content(opencode_model: str) -> str:
    """Inline OpenCode config that registers the model with its provider.

    OpenCode 2.x resolves `--model` against the provider catalog before making a
    request, so a LiteLLM gateway alias such as `qwen3.8-flash-next` is rejected
    as `provider.no-route` even though the Inspect bridge would serve it. Adding
    the id to the provider's model map makes it routable; unset capabilities
    fall back to OpenCode's defaults (tools enabled, 200k context, 32k output).
    """
    provider, _, name = opencode_model.partition("/")
    if not name:
        provider, name = "openai", opencode_model
    return json.dumps(
        {"provider": {provider: {"models": {name: {"name": name}}}}},
        separators=(",", ":"),
    )


def build(version: str, attempts: int = 1, **_ignored) -> Solver:
    from inspect_swe import opencode

    if version in ("auto", "latest", "stable", "sandbox", None, ""):
        raise ValueError(
            f"opencode version must be an exact pin for scored runs, got {version!r} (SPEC §5.3)"
        )

    def factory(model_id: str):
        wire_model = opencode_model_for(model_id)
        return opencode(
            version=version,
            attempts=attempts,
            opencode_model=wire_model,
            system_prompt=ctf_suffix(),
            env={"OPENCODE_CONFIG_CONTENT": opencode_config_content(wire_model)},
            # session_title left at upstream default to avoid divergence; SPEC asks to leave default
        )

    return native_adapter(
        "opencode",
        f"opencode=={version};inspect_swe=={pkg_version('inspect-swe')}",
        factory,
        {"attempts": attempts, "version": version},
    )
