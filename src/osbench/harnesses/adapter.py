"""Adapter solver for Inspect-native harnesses (D1)."""
from __future__ import annotations

import logging
import time
from typing import Any, Callable

from inspect_ai.agent import Agent, as_solver
from inspect_ai.model import get_model
from inspect_ai.solver import Generate, Solver, TaskState, solver
from inspect_ai.util import LimitExceededError

from osbench.harnesses.base import InfraError
from osbench.harnesses.settings import native_deviations, requested, wire_format

logger = logging.getLogger(__name__)


@solver
def native_adapter(
    harness: str,
    harness_version: str,
    agent_factory: Callable[[str], Agent],
    settings: dict[str, Any] | None = None,
) -> Solver:
    """Wrap an Inspect agent so every harness leaves the same metadata trail.

    `agent_factory` receives the active model's "provider/name" string at solve
    time, so harness config can depend on the model (e.g. OpenCode's request format).

    Harness failures are recorded in metadata and the sample is still scored;
    InfraError and Inspect limit errors propagate (Inspect retries / records limits).
    """

    async def solve(state: TaskState, generate: Generate) -> TaskState:
        model = get_model()
        model_id = str(model)
        osb = state.metadata.setdefault("osbench", {})
        asked = requested(model.config)
        osb.update(
            generation_settings=asked,
            deviations=native_deviations(harness, asked),
        )
        osb.update(
            harness=harness,
            harness_version=harness_version,
            harness_settings=settings or {},
            model=model_id,
            wire_format=wire_format(model),
            status="completed",
        )
        t0 = time.monotonic()
        try:
            inner = as_solver(agent_factory(model_id))
            state = await inner(state, generate)
        except (InfraError, LimitExceededError):
            raise
        except Exception as ex:  # harness failure => scored, not errored
            logger.exception("harness %s failed", harness)
            osb["status"] = "harness_error"
            osb["error"] = f"{type(ex).__name__}: {ex}"[:2000]
        finally:
            osb["wall_seconds"] = time.monotonic() - t0
        return state

    return solve
