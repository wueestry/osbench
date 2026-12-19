#!/usr/bin/env bash
# Harden a benchmark host: private Docker address pool + container egress allowlist.
#
#   sudo infra/host/setup.sh install   [--allow 192.168.1.101,203.0.113.0/24] [--pool 10.200.0.0/16]
#   sudo infra/host/setup.sh uninstall
#        infra/host/setup.sh status
#        infra/host/setup.sh render    --allow ... [--pool ...]   (prints the rules, changes nothing)
#
# install  writes /etc/docker/daemon.json (refuses to replace a different one without --force),
#          installs systemd units that load the nftables table `inet osbench` at every boot and
#          verify it every 30 s, and writes /etc/osbench/hardened.json, the marker `osbench run`
#          checks before a scored run together with the status file of that verification.
# Changing daemon.json needs `systemctl restart docker`; this script does NOT restart it, because
# that stops every running container. Existing networks keep their old subnets.
set -euo pipefail

MARKER=/etc/osbench/hardened.json
RULES=/etc/osbench/osbench.nft
LIBDIR=/usr/local/lib/osbench
UNITDIR=/etc/systemd/system
UNITS=(osbench-firewall.service osbench-firewall-check.service osbench-firewall-check.timer)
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
  local low high
  read -r low high < /proc/sys/net/ipv4/ip_local_port_range
  sed -e "s#__POOL__#${POOL}#g" -e "s#__ALLOW__#${ALLOW//,/, }#g" \
      -e "s#__EPHEMERAL__#${low}-${high}#g" "$HERE/osbench.nft.in"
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
    mkdir -p "$(dirname "$MARKER")"
    printf '%s\n' "$rules" > "$RULES"
    # Root runs these, so install copies rather than pointing units into the checkout.
    install -D -m 755 "$HERE/firewall.sh" "$LIBDIR/firewall.sh"
    for unit in "${UNITS[@]}"; do install -m 644 "$HERE/$unit" "$UNITDIR/$unit"; done
    systemctl daemon-reload
    systemctl enable osbench-firewall.service osbench-firewall-check.timer
    systemctl restart osbench-firewall.service osbench-firewall-check.timer
    printf '{"pool":"%s","allow":"%s","rules_sha256":"%s","installed_at":"%s"}\n' \
      "$POOL" "$ALLOW" "$(sha256sum "$RULES" | cut -d' ' -f1)" "$(date -u +%FT%TZ)" > "$MARKER"
    echo "installed. Restart Docker to apply the address pool: systemctl restart docker"
    ;;
  uninstall)
    need_root
    systemctl disable --now osbench-firewall-check.timer osbench-firewall.service 2>/dev/null || true
    for unit in "${UNITS[@]}"; do rm -f "$UNITDIR/$unit"; done
    systemctl daemon-reload
    nft delete table inet osbench 2>/dev/null || true
    rm -rf "$MARKER" "$RULES" "$LIBDIR" /run/osbench
    echo "removed the units, the nftables table and the marker (daemon.json left in place)"
    ;;
  status)
    [ -f "$MARKER" ] && cat "$MARKER" || echo "not hardened (no $MARKER)"
    cat /run/osbench/firewall.json 2>/dev/null || echo "firewall not verified (no /run/osbench/firewall.json)"
    nft list table inet osbench 2>/dev/null || echo "(nft table not readable without root, or not loaded)"
    ;;
  render) render ;;
  *) echo "usage: $0 install|uninstall|status|render" >&2; exit 2 ;;
esac
