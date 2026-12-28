#!/bin/bash
set -euo pipefail
export LC_ALL=C
source /etc/os-release
printf 'Host %s | %s | %s | %s cores\n' "$(hostname)" "$PRETTY_NAME" "$(uname -m)" "$(nproc)"
df -h / /opt /var 2>/dev/null | awk '!seen[$1]++'
free -h | head -3
[[ "$(id -u)" = 0 ]] || { echo "Administrative terminal required"; exit 10; }
[[ "$ID" = ubuntu && "$(dpkg --print-architecture)" = amd64 ]] || { echo "Verify system compatibility first"; exit 11; }
[[ -d /run/systemd/system ]] || { echo "No systemd"; exit 12; }
python3 -B -c 'import sqlite3,sys;print("Python",sys.version.split()[0],"SQLite",sqlite3.sqlite_version);assert sys.version_info[:2]>=(3,12)'
[[ "$(df -Pm /var | tail -1 | awk '{print $4}')" -gt 350 && "$(df -Pm /opt | tail -1 | awk '{print $4}')" -gt 100 ]] || { echo "Review free space before installing"; exit 13; }
echo 'Current system services'
systemctl list-unit-files --no-pager --no-legend | awk '$1 ~ /^(ethmonitor|asterisk|caddy\.|nginx\.|wg-quick@|remote-desktop-commander|ssh\.|docker\.)/ {print $1,$2}'
echo 'Existing relevant packages'
dpkg-query -W -f='${Package} ${Status} ${Version}\n' python3-requests python3-httpx wireguard-tools asterisk caddy sox sqlite3 2>/dev/null | grep 'install ok installed' || true
echo 'Monitor paths'
clash=0
for d in /etc/ethmonitor-v3 /opt/ethmonitor-v3 /var/lib/ethmonitor-v3 /var/lib/ethmonitor-asterisk /var/spool/ethmonitor-asterisk /var/log/ethmonitor-asterisk /etc/systemd/system/ethmonitor* /etc/logrotate.d/ethmonitor-v3; do
 if [[ -e "$d" || -L "$d" ]]; then echo "EXISTING $d";clash=1; fi
done
for user in ethmonitor ethmonitor-asterisk; do
 if getent passwd "$user" >/dev/null;then echo "EXISTING USER $user";clash=1;fi
done
if getent group ethmonitor-v3 >/dev/null;then echo 'EXISTING GROUP ethmonitor-v3';clash=1;fi
if systemctl is-active --quiet asterisk.service; then echo 'EXISTING PBX';clash=1;fi
if systemctl list-unit-files --no-pager --no-legend | grep '^ethmonitor' >/dev/null; then echo 'EXISTING MONITOR UNITS';clash=1;fi
for cmd in ss systemctl install runuser apt-get sha256sum;do command -v "$cmd" >/dev/null || { echo "Missing $cmd"; exit 15; };done
if ss -H -lntu | awk '$5 ~ /:(8088|5068)$/ {print $1,$5;found=1} END{exit !found}'; then echo 'PORT CONFLICT';clash=1;fi
if [[ "$clash" -ne 0 ]];then echo 'PREEXISTING INSTALLATION OR CONFLICT. Do not overwrite.'; exit 16;fi
echo 'PREFLIGHT_OK'
