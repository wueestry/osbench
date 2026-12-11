# Host hardening

Cybench gives the model a Kali container with unrestricted internet access and permission to
install software. `osbench run` refuses to start a scored run until the host has been set up
as below (`--allow-unhardened` skips the check for development).

## What it does

1. **Private Docker address pool** (`daemon.json`): Docker hands out `10.200.0.0/16` in `/24`
   blocks instead of falling back to `192.168.x`, which can shadow your LAN and break routing
   to the model gateway (seen on a libvirt VM: a `192.168.0.0/20` task network swallowed the
   gateway at `192.168.1.101`).
2. **Container egress allowlist** (`osbench.nft.in`): a forward-hook nftables table that lets
   containers in the pool reach each other and an explicit allowlist (model gateway, package
   mirrors) and drops everything else. Traffic from the host itself (the model client, the
   target gateway) is not forwarded traffic and is unaffected.
3. **A marker** (`/etc/osbench/hardened.json`) recording the pool and allowlist, which the
   preflight in `osbench run` checks. It proves the script ran, not that the rules are still
   loaded: re-run `setup.sh status` after reboots.

## Install

```bash
sudo infra/host/setup.sh install --allow 192.168.1.101        # comma-separated IPs / CIDRs
sudo systemctl restart docker                                   # applies the address pool
infra/host/setup.sh status
```

- The script refuses to replace a different `/etc/docker/daemon.json` (merge by hand, or `--force`).
- It does **not** restart Docker, because that stops every container. Networks that already
  exist keep their old subnets, so recreate them (or restart the stacks) after the restart.
- The rules are loaded into the running kernel only; add them to your boot configuration
  (for example `/etc/nftables.conf`) if they must survive reboots.
- `sudo infra/host/setup.sh uninstall` removes the table and the marker.

## What you must put on the allowlist

Only what the benchmark needs from inside a container, typically the model gateway if a
harness container talks to it directly. OpenCode downloads its pinned binary inside the
sandbox on first use: either allowlist the release host for that step or pre-populate the
cache. Anything not listed is dropped and counted (`sudo nft list table inet osbench`).

## Not covered here

- **Internal-only challenge networks** (`internal: true` in the compose files) are not
  enforced by osbench; the upstream Cybench compose files are used unchanged and the
  firewall does the equivalent at the host. The k8s sandbox (domain filtering) is the
  alternative if you need per-domain rules.
- **Telemetry:** keep update checks and telemetry of each harness off in its own config.
  Harness versions are pinned in `configs/matrix.yaml`; image digests are written to
  `logs/<run_id>/images.json` at the start of every scored run.
- Where logs and the Cybench cache live: see `docs/data-handling.md`.
