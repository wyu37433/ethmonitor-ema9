#!/usr/bin/env bash
# Stage/install only. Does not start services, open firewalls, enable notifications, or touch V1.
set -euo pipefail
umask 027
SRC=$(cd -- "$(dirname -- "$0")/.." && pwd)
export PYTHONPATH="$SRC"
if [[ "${1:-}" != --apply ]]; then
  printf '%s\n' 'PRECHECK_ONLY: no server writes' "Source=$SRC"
  command -v python3
  python3 -c 'import sys; assert sys.version_info >= (3,12); print("Python >=3.12 OK")'
  python3 -m unittest discover -s "$SRC/tests" -v
  exit
fi
[[ $EUID -eq 0 ]] || { echo 'Run installation as root'; exit 1; }
python3 -c 'import sys; assert sys.version_info >= (3,12), "Python >=3.12 is required"'
# An existing PBX must be audited/migrated in place, never silently duplicated.
if systemctl is-active --quiet asterisk.service; then
  echo "Existing asterisk.service is active; audit and migrate it before isolated installation. No writes made."
  exit 1
fi
ADDR=${EM_SIP_ADDRESS:?Set private VPN/LAN EM_SIP_ADDRESS before installation}
PYTHONPATH="$SRC" python3 -c 'from ethmonitor.config import private_address;import os;private_address(os.environ["EM_SIP_ADDRESS"])'
ip -j addr | python3 -c 'import json,sys,os; assert any(x.get("local")==os.environ["EM_SIP_ADDRESS"] for i in json.load(sys.stdin) for x in i.get("addr_info",[])), "Private SIP address is not assigned to this VPS"'
[[ ! -e /etc/ethmonitor-v3 ]] || { echo 'Existing /etc/ethmonitor-v3 found; audit/backup before any upgrade'; exit 1; }
for unit in ethmonitor-v3-sample ethmonitor-v3-feishu ethmonitor-v3-voip ethmonitor-v3-watchdog ethmonitor-v3-console ethmonitor-asterisk; do
  [[ ! -e "/etc/systemd/system/$unit.service" && ! -L "/etc/systemd/system/$unit.service" ]] || { echo "Existing unit found; audit before installation"; exit 1; }
done
[[ ! -e /opt/ethmonitor-v3/current.next && ! -L /opt/ethmonitor-v3/current.next ]] || { echo 'Existing activation temp path; audit first'; exit 1; }
if ! command -v asterisk >/dev/null; then
  [[ "${2:-}" == --install-asterisk ]] || { echo 'Asterisk missing. Use --install-asterisk after reviewing package install'; exit 1; }
  # Only for a newly installed package. Prevent its default public listener from starting.
  systemctl mask --runtime asterisk.service
  apt-get update
  DEBIAN_FRONTEND=noninteractive apt-get install -y asterisk
  systemctl disable asterisk.service
  systemctl unmask --runtime asterisk.service
fi
# Validate inputs and every path before user/group/package/config changes.
ENDPOINT=${EM_SIP_ENDPOINT:-1001}
[[ "$ENDPOINT" == 1001 || "$ENDPOINT" == 9001 ]] || { echo 'Invalid SIP endpoint'; exit 1; }
MODULES=${EM_ASTERISK_MODULE_DIR:-/usr/lib/asterisk/modules}
[[ -f "$MODULES/res_pjsip.so" && -f "$MODULES/chan_pjsip.so" ]] || { echo 'Verify EM_ASTERISK_MODULE_DIR: PJSIP modules missing'; exit 1; }
for d in ethmonitor deploy tools web recordings tests; do [[ -d "$SRC/$d" ]] || exit 1; done
[[ ! -e /opt/ethmonitor-v3/current || -L /opt/ethmonitor-v3/current ]] || { echo 'Current path must be a symlink'; exit 1; }
python3 -m unittest discover -s "$SRC/tests" -v
STAMP=$(date -u +%Y%m%dT%H%M%S)-$$
ROOT=/opt/ethmonitor-v3
RELEASE="$ROOT/releases/$STAMP"
mkdir -p "$ROOT/backups/$STAMP" "$RELEASE"
printf '%s\n' "$RELEASE" > "$ROOT/backups/$STAMP/new-release.txt"
if [[ -L "$ROOT/current" ]]; then readlink "$ROOT/current" > "$ROOT/backups/$STAMP/previous-current.txt"; elif [[ -e "$ROOT/current" ]]; then echo 'Current path is not a symlink; stopping'; exit 1; fi
getent group ethmonitor-v3 >/dev/null || groupadd --system ethmonitor-v3
id ethmonitor >/dev/null 2>&1 || useradd --system --home-dir /var/lib/ethmonitor-v3 --shell /usr/sbin/nologin ethmonitor
id ethmonitor-asterisk >/dev/null 2>&1 || useradd --system --home-dir /var/lib/ethmonitor-asterisk --shell /usr/sbin/nologin ethmonitor-asterisk
usermod -aG ethmonitor-v3 ethmonitor
usermod -aG ethmonitor-v3 ethmonitor-asterisk
# Copy only software and reviewed fixtures; never a developer DB, private key, or environment.
for d in ethmonitor deploy tools web recordings tests; do cp -a "$SRC/$d" "$RELEASE/"; done
cp "$SRC/config.example.json" "$RELEASE/"
mkdir -p "$RELEASE/evidence"
cp "$SRC/evidence/v1-function-hashes.json" "$RELEASE/evidence/"
chown -R root:root "$RELEASE"; chmod -R go-w "$RELEASE"
install -d -o root -g ethmonitor-v3 -m 0750 /etc/ethmonitor-v3
install -d -o ethmonitor -g ethmonitor-v3 -m 2750 /etc/ethmonitor-v3/settings
install -o ethmonitor -g ethmonitor-v3 -m 0660 "$SRC/config.example.json" /etc/ethmonitor-v3/settings/config.json
printf '%s\n' 'EM_LIVE_NOTIFICATIONS=NO' > /etc/ethmonitor-v3/runtime.env
printf '%s\n' '# Set FEISHU_APP_ID, FEISHU_APP_SECRET, FEISHU_CHAT_ID locally; never in chat' > /etc/ethmonitor-v3/feishu.env
python3 -c 'import secrets;print("EM_CONSOLE_TOKEN="+secrets.token_urlsafe(36))' > /etc/ethmonitor-v3/console.env
chmod 0600 /etc/ethmonitor-v3/*.env
python3 "$SRC/deploy/render_asterisk.py" --dest /etc/ethmonitor-v3/asterisk --address "$ADDR" --endpoint "$ENDPOINT" --module-dir "$MODULES"
EM_ENDPOINT="$ENDPOINT" python3 - <<'PY_CONFIG'
import json,os
from pathlib import Path
p=Path('/etc/ethmonitor-v3/settings/config.json')
c=json.loads(p.read_text());c['voip']['endpoint']=os.environ['EM_ENDPOINT']
c['notifications'].update(feishu_enabled=False,voip_enabled=False)
p.write_text(json.dumps(c,indent=2)+'\n');p.chmod(0o660)
PY_CONFIG
chown -R root:ethmonitor-v3 /etc/ethmonitor-v3/asterisk
install -d -o ethmonitor -g ethmonitor-v3 -m 2770 /var/lib/ethmonitor-v3
install -d -o ethmonitor-asterisk -g ethmonitor-v3 -m 2770 /var/lib/ethmonitor-v3/call-results
for p in /var/lib/ethmonitor-asterisk /var/lib/ethmonitor-asterisk/keys /var/lib/ethmonitor-asterisk/agi-bin /var/lib/ethmonitor-asterisk/sounds/custom /var/log/ethmonitor-asterisk /var/spool/ethmonitor-asterisk /var/spool/ethmonitor-asterisk/outgoing /var/spool/ethmonitor-asterisk/outgoing_done /var/spool/ethmonitor-asterisk/ethmonitor-tmp; do
  install -d -o ethmonitor-asterisk -g ethmonitor-v3 -m 0750 "$p"
done
install -o root -g ethmonitor-v3 -m 0750 "$SRC/deploy/agi_status.py" /var/lib/ethmonitor-asterisk/agi-bin/ethmonitor_status.py
install -o root -g ethmonitor-v3 -m 0640 "$SRC/recordings/ethmonitor.wav" /var/lib/ethmonitor-asterisk/sounds/custom/ethmonitor.wav
for role in sample feishu voip watchdog console; do
  UNIT="/etc/systemd/system/ethmonitor-v3-$role.service"
  [[ ! -e "$UNIT" ]] || { echo "Existing unit: $UNIT; stopping"; exit 1; }
  USER=ethmonitor; EXTRA=''; [[ $role != voip ]] || USER=ethmonitor-asterisk
  [[ $role != feishu ]] || EXTRA='EnvironmentFile=/etc/ethmonitor-v3/feishu.env'
  [[ $role != console ]] || EXTRA='EnvironmentFile=/etc/ethmonitor-v3/console.env'
  cat > "$UNIT" <<EOF
[Unit]
Description=ETHMonitor V3 $role (isolated from V1)
After=network-online.target
Wants=network-online.target
StartLimitIntervalSec=300
StartLimitBurst=10
[Service]
Type=simple
User=$USER
Group=ethmonitor-v3
WorkingDirectory=/opt/ethmonitor-v3/current
Environment=PYTHONUNBUFFERED=1
Environment=EM_CONFIG=/etc/ethmonitor-v3/settings/config.json
Environment=EM_DB=/var/lib/ethmonitor-v3/state.sqlite3
EnvironmentFile=/etc/ethmonitor-v3/runtime.env
$EXTRA
ExecStart=/usr/bin/python3 -m ethmonitor $role
Restart=on-failure
RestartSec=10
UMask=0007
NoNewPrivileges=yes
PrivateTmp=yes
ProtectSystem=strict
ProtectHome=yes
RestrictSUIDSGID=yes
ReadWritePaths=/var/lib/ethmonitor-v3 /etc/ethmonitor-v3/settings /var/spool/ethmonitor-asterisk
[Install]
WantedBy=multi-user.target
EOF
done
install -o root -g root -m 0644 "$SRC/deploy/ethmonitor-asterisk.service" /etc/systemd/system/ethmonitor-asterisk.service
systemctl daemon-reload
ln -s "$RELEASE" "$ROOT/current.next"; mv -Tf "$ROOT/current.next" "$ROOT/current"
printf '%s\n' "INSTALLED_RELEASE=$STAMP" 'SERVICES_NOT_STARTED; NOTIFICATIONS_OFF; FIREWALL_UNCHANGED; V1_UNCHANGED'
