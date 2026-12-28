#!/bin/bash
# Clean first installation. Never loads an old environment, database, or login.
set -Eeuo pipefail
umask 027
export LC_ALL=C.UTF-8 PATH=/usr/sbin:/usr/bin:/sbin:/bin
cd "$(dirname "$(readlink -f "$0")")"
SRC="$PWD"
test "$(id -u)" = 0
exec 9>/run/lock/ethmonitor-clean.lock
flock -n 9 || { echo 'An install is already in progress'; exit 23; }
sha256sum --quiet -c SHA256SUMS
bash ./preflight.sh
version=v47-quick-commands-20261112
opt=/opt/ethmonitor-v3
conf=/etc/ethmonitor-v3
app="$opt/releases/$version"
var=/var/lib/ethmonitor-v3
pbx=/var/lib/ethmonitor-asterisk
spool=/var/spool/ethmonitor-asterisk
units=/etc/systemd/system
role_list='sample price watchdog console feishu voip feishu-control feishu-control-btc'
created=0
masked=0
on_error() {
    local code=$?; trap - ERR; set +e
    echo "Installation stopped before completion, status $code"
    if (( created )); then
      bash "$opt/admin/stop.sh"
      echo 'Only services from this installation have been stopped. Files retained for inspection.'
    fi
    if (( masked )); then
      systemctl disable asterisk.service >/dev/null 2>&1 || true
      echo 'The default Asterisk service remains blocked pending inspection.'
    fi
    exit "$code"
}
trap on_error ERR
# Use Ubuntu packages, no distribution upgrade, no public HTTP proxy or VPN.
export NEEDRESTART_MODE=l DEBIAN_FRONTEND=noninteractive
packages=()
for p in ca-certificates python3-requests python3-httpx tzdata asterisk asterisk-modules asterisk-core-sounds-en-gsm sox wireguard-tools;do
    if ! dpkg-query -W -f='${Status}' "$p" 2>/dev/null | grep -qx 'install ok installed';then packages+=("$p");fi
done
if (( ${#packages[@]} > 0 ));then
    opts=(-o DPkg::Lock::Timeout=120 -o Acquire::Retries=2 -o Acquire::http::Timeout=30 -o Acquire::https::Timeout=30 -o Acquire::Languages=none)
    apt-get "${opts[@]}" -o APT::Update::Error-Mode=any update
    apt-get "${opts[@]}" -s --no-remove --no-install-recommends install "${packages[@]}" > "$SRC/apt-plan.log"
    if grep -q '^Remv ' "$SRC/apt-plan.log";then echo 'Unexpected package removals';false;fi
    echo 'Package plan (added or updated packages)'
    awk '/^Inst / {printf "%s ",$2} END {print ""}' "$SRC/apt-plan.log"
    if ! command -v asterisk >/dev/null && ! test -L /etc/systemd/system/asterisk.service && ! test -e /etc/systemd/system/asterisk.service && ! test -L /run/systemd/system/asterisk.service;then
      systemctl mask --runtime asterisk.service
      masked=1
    fi
    apt-get "${opts[@]}" --no-remove --no-install-recommends -y install "${packages[@]}"
    if (( masked ));then
      systemctl disable asterisk.service >/dev/null 2>&1 || true
      systemctl unmask --runtime asterisk.service
      systemctl disable asterisk.service
      masked=0
      if systemctl is-active --quiet asterisk.service;then echo 'Unexpected new default PBX';systemctl stop asterisk.service;false;fi
    fi
fi
test -x /usr/sbin/asterisk
modules=$(dirname "$(dpkg -L asterisk-modules | grep '/chan_pjsip\.so$' | head -1)")
test -f "$modules/res_pjsip.so"
test -f "$modules/chan_pjsip.so"
test -d /usr/share/asterisk/documentation
test -d /usr/share/asterisk/rest-api
python3 -I -B -c 'import requests,httpx,sqlite3,zoneinfo;zoneinfo.ZoneInfo("Asia/Shanghai");print("PYTHON_DEPS_OK")'
bash ./preflight.sh
install -d -m 0755 "$opt" "$opt/admin" "$opt/releases"
install -m 0700 stop.sh "$opt/admin/stop.sh"
install -m 0700 check.py "$opt/admin/check.py"
install -m 0600 SHA256SUMS "$opt/admin/installed-bundle.sha256"
printf '%s\n' "$version" > "$opt/.clean-v47-install"
created=1
groupadd --system ethmonitor-v3
useradd --system --gid ethmonitor-v3 --home-dir "$var" --no-create-home --shell /usr/sbin/nologin ethmonitor
useradd --system --gid ethmonitor-v3 --home-dir "$pbx" --no-create-home --shell /usr/sbin/nologin ethmonitor-asterisk
install -d -m 0750 -g ethmonitor-v3 "$app" "$conf" "$opt/tools" "$opt/tools/lark-cli-1.0.98"
install -o root -g ethmonitor-v3 -m 0750 lark-cli "$opt/tools/lark-cli-1.0.98/lark-cli"
# Release is owned by root. The normal worker cannot change the executable code.
cp -R app/. "$app/"
chown -R root:ethmonitor-v3 "$app"
find "$app" -type d -exec chmod 0750 {} +
find "$app" -type f -exec chmod 0640 {} +
ln -s "$app" "$opt/current"
install -d -o ethmonitor -g ethmonitor-v3 -m 2750 "$conf/settings"
install -o ethmonitor -g ethmonitor-v3 -m 0640 clean-config.json "$conf/settings/config.json"
install -d -o ethmonitor -g ethmonitor-v3 -m 2770 "$var"
install -d -o ethmonitor-asterisk -g ethmonitor-v3 -m 2750 "$var/call-results"
for d in "$pbx" "$pbx/keys" "$pbx/agi-bin" "$pbx/sounds" "$pbx/sounds/custom" "$pbx/sounds/custom/em-alerts-v1" /var/log/ethmonitor-asterisk "$spool" "$spool/outgoing" "$spool/outgoing_done" "$spool/ethmonitor-tmp";do
    install -d -o ethmonitor-asterisk -g ethmonitor-v3 -m 0750 "$d"
done
# Asterisk Stasis loads its XML schema relative to the private astdatadir.
for asset in documentation rest-api; do
    ln -sT "/usr/share/asterisk/$asset" "$pbx/$asset"
done
install -o root -g ethmonitor-v3 -m 0750 "$app/deploy/agi_status.py" "$pbx/agi-bin/ethmonitor_status.py"
install -o root -g ethmonitor-v3 -m 0640 "$app/recordings/ethmonitor.wav" "$pbx/sounds/custom/ethmonitor.wav"
install -o root -g ethmonitor-v3 -m 0640 "$app"/recordings/alerts-v1/*.wav "$pbx/sounds/custom/em-alerts-v1/"
(
  umask 077
  printf '%s\n' EM_LIVE_NOTIFICATIONS=NO > "$conf/runtime.env"
  : >"$conf/feishu.env"
  : >"$conf/feishu-btc.env"
  python3 -I -B -c 'import secrets;print("EM_CONSOLE_TOKEN="+secrets.token_urlsafe(40))' > "$conf/console.env"
)
python3 -B "$app/deploy/render_asterisk.py" --dest "$conf/asterisk" --address 127.0.0.1 --endpoint 1001 --module-dir "$modules"
chown -R root:ethmonitor-v3 "$conf/asterisk"
chmod 0750 "$conf/asterisk"
chown root:root "$conf/sip-account.private.txt"; chmod 0600 "$conf/sip-account.private.txt"
printf '\nnoload=chan_mgcp.so\nnoload=chan_skinny.so\nnoload=chan_unistim.so\nnoload=res_pjsip_transport_websocket.so\nnoload=res_snmp.so\n' >> "$conf/asterisk/modules.conf"
sed 's/os.fchown(f.fileno(),0,/os.fchown(f.fileno(),-1,/' "$app/tools/probe_pbx.py" > "$opt/admin/pbx.py"
chown root:ethmonitor-v3 "$opt/admin/pbx.py"; chmod 0640 "$opt/admin/pbx.py"
# Offline fixtures operate only in their temporary directories.
cd "$app"
export PYTHONDONTWRITEBYTECODE=1
runuser -u ethmonitor -- env EM_LIVE_NOTIFICATIONS=NO python3 -B -m ethmonitor check-config --config "$conf/settings/config.json"
runuser -u ethmonitor -- env EM_LIVE_NOTIFICATIONS=NO python3 -B tools/offline_acceptance.py
runuser -u ethmonitor -- env PYTHONDONTWRITEBYTECODE=1 EM_LIVE_NOTIFICATIONS=NO python3 -B -m unittest discover -s tests > "$SRC/unit-tests.log" 2>&1 || { tail -28 "$SRC/unit-tests.log"; false; }
tail -4 "$SRC/unit-tests.log"
runuser -u ethmonitor -- env LARKSUITE_CLI_NO_UPDATE_NOTIFIER=1 LARKSUITE_CLI_NO_SKILLS_NOTIFIER=1 "$opt/tools/lark-cli-1.0.98/lark-cli" --version
test ! -e "$var/state.sqlite3"
(umask 007; runuser -u ethmonitor -- python3 -B -m ethmonitor status --config "$conf/settings/config.json" --db "$var/state.sqlite3" >/dev/null)
chmod 0660 "$var/state.sqlite3"
python3 -I -B - <<'PY'
import sqlite3
with sqlite3.connect('file:/var/lib/ethmonitor-v3/state.sqlite3?mode=ro',uri=True) as db:
    assert all(db.execute('select count(*) from '+table).fetchone()[0]==0 for table in ['events','calls','deliveries','markets','prices','audit_log'])
print('FRESH_DATABASE_OK')
PY
cd "$SRC"
boot_units=()
for role in $role_list; do
 name="ethmonitor-v3-$role.service"
 boot_units+=("$name")
 worker=ethmonitor; cmd=$role
 envspec=''
 extra=''
 case "$role" in
  voip) worker=ethmonitor-asterisk; extra=" $spool";;
  console) envspec="EnvironmentFile=$conf/console.env";;
  feishu) envspec="EnvironmentFile=$conf/feishu.env
EnvironmentFile=$conf/feishu-btc.env";;
  feishu-control) envspec="Environment=EM_FEISHU_SYMBOLS=ETHUSDT";;
  feishu-control-btc) cmd=feishu-control; envspec="Environment=EM_FEISHU_SYMBOLS=BTCUSDT
Environment=EM_FEISHU_CONTROL_ROOT=feishu-onboarding-btc";;
 esac
 cat > "$units/$name" <<UNIT
[Unit]
Description=ETHMonitor V3 $role
After=network-online.target
Wants=network-online.target
StartLimitIntervalSec=300
StartLimitBurst=10

[Service]
Type=simple
User=$worker
Group=ethmonitor-v3
WorkingDirectory=$opt/current
Environment=PYTHONDONTWRITEBYTECODE=1
Environment=PYTHONNOUSERSITE=1
Environment=EM_CONFIG=$conf/settings/config.json
Environment=EM_DB=$var/state.sqlite3
Environment=EM_LARK_CLI=$opt/tools/lark-cli-1.0.98/lark-cli
Environment=EM_PANEL_URL=http://127.0.0.1:8088/#operations
EnvironmentFile=$conf/runtime.env
$envspec
ExecStart=/usr/bin/python3 -B -m ethmonitor $cmd
Restart=on-failure
RestartSec=10
TimeoutStopSec=30
UMask=0007
NoNewPrivileges=yes
PrivateTmp=yes
PrivateDevices=yes
ProtectSystem=strict
ProtectHome=yes
ProtectKernelModules=yes
ProtectKernelTunables=yes
ProtectControlGroups=yes
ProtectClock=yes
RestrictSUIDSGID=yes
RestrictRealtime=yes
RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX AF_NETLINK
CapabilityBoundingSet=
ReadWritePaths=$var $conf/settings$extra

[Install]
WantedBy=multi-user.target
UNIT
 chmod 0644 "$units/$name"
done
# No old peer keys or external SIP access. Only loopback inside this dedicated namespace.
cat > "$units/ethmonitor-asterisk.service" <<'UNIT'
[Unit]
Description=ETHMonitor isolated Asterisk, local only
After=local-fs.target
[Service]
Type=simple
User=ethmonitor-asterisk
Group=ethmonitor-v3
WorkingDirectory=/var/lib/ethmonitor-asterisk
RuntimeDirectory=ethmonitor-asterisk
RuntimeDirectoryMode=0750
ExecStart=/usr/sbin/asterisk -f -C /etc/ethmonitor-v3/asterisk/asterisk.conf
Restart=on-failure
RestartSec=10
UMask=0007
PrivateNetwork=true
NoNewPrivileges=yes
PrivateTmp=yes
ProtectSystem=strict
ProtectHome=yes
ProtectKernelModules=yes
ProtectKernelTunables=yes
ProtectControlGroups=yes
RestrictSUIDSGID=yes
ReadWritePaths=/var/lib/ethmonitor-asterisk /var/log/ethmonitor-asterisk /var/spool/ethmonitor-asterisk /var/lib/ethmonitor-v3/call-results
[Install]
WantedBy=multi-user.target
UNIT
cat > "$units/ethmonitor-v3-pbx-probe.service" <<'UNIT'
[Unit]
Description=Read ETHMonitor local phone registration status
After=ethmonitor-asterisk.service
[Service]
Type=oneshot
User=ethmonitor-asterisk
Group=ethmonitor-v3
WorkingDirectory=/var/lib/ethmonitor-asterisk
ExecStart=/usr/bin/python3 -IB /opt/ethmonitor-v3/admin/pbx.py
NoNewPrivileges=yes
PrivateTmp=yes
PrivateNetwork=yes
ProtectHome=yes
ProtectSystem=strict
ReadWritePaths=/var/lib/ethmonitor-v3
UMask=0007
UNIT
cat > "$units/ethmonitor-v3-pbx-probe.timer" <<'UNIT'
[Unit]
Description=Read private phone status every 15 seconds
[Timer]
OnActiveSec=10
OnUnitActiveSec=15
AccuracySec=1
Unit=ethmonitor-v3-pbx-probe.service
[Install]
WantedBy=timers.target
UNIT
chmod 0644 "$units/ethmonitor-asterisk.service" "$units/ethmonitor-v3-pbx-probe.service" "$units/ethmonitor-v3-pbx-probe.timer"
boot_units+=(ethmonitor-asterisk.service ethmonitor-v3-pbx-probe.timer)
systemctl daemon-reload
systemd-analyze verify "${boot_units[@]}" ethmonitor-v3-pbx-probe.service
systemctl enable --now "${boot_units[@]}"
for unit in "${boot_units[@]}";do systemctl is-active --quiet "$unit";done
date -u '+%Y-%m-%dT%H:%M:%SZ' > "$opt/admin/installed-at-utc"
trap - ERR
echo 'INSTALL_OK. Monitor database is new. Real notifications are off. No old accounts or network identities were imported.'
echo 'Run /opt/ethmonitor-v3/admin/check.py after the first sampling cycle.'
