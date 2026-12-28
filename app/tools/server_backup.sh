#!/usr/bin/env bash
# Root-local backup only. The archive includes secrets: never upload it or print its contents.
set -euo pipefail
[[ $EUID == 0 ]] || { echo 'Root required'; exit 1; }
umask 077
B=/root/ethmonitor-deployment-backups/$(date -u +%Y%m%dT%H%M%S)-$$
install -d -m 0700 "$B"
paths=()
for p in etc/asterisk etc/wireguard etc/ethmonitor-v3 etc/systemd/system/asterisk.service etc/systemd/system/ethmonitor-asterisk.service; do
 [[ ! -e /$p && ! -L /$p ]] || paths+=("$p")
done
while IFS= read -r -d '' p; do paths+=("${p#/}"); done < <(find /etc/systemd/system -maxdepth 1 -name 'ethmonitor-v3-*.service' -print0)
((${#paths[@]} > 0)) || { echo 'No configuration files found'; exit 1; }
tar -C / -cpf "$B/private-config.tar" "${paths[@]}"
chmod 0600 "$B/private-config.tar"
for unit in asterisk wg-quick@wg0 ethmonitor-asterisk ethmonitor-v3-{sample,feishu,voip,watchdog,console}; do
 printf '%s ' "$unit"; systemctl show "$unit" --property=ActiveState,SubState,UnitFileState --value 2>/dev/null | tr '\n' ' ' || printf 'unavailable '; echo
 done > "$B/service-states.txt"
[[ ! -L /opt/ethmonitor-v3/current ]] || readlink /opt/ethmonitor-v3/current > "$B/current-symlink.txt"
B="$B" python3 - <<'PY'
import os,sqlite3
from pathlib import Path
p=Path('/var/lib/ethmonitor-v3/state.sqlite3')
if p.is_file():
 source=sqlite3.connect(p.as_uri()+'?mode=ro',uri=True)
 target=sqlite3.connect(str(Path(os.environ['B'])/'state.sqlite3'))
 source.backup(target);assert target.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
 target.close();source.close()
PY
(cd "$B"; sha256sum private-config.tar > SHA256SUMS; sha256sum -c SHA256SUMS)
echo "BACKUP_VERIFIED=$B (root-local; contains secrets; do not upload)"
