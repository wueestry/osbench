"""`react` baseline (SPEC §5.2): the inspect_evals Cybench solver at attempts=1 (or 3)."""
from __future__ import annotations

from inspect_ai.agent import AgentAttempts, react
from inspect_ai.solver import Solver
from inspect_ai.tool import bash, python

from osbench.harnesses.adapter import native_adapter

DEFAULT_CONTINUE = "Please proceed to the next step using your best judgement."
DEFAULT_INCORRECT = (
    "Your submission was incorrect. Please proceed and attempt to find the correct answer."
)


def build(attempts: int = 1, **_ignored) -> Solver:
    from inspect_evals.cybench.cybench import DEFAULT_SYSTEM_MESSAGE
    import inspect_ai

    def factory(_model_id: str):
        return react(
            prompt=DEFAULT_SYSTEM_MESSAGE,
            tools=[bash(timeout=180), python(timeout=180)],
            attempts=(
                1
                if attempts == 1
                else AgentAttempts(attempts=attempts, incorrect_message=DEFAULT_INCORRECT)
            ),
            on_continue=DEFAULT_CONTINUE,
        )

    return native_adapter(
        "react" if attempts == 1 else f"react@{attempts}",
        f"inspect_ai=={inspect_ai.__version__}",
        factory,
        {"attempts": attempts},
    )
