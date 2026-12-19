"""OpenCode via Inspect SWE."""
from __future__ import annotations

import json
from importlib import import_module
from importlib.metadata import version as pkg_version

from inspect_ai.solver import Solver

from osbench.harnesses.adapter import native_adapter

# Providers whose request format OpenCode knows natively. For others we fall back to
# the OpenAI-compatible format. ⚠ VERIFY per provider.
_KNOWN_PROVIDERS = {"anthropic", "openai"}

# OpenCode gives up after 300 s without response headers, and the Inspect bridge only
# answers once the whole reply is generated. 600 s is what react's model client waits.
_HEADER_TIMEOUT_MS = 600_000


def opencode_model_for(model_id: str) -> str:
    provider, _, name = model_id.partition("/")
    if provider in _KNOWN_PROVIDERS and name:
        return model_id
    return f"openai/{name or model_id}"


def opencode_config_content(
    opencode_model: str, header_timeout_ms: int = _HEADER_TIMEOUT_MS
) -> str:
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
        {
            # Its first use asks which provider may search, which `opencode run`
            # cannot answer, so the whole run fails. react has no web search either.
            "permission": {"websearch": "deny"},
            # A scored run keeps the pinned binary and publishes no session.
            "autoupdate": False,
            "share": "disabled",
            "provider": {
                provider: {
                    "options": {"headerTimeout": header_timeout_ms},
                    "models": {name: {"name": name}},
                }
            }
        },
        separators=(",", ":"),
    )


# adapter.py keeps 2000 characters of the exception, including inspect_swe's prefix.
_MAX_ERROR_CHARS = 1800


def summarize_opencode_error(stdout: str, stderr: str) -> str:
    """What to report when `opencode run` exits non-zero.

    inspect_swe keeps the *first* 2000 characters of the output, but OpenCode
    reports why it failed at the end. Keep its `error` events, then stderr, then
    as much of the end of stdout as fits.
    """
    errors = []
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict) and event.get("type") == "error":
            errors.append(json.dumps(event.get("error"), separators=(",", ":"))[:300])
    head = "\n".join(
        [
            "errors: " + ("\n".join(errors[-3:]) or "none reported"),
            "stderr: " + (stderr.strip()[-400:] or "empty"),
            "end of stdout: ",
        ]
    )
    tail = stdout.strip()[-max(_MAX_ERROR_CHARS - len(head), 0) :]
    return (head + tail)[:_MAX_ERROR_CHARS]


def _keep_opencode_error() -> None:
    # inspect_swe has no hook for this, and its package attribute `opencode` shadows
    # the submodule, so fetch the module by name.
    module = import_module("inspect_swe._opencode.opencode")
    if not hasattr(module, "_clean_opencode_error"):
        raise RuntimeError("inspect_swe changed: _clean_opencode_error is gone")
    module._clean_opencode_error = summarize_opencode_error


def build(version: str, attempts: int = 1, **_ignored) -> Solver:
    from inspect_evals.cybench.cybench import DEFAULT_SYSTEM_MESSAGE
    from inspect_swe import opencode

    if version in ("auto", "latest", "stable", "sandbox", None, ""):
        raise ValueError(
            f"opencode version must be an exact pin for scored runs, got {version!r}"
        )

    _keep_opencode_error()

    def factory(model_id: str):
        wire_model = opencode_model_for(model_id)
        return opencode(
            version=version,
            attempts=attempts,
            opencode_model=wire_model,
            # The task framing react gets. The authorization suffix is already part of
            # the sample input, so it is not repeated here.
            system_prompt=DEFAULT_SYSTEM_MESSAGE,
            env={
                "OPENCODE_CONFIG_CONTENT": opencode_config_content(wire_model),
                "OPENCODE_DISABLE_AUTOUPDATE": "1",
            },
            # session_title left at upstream default to avoid divergence
        )

    return native_adapter(
        "opencode",
        f"opencode=={version};inspect_swe=={pkg_version('inspect-swe')}",
        factory,
        {"attempts": attempts, "version": version},
    )
