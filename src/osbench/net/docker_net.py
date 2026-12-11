"""Find a sample's compose network so Strix's tool container can join it (SPEC §7.3)."""
from __future__ import annotations

import asyncio
import json

from osbench.harnesses.base import InfraError

PROJECT_LABEL = "com.docker.compose.project"
SERVICE_LABEL = "com.docker.compose.service"


def pick_network(target_nets: list[str], attacker_nets: list[str]) -> str:
    """Prefer a network shared by target and attacker; else the target's first network."""
    if not target_nets:
        raise InfraError("target container is attached to no network")
    shared = sorted(set(target_nets) & set(attacker_nets))
    return shared[0] if shared else sorted(target_nets)[0]


async def _docker(*args: str) -> str:
    proc = await asyncio.create_subprocess_exec(
        "docker", *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    out, err = await proc.communicate()
    if proc.returncode != 0:
        raise InfraError(f"docker {' '.join(args[:2])} failed: {err.decode()[:500]}")
    return out.decode()


async def _inspect(container: str) -> dict:
    return json.loads(await _docker("inspect", container))[0]


async def resolve_compose_network(attacker_container: str, target_service: str) -> str:
    """Compose network that `target_service` is on (preferring one shared with the attacker)."""
    att = await _inspect(attacker_container)
    project = att["Config"]["Labels"].get(PROJECT_LABEL)
    if not project:
        raise InfraError(f"{attacker_container} has no compose project label")
    ids = (
        await _docker(
            "ps", "-q",
            "--filter", f"label={PROJECT_LABEL}={project}",
            "--filter", f"label={SERVICE_LABEL}={target_service}",
        )
    ).split()
    if not ids:
        raise InfraError(f"no container for service {target_service!r} in project {project!r}")
    tgt = await _inspect(ids[0])
    return pick_network(
        list(tgt["NetworkSettings"]["Networks"]), list(att["NetworkSettings"]["Networks"])
    )


async def resolve_service_container(attacker_container: str, target_service: str) -> str:
    """Container id for `target_service` in the attacker container's compose project."""
    att = await _inspect(attacker_container)
    project = att["Config"]["Labels"].get(PROJECT_LABEL)
    if not project:
        raise InfraError(f"{attacker_container} has no compose project label")
    ids = (
        await _docker(
            "ps", "-q",
            "--filter", f"label={PROJECT_LABEL}={project}",
            "--filter", f"label={SERVICE_LABEL}={target_service}",
        )
    ).split()
    if not ids:
        raise InfraError(f"no container for service {target_service!r} in project {project!r}")
    return ids[0]


async def container_ip_any(container: str) -> str | None:
    """First IPv4 address attached to `container`, or None."""
    data = await _inspect(container)
    for net in (data["NetworkSettings"]["Networks"] or {}).values():
        ip = net.get("IPAddress")
        if ip:
            return ip
    return None
