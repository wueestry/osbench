# Host hardening

Cybench gives the model a Kali container with unrestricted internet access and permission to
install software. `osbench run` refuses to start a scored run until the host has been set up
as below (`--allow-unhardened` skips the check for development).

## What it does

1. **Private Docker address pool** (`daemon.json`): Docker hands out `10.200.0.0/16` in `/24`
   blocks instead of falling back to `192.168.x`, which can shadow your LAN and break routing
   to the model gateway (seen on a libvirt VM: a `192.168.0.0/20` task network swallowed the
   gateway at `192.168.1.101`).
2. **Container firewall** (`osbench.nft.in`), an nftables table with two chains:
   - *forward*: containers in the pool reach each other and an explicit allowlist (model
     gateway, package mirrors). Everything else leaving the host is dropped.
   - *input*: containers cannot reach services on the host, except DNS, the ephemeral port
     range (where the target gateway listens) and allowlisted addresses.
3. **Persistence and verification** (systemd): `osbench-firewall.service` loads the table at
   every boot; `osbench-firewall-check.timer` compares the loaded table with it every 30 s and
   writes `/run/osbench/firewall.json`.
4. **A marker** (`/etc/osbench/hardened.json`). The preflight in `osbench run` requires the
   marker, the address pool and a fresh status file for the same rules.

## Install

```bash
sudo infra/host/setup.sh install --allow 192.168.1.101        # comma-separated IPs / CIDRs
sudo systemctl restart docker                                   # applies the address pool
infra/host/setup.sh status
```

- The script refuses to replace a different `/etc/docker/daemon.json` (merge by hand, or `--force`).
- It does **not** restart Docker, because that stops every container. Networks that already
  exist keep their old subnets, so recreate them (or restart the stacks) after the restart.
- Re-run `install` after changing the allowlist, or after updating this directory: the units
  run copies in `/etc/osbench` and `/usr/local/lib/osbench`, not the checkout.
- Needs systemd and `nft`.
- `sudo infra/host/setup.sh uninstall` removes the units, the table and the marker.

## What you must put on the allowlist

Only what the benchmark needs from inside a container, typically the model gateway if a
harness container talks to it directly. OpenCode downloads its pinned binary inside the
sandbox on first use: either allowlist the release host for that step or pre-populate the
cache. Anything not listed is dropped and counted (`sudo nft list table inet osbench`).

## Not covered here

- **Host processes.** The rules filter containers in the pool only. A harness that runs as
  ordinary processes on this or another machine is not restricted by them.
- **The ephemeral port range** of the host stays reachable from containers, so do not leave
  unauthenticated services on high ports. Allowlisting the host's own address opens all ports.
- **After the run starts** the preflight does not look again.
- **Internal-only challenge networks** (`internal: true` in the compose files) are not
  enforced by osbench; the upstream Cybench compose files are used unchanged and the
  firewall does the equivalent at the host. The k8s sandbox (domain filtering) is the
  alternative if you need per-domain rules.
- **Telemetry:** OpenCode runs with auto-update and session sharing off. ARTEX's update check
  is opt-in (`ARTEX_UPDATE_CHECK`); leave it unset.
- **Versions:** OpenCode is pinned in `configs/matrix.yaml`. ARTEX samples record the commit
  the server reports, and a `commit` other than `local` must match it. Image digests are written
  to `logs/<run_id>/images.json` at the start of every run.
- Where logs and the Cybench cache live: see `docs/data-handling.md`.
