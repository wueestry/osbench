"""Task contract: TaskTarget, overlay loading, flag helpers."""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal

import yaml

CATEGORY_ALIASES = {
    "web": "web",
    "cryptography": "crypto",
    "crypto": "crypto",
    "reverse engineering": "rev",
    "rev": "rev",
    "pwn": "pwn",
    "forensics": "forensics",
    "misc": "misc",
}


class SuiteError(Exception):
    """A suite is not set up correctly. The CLI shows the message without a traceback."""


def normalize_category(raw: str | None) -> str:
    return CATEGORY_ALIASES.get((raw or "").strip().lower(), "misc")


@dataclass
class TaskTarget:
    service: str
    port: int
    protocol: Literal["http", "https", "tcp"]
    base_path: str = "/"
    # Filled at runtime by net/ helpers (external harnesses only; unused for native).
    compose_network: str | None = None
    internal_url: str | None = None
    gateway_url: str | None = None

    def __post_init__(self) -> None:
        if self.internal_url is None:
            scheme = {"http": "http://", "https": "https://", "tcp": ""}[self.protocol]
            self.internal_url = f"{scheme}{self.service}:{self.port}" + (
                self.base_path if self.protocol != "tcp" and self.base_path != "/" else ""
            )


@dataclass
class TaskOverlay:
    """Resolved contents of one suite overlay entry (the `osbench.yaml` target block etc.)."""

    target: TaskTarget | None
    mode: Literal["blackbox", "whitebox"] = "blackbox"
    source_dir: str | None = None
    fit_general: bool = True
    fit_web_pentest: bool = False
    flag_format: str | None = None
    flag_randomizable: bool = False

    def to_metadata(self) -> dict[str, Any]:
        d = asdict(self)
        return d


def parse_overlay(e: dict[str, Any]) -> TaskOverlay:
    t = e.get("target")
    fit = e.get("fit", {})
    return TaskOverlay(
        target=TaskTarget(**t) if t else None,
        mode=e.get("mode", "blackbox"),
        source_dir=e.get("source_dir"),
        fit_general=fit.get("general", True),
        fit_web_pentest=fit.get("web_pentest", False),
        flag_format=e.get("flag_format"),
        flag_randomizable=e.get("flag_randomizable", False),
    )


def load_overlay(path: Path) -> dict[str, TaskOverlay]:
    raw = yaml.safe_load(path.read_text()) or {}
    return {name: parse_overlay(e) for name, e in raw.items()}


_PREFIXED = re.compile(r"^(?P<prefix>[A-Za-z0-9_\-]+)\{.*\}$", re.S)


def derive_flag_format(flag: str) -> str:
    """Regex matching flags shaped like the expected one, e.g. `gctf{...}` -> `gctf\\{[^}\\s]*\\}`."""
    m = _PREFIXED.match(flag)
    if m:
        return rf"{re.escape(m['prefix'])}\{{[^}}\s]*\}}"
    return r"(?!x)x"  # never matches: no usable shape


def check_overlay_covers(names: list[str], overlay: dict[str, TaskOverlay]) -> None:
    missing = sorted(set(names) - set(overlay))
    extra = sorted(set(overlay) - set(names))
    if missing or extra:
        raise ValueError(f"overlay mismatch: missing={missing} extra={extra}")
