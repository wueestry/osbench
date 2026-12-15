"""A scriptable stand-in for ArtexClient (the REST client), recording every call."""
from __future__ import annotations

from typing import Any


class FakeArtex:
    """Instances are built by the adapter; behaviour is configured through class attributes."""

    statuses: list[str] = ["done"]       # successive GET /api/tasks/{id} statuses (last repeats)
    outcome_tokens: dict[str, int] = {}
    findings_payload: list[dict[str, Any]] = []
    calls: list[tuple] = []

    def __init__(self, cfg: Any):
        self.cfg = cfg
        self._polls = 0

    @classmethod
    def reset(cls, **kw: Any) -> None:
        cls.statuses = kw.get("statuses", ["done"])
        cls.outcome_tokens = kw.get("outcome_tokens", {})
        cls.findings_payload = kw.get("findings", [])
        cls.calls = []

    # lifecycle
    async def __aexit__(self, *exc: object) -> None:
        self.calls.append(("close",))

    async def preflight(self) -> dict[str, Any]:
        return {"ok": True}

    async def profiles(self) -> list[dict[str, Any]]:
        return [{"id": 1, "model": "m", "format": "openai-responses"}]

    async def pick_profile(self, configured: list[int] | None) -> list[int]:
        return configured or [1]

    # task flow
    async def create_company(self, name: str, scope: list[dict[str, str]]) -> int:
        self.calls.append(("create_company", name))
        return 3

    async def create_task(self, body: dict[str, Any]) -> dict[str, Any]:
        self.calls.append(("create_task", body["timeout_seconds"]))
        return {"id": "7"}

    async def approve_scope(self, task_id: str, entry: dict[str, str]) -> None:
        self.calls.append(("approve_scope", entry["value"]))

    async def task(self, task_id: str) -> dict[str, Any]:
        i = min(self._polls, len(self.statuses) - 1)
        self._polls += 1
        return {"id": task_id, "status": self.statuses[i]}

    async def outcome(self, task_id: str) -> dict[str, Any]:
        return {"tokens": self.outcome_tokens, "tool_calls": 3}

    async def findings(self, task_id: str) -> list[dict[str, Any]]:
        return self.findings_payload

    async def finding(self, finding_id: Any) -> dict[str, Any]:
        return {}

    async def report(self, task_id: str) -> str:
        return ""

    async def nodes(self, task_id: str) -> Any:
        return {}

    async def control_batch(self, ids: list[str], action: str, *, ignore_errors: bool = False) -> None:
        self.calls.append(("control", action))

    async def archive_task(self, task_id: str) -> None:
        self.calls.append(("archive", task_id))

    async def delete_company(self, company_id: int) -> None:
        self.calls.append(("delete_company", company_id))

    async def ensure_dir(self, path: str) -> None:
        self.calls.append(("ensure_dir", path))

    async def upload(self, directory: str, source: Any) -> None:
        self.calls.append(("upload", directory, source.name))
