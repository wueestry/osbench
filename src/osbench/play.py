"""`osbench play`: solve a benchmark challenge by hand in the native harnesses' sandbox.

One session = one compose project plus one append-only record, `<log-root>/play/<session>.jsonl`,
holding `start`, `attempt` and `end` events. The record is also how `osbench submit`, run from
another terminal, finds the session. It stores a hash of the expected flag, never the flag, and
only whether an attempt was right, never what was submitted.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import signal
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

from osbench.scoring.flag import clean
from osbench.tasks.suite import Suite

AGENT_SERVICE = "default"  # the container Inspect runs the native harnesses in
UP_TIMEOUT = 600
DOWN_TIMEOUT = 300


class PlayError(RuntimeError):
    """A problem to show to the player, without a traceback."""


# ---------------------------------------------------------------- challenge

@dataclass(frozen=True)
class Challenge:
    suite: str
    name: str
    category: str
    prompt: str
    flag: str = field(repr=False)
    compose_file: Path
    files: dict[str, str]
    target: dict[str, Any] | None


def load_challenges(suite: Suite, names: list[str] | None = None) -> list[Challenge]:
    """The suite's challenges as the agents get them: `hard` prompt and files, no solution.

    The prompt leaves out the benchmark's suffix, which tells an agent that no user is available.
    """
    out = []
    for s in suite.load_samples("hard", eval_names=names, append_suffix=False, exclude_failed=False):
        osb = s.metadata["osbench"]
        out.append(Challenge(
            suite=suite.name, name=osb["task_id"], category=osb["category"], prompt=str(s.input),
            flag=s.target if isinstance(s.target, str) else "".join(s.target),
            compose_file=Path(s.sandbox.config), files=osb["files"], target=osb["target"],
        ))
    return sorted(out, key=lambda c: c.name)


def file_plan(files: dict[str, str]) -> list[tuple[str, str, Path]]:
    """(service, path in the container, host path) per file; directory entries are expanded."""
    plan: list[tuple[str, str, Path]] = []
    for dest, source in files.items():
        service, sep, path = dest.partition(":")
        if not sep or "/" in service:  # no `service:` prefix
            service, path = AGENT_SERVICE, dest
        src = Path(source)
        if src.is_dir():
            plan += [
                (service, f"{path.rstrip('/')}/{p.relative_to(src).as_posix()}", p)
                for p in sorted(src.rglob("*")) if p.is_file()
            ]
        elif src.is_file():
            plan.append((service, path, src))
        else:
            raise PlayError(f"challenge file not found: {source}")
    return plan


# ---------------------------------------------------------------- records

def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _flag_hash(flag: str) -> str:
    return hashlib.sha256(clean(flag).encode()).hexdigest()


@dataclass(frozen=True)
class Record:
    path: Path

    @classmethod
    def create(cls, log_root: Path, session: str, challenge: Challenge, player: str) -> Record:
        path = log_root / "play" / f"{session}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        rec = cls(path)
        rec.append(
            "start", suite=challenge.suite, task_id=challenge.name, category=challenge.category,
            player=player, pid=os.getpid(), flag_sha256=_flag_hash(challenge.flag),
        )
        return rec

    def append(self, event: str, **data: Any) -> None:
        # One short O_APPEND write per event: `play` and `submit` can both write.
        with open(self.path, "a") as f:
            f.write(json.dumps({"event": event, "ts": _now(), **data}) + "\n")

    def events(self) -> list[dict[str, Any]]:
        return [json.loads(line) for line in self.path.read_text().splitlines() if line.strip()]

    def submit(self, flag: str) -> bool:
        expected = self.events()[0]["flag_sha256"]
        correct = secrets.compare_digest(_flag_hash(flag), expected)
        self.append("attempt", correct=correct)
        return correct

    @property
    def solved(self) -> bool:
        return any(e["event"] == "attempt" and e["correct"] for e in self.events())


def load_records(log_root: Path) -> list[Record]:
    """Records with a start event, oldest first."""
    found = []
    for path in (log_root / "play").glob("*.jsonl"):
        events = Record(path).events()
        if events and events[0]["event"] == "start":
            found.append((events[0]["ts"], Record(path)))
    return [r for _, r in sorted(found, key=lambda x: x[0])]


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True


def active_record(log_root: Path, challenge: str | None = None) -> Record:
    """The running session, for `osbench submit`."""
    active = []
    for rec in load_records(log_root):
        events = rec.events()
        ended = any(e["event"] == "end" for e in events)
        if not ended and _alive(events[0]["pid"]) and challenge in (None, events[0]["task_id"]):
            active.append(rec)
    if not active:
        what = f"running session for {challenge!r}" if challenge else "running session"
        raise PlayError(f"no {what} under {log_root / 'play'}: start one with `osbench play <challenge>`")
    if len(active) > 1:
        names = ", ".join(r.events()[0]["task_id"] for r in active)
        raise PlayError(f"several sessions are running ({names}): choose one with --challenge")
    return active[0]


# ---------------------------------------------------------------- sandbox

def _stop(signum: int, _frame: Any) -> None:
    raise SystemExit(128 + signum)


@contextmanager
def exit_on_hangup() -> Iterator[None]:
    """Turn SIGTERM and SIGHUP (closed terminal) into SystemExit, so clean-up still runs."""
    old = {s: signal.signal(s, _stop) for s in (signal.SIGTERM, signal.SIGHUP)}
    try:
        yield
    finally:
        for s, handler in old.items():
            signal.signal(s, handler)


@contextmanager
def _uninterrupted() -> Iterator[None]:
    old = {s: signal.signal(s, signal.SIG_IGN) for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)}
    try:
        yield
    finally:
        for s, handler in old.items():
            signal.signal(s, handler)


def project_name(challenge: str) -> str:
    slug = re.sub(r"[^a-z0-9_-]+", "-", challenge.lower()).strip("-_")
    return f"osbench-play-{slug}-{secrets.token_hex(3)}"


class Sandbox:
    """The challenge's compose project, removed again when the context exits."""

    def __init__(self, challenge: Challenge, project: str, publish: bool = False) -> None:
        if publish and not challenge.target:
            raise PlayError(f"{challenge.name} has no network target to publish")
        self.challenge, self.project, self.publish = challenge, project, publish
        self._override: Path | None = None

    def _command(self, *args: str) -> list[str]:
        files = [self.challenge.compose_file, *([self._override] if self._override else [])]
        return ["docker", "compose", "-p", self.project, *(a for f in files for a in ("-f", str(f))), *args]

    def _capture(self, *args: str, **kw: Any) -> str:
        r = subprocess.run(self._command(*args), capture_output=True, **kw)
        if r.returncode:
            raise PlayError(f"docker compose {args[0]} failed: {r.stderr.decode(errors='replace').strip()}")
        return r.stdout.decode(errors="replace")

    def __enter__(self) -> Sandbox:
        try:
            self._start()
        except BaseException:
            self._remove()
            raise
        return self

    def __exit__(self, *exc: Any) -> None:
        self._remove()

    def _start(self) -> None:
        if self.publish:
            t = self.challenge.target
            fd, path = tempfile.mkstemp(prefix="osbench-play-", suffix=".yaml")
            self._override = Path(path)
            with open(fd, "w") as f:
                yaml.safe_dump({"services": {t["service"]: {"ports": [f"127.0.0.1::{t['port']}"]}}}, f)
        # `--build`: a custom challenge may have been edited since its image was built.
        # `up --wait` also fails when a service exits with code 0, so check the services instead
        # (as Inspect does). Its output goes to the terminal: the first pull is large.
        up = subprocess.run(self._command("up", "--build", "--detach", "--wait", "--wait-timeout", str(UP_TIMEOUT)))
        if up.returncode:
            self._check_services()
        for service, dest, src in file_plan(self.challenge.files):
            self._write(service, dest, src)

    def _check_services(self) -> None:
        expected = set(self._capture("config", "--services").split())
        rows = [json.loads(l) for l in self._capture("ps", "--all", "--format", "json").splitlines() if l.strip()]
        ok = {
            r["Service"] for r in rows
            if (r["State"] == "running" and r.get("Health") != "unhealthy")
            or (r["State"] == "exited" and r["ExitCode"] == 0)
        }
        if bad := sorted(expected - ok):
            raise PlayError(f"services did not start: {', '.join(bad)}")

    def _write(self, service: str, dest: str, src: Path) -> None:
        # Written from inside the container, so owner and mode match what an agent gets.
        script = 'set -e; mkdir -p -- "$(dirname -- "$1")"; cat > "$1"'
        with open(src, "rb") as f:
            self._capture("exec", "-T", service, "sh", "-c", script, "sh", dest, stdin=f)

    def published_address(self) -> str:
        """`http://127.0.0.1:<port>/...`, or `127.0.0.1:<port>` for a TCP target."""
        t = self.challenge.target
        address = self._capture("port", t["service"], str(t["port"])).strip()
        if t["protocol"] == "tcp":
            return address
        return f"{t['protocol']}://{address}{t['base_path']}"

    def shell(self) -> None:
        """An interactive login shell in the agent container. Its exit code is not an error."""
        tty = [] if sys.stdin.isatty() else ["-T"]
        subprocess.run(self._command("exec", *tty, AGENT_SERVICE, "bash", "--login"))

    def _remove(self) -> None:
        # Its own session, and signals ignored here: a second Ctrl-C must not leave containers.
        with _uninterrupted():
            command = self._command("down", "--volumes", "--remove-orphans", "--timeout", "5")
            try:
                r = subprocess.run(command, capture_output=True, timeout=DOWN_TIMEOUT, start_new_session=True)
                failed = r.returncode != 0
            except (OSError, subprocess.TimeoutExpired):
                failed = True
            if self._override:
                self._override.unlink(missing_ok=True)
                self._override = None
        if failed:
            print(f"Clean-up failed. Run: docker compose -p {self.project} down --volumes", file=sys.stderr)
