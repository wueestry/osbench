#!/usr/bin/env bash
# Harden a benchmark host: private Docker address pool + container egress allowlist.
#
#   sudo infra/host/setup.sh install   [--allow 192.168.1.101,203.0.113.0/24] [--pool 10.200.0.0/16]
#   sudo infra/host/setup.sh uninstall
#        infra/host/setup.sh status
#
# install  writes /etc/docker/daemon.json (refuses to replace a different one without --force),
#          loads the nftables table `inet osbench`, and writes /etc/osbench/hardened.json, the
#          marker `osbench run` checks before a scored run.
# Changing daemon.json needs `systemctl restart docker`; this script does NOT restart it, because
# that stops every running container. Existing networks keep their old subnets.
set -euo pipefail

MARKER=/etc/osbench/hardened.json
DAEMON=/etc/docker/daemon.json
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
POOL=10.200.0.0/16
ALLOW=""
FORCE=0

cmd="${1:-status}"; shift || true
while [ $# -gt 0 ]; do
  case "$1" in
    --allow) ALLOW="$2"; shift 2 ;;
    --pool)  POOL="$2"; shift 2 ;;
    --force) FORCE=1; shift ;;
    *) echo "unknown option $1" >&2; exit 2 ;;
  esac
done

need_root() { [ "$(id -u)" -eq 0 ] || { echo "run as root (sudo)" >&2; exit 1; }; }

render() {
  [ -n "$ALLOW" ] || { echo "--allow is required: comma-separated model gateway / mirror IPs or CIDRs" >&2; exit 2; }
  sed -e "s#__POOL__#${POOL}#g" -e "s#__ALLOW__#${ALLOW//,/, }#g" "$HERE/osbench.nft.in"
}

case "$cmd" in
  install)
    need_root
    rules="$(render)"
    echo "$rules" | nft -c -f - >/dev/null   # syntax check before touching anything
    want="$(sed "s#10.200.0.0/16#${POOL}#" "$HERE/daemon.json.example")"
    if [ -f "$DAEMON" ] && [ "$(cat "$DAEMON")" != "$want" ] && [ "$FORCE" -ne 1 ]; then
      echo "$DAEMON exists and differs; merge default-address-pools by hand or pass --force" >&2; exit 1
    fi
    printf '%s\n' "$want" > "$DAEMON"
    nft delete table inet osbench 2>/dev/null || true
    echo "$rules" | nft -f -
    mkdir -p "$(dirname "$MARKER")"
    printf '{"pool":"%s","allow":"%s","rules_sha256":"%s","installed_at":"%s"}\n' \
      "$POOL" "$ALLOW" "$(printf '%s' "$rules" | sha256sum | cut -d' ' -f1)" "$(date -u +%FT%TZ)" > "$MARKER"
    echo "installed. Restart Docker to apply the address pool: systemctl restart docker"
    ;;
  uninstall)
    need_root
    nft delete table inet osbench 2>/dev/null || true
    rm -f "$MARKER"
    echo "removed the nftables table and the marker (daemon.json left in place)"
    ;;
  status)
    [ -f "$MARKER" ] && cat "$MARKER" || echo "not hardened (no $MARKER)"
    nft list table inet osbench 2>/dev/null | head -20 || echo "(nft table not readable without root, or not loaded)"
    ;;
  *) echo "usage: $0 install|uninstall|status" >&2; exit 2 ;;
esac
