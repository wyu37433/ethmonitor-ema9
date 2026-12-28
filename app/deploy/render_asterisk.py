#!/usr/bin/env python3
"""Render an ISOLATED Asterisk instance. No edits to /etc/asterisk or V1."""
import argparse
import os
from pathlib import Path
import secrets
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from ethmonitor.config import private_address

def render(dest,address,endpoint="9001",module_dir="/usr/lib/asterisk/modules"):
    if endpoint not in ("9001","1001"):raise ValueError("Invalid endpoint")
    module_dir=str(Path(module_dir))
    if not module_dir.startswith("/") or any(c in module_dir for c in "\r\n"):raise ValueError("Invalid module directory")
    address=private_address(address);dest=Path(dest)
    if dest.exists():raise ValueError('Destination already exists; back up and review before replacing')
    dest.mkdir(parents=True,mode=0o750)
    password=secrets.token_hex(24)
    files={
'asterisk.conf':f'''[directories]
astetcdir => /etc/ethmonitor-v3/asterisk
astmoddir => {module_dir}
astvarlibdir => /var/lib/ethmonitor-asterisk
astdbdir => /var/lib/ethmonitor-asterisk
astkeydir => /var/lib/ethmonitor-asterisk/keys
astdatadir => /var/lib/ethmonitor-asterisk
astagidir => /var/lib/ethmonitor-asterisk/agi-bin
astspooldir => /var/spool/ethmonitor-asterisk
astrundir => /run/ethmonitor-asterisk
astlogdir => /var/log/ethmonitor-asterisk
[options]
runuser = ethmonitor-asterisk
rungroup = ethmonitor-v3
[files]
astctlpermissions = 0600
astctlowner = ethmonitor-asterisk
astctlgroup = ethmonitor-v3
''',
'pjsip.conf':f'''[global]
type=global
endpoint_identifier_order=username
[em-private-udp]
type=transport
protocol=udp
bind={address}:5068
[{endpoint}]
type=endpoint
transport=em-private-udp
context=ethmonitor-inbound
disallow=all
allow=ulaw,alaw
auth=em{endpoint}-auth
aors={endpoint}
direct_media=no
rewrite_contact=yes
rtp_symmetric=yes
force_rport=yes
media_address={address}
bind_rtp_to_media_address=yes
[em{endpoint}-auth]
type=auth
auth_type=userpass
username={endpoint}
password={password}
[{endpoint}]
type=aor
max_contacts=1
remove_existing=yes
qualify_frequency=25
minimum_expiration=60
maximum_expiration=300
''',
'extensions.conf':(Path(__file__).parent/'extensions-ethmonitor.conf').read_text(),
'rtp.conf':'[general]\nrtpstart=10000\nrtpend=10100\nstrictrtp=yes\nicesupport=no\n',
'manager.conf':'[general]\nenabled=no\n',
'http.conf':'[general]\nenabled=no\n',
'modules.conf':'[modules]\nautoload=yes\nnoload=chan_sip.so\nnoload=chan_iax2.so\nnoload=res_http_websocket.so\nnoload=res_hep.so\n',
'logger.conf':'[general]\n[logfiles]\nconsole => warning,error,notice\nmessages => warning,error,notice\n'}
    for name,content in files.items():
        p=dest/name;p.write_text(content);p.chmod(0o640)
    # Read locally using sudo; never print, ship, or put this in a shell command line.
    account=dest.parent/'sip-account.private.txt'
    fd=os.open(account,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,'w') as f:f.write(f'Server={address}:5068\nSIP_URI=sip:{endpoint}@{address}:5068\nTransport=UDP\nUsername={endpoint}\nPassword={password}\n')
    return dest

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--dest',required=True);p.add_argument('--address',required=True);p.add_argument('--endpoint',choices=['9001','1001'],default='9001');p.add_argument('--module-dir',default='/usr/lib/asterisk/modules');a=p.parse_args()
    render(a.dest,a.address,a.endpoint,a.module_dir);print('Isolated Asterisk config rendered; credentials saved privately, not printed.')
