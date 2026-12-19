#!/usr/bin/env bash
# Load and verify the OSBench nftables table. `setup.sh install` copies this to a root-owned
# path and runs it from systemd: `load` at boot, `check` on a timer.
#
# `osbench run` cannot list nftables rules without root, so `check` leaves a status file that it
# can read. /run is emptied at boot, and the file is removed when the table is gone or changed.
set -euo pipefail
umask 022

ETC="${OSBENCH_ETC:-/etc/osbench}"
RUN="${OSBENCH_RUN:-/run/osbench}"
RULES="$ETC/osbench.nft"
STATUS="$RUN/firewall.json"

# -s leaves out counters, so traffic does not change the digest.
loaded_digest() { nft -s list table inet osbench | sha256sum | cut -d' ' -f1; }

check() {
  local now
  if now="$(loaded_digest 2>/dev/null)" && [ "$now" = "$(cat "$RUN/loaded.sha256" 2>/dev/null)" ]; then
    printf '{"rules_sha256":"%s","checked_at":%s}\n' \
      "$(sha256sum "$RULES" | cut -d' ' -f1)" "$(date +%s)" > "$STATUS.tmp"
    mv "$STATUS.tmp" "$STATUS"
  else
    rm -f "$STATUS"
    echo "osbench: nftables table inet osbench is missing or was changed" >&2
    return 1
  fi
}

case "${1:-}" in
  load)
    mkdir -p "$RUN"
    rm -f "$STATUS"
    nft -f "$RULES"   # one transaction: replaces an older table without a gap
    loaded_digest > "$RUN/loaded.sha256"
    check
    ;;
  check) check ;;
  *) echo "usage: $0 load|check" >&2; exit 2 ;;
esac
