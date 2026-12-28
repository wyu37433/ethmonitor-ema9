#!/usr/bin/env bash
# Read-only. Never print WG keys, SIP auth config, environment values, or raw journal logs.
set -uo pipefail
SOURCE=${1:-/opt/ethmonitor-v3/staging/work-release/ETHMonitor_V3}
printf 'AUDIT_UTC='; date -u +%FT%TZ
printf '\n---OS---\n'; uname -sr; python3 --version
printf '\n---SOURCE---\n'
if [[ -d "$SOURCE" ]]; then
  printf 'SOURCE_PRESENT\n'; sha256sum "$SOURCE/deploy/bootstrap.sh"
  find "$SOURCE" -maxdepth 2 -type f \( -name '*.py' -o -name '*.sh' -o -name '*.service' \) -printf '%P\n' | sort
else printf 'SOURCE_MISSING\n'; fi
printf '\n---SERVICE STATES---\n'
for unit in asterisk wg-quick@wg0 ethmonitor-asterisk ethmonitor-v3-{sample,feishu,voip,watchdog,console}; do
 printf '%s ' "$unit"; systemctl show "$unit" --property=ActiveState,SubState,UnitFileState --value 2>/dev/null | tr '\n' ' '; echo
 done
printf '\n---NETWORK (NO KEYS)---\n'; ip -brief address; ip route get 10.77.0.2 2>/dev/null || true
ss -lntup | grep -E '(:22 |:51820 |:506[018] |:4569 |:5038 |:8088 |:8089 )' || true
if command -v wg >/dev/null; then
 printf 'WG_LISTEN_PORT='; wg show wg0 listen-port 2>/dev/null || true
 wg show wg0 latest-handshakes 2>/dev/null | awk '{print "WG_HANDSHAKE_UNIX=" $2}'
 wg show wg0 transfer 2>/dev/null | awk '{print "WG_RX_BYTES=" $2, "WG_TX_BYTES=" $3}'
 wg show wg0 allowed-ips 2>/dev/null | awk '{$1="";sub(/^ /,"");print "WG_ALLOWED_IPS=" $0}'
fi
printf '\n---PBX READ ONLY---\n'
if command -v asterisk >/dev/null; then
 for cmd in 'core show version' 'core show channels count' 'module show like chan_sip' 'module show like chan_iax2' 'module show like chan_pjsip' 'pjsip show transports' 'pjsip show endpoints'; do
 printf '\n%s\n' "$cmd"; asterisk -rx "$cmd" 2>/dev/null || true
 done
fi
printf '\n---CONFIG FLAGS AND CREDENTIAL PRESENCE ONLY---\n'
python3 - <<'PY'
import json
from pathlib import Path
for p in (Path('/etc/ethmonitor-v3/settings/config.json'),):
 if p.is_file():
  try:
   d=json.loads(p.read_text()); n=d.get('notifications',{})
   print('TRADING_DISABLED=',d.get('trading_enabled') is False)
   print('FEISHU_CONFIG_ENABLED=',n.get('feishu_enabled'))
   print('VOIP_CONFIG_ENABLED=',n.get('voip_enabled'))
   print('SIP_ENDPOINT=',d.get('voip',{}).get('endpoint'))
  except Exception as e:print('CONFIG_READ_ERROR=',type(e).__name__)
p=Path('/etc/ethmonitor-v3/runtime.env')
if p.is_file():
 vals=dict(l.split('=',1) for l in p.read_text().splitlines() if '=' in l and not l.lstrip().startswith('#'))
 print('MASTER_GATE_OFF=',vals.get('EM_LIVE_NOTIFICATIONS','NO').strip()!='YES')
p=Path('/etc/ethmonitor-v3/feishu.env')
if p.is_file():
 vals=dict(l.split('=',1) for l in p.read_text().splitlines() if '=' in l and not l.lstrip().startswith('#'))
 for k in ('FEISHU_APP_ID','FEISHU_APP_SECRET','FEISHU_CHAT_ID'):print(k+'_PRESENT=',bool(vals.get(k,'').strip()))
PY
printf '\nAUDIT_COMPLETE (no calls; no notifications; no server changes)\n'
