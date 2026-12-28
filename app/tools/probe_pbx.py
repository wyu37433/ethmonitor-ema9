#!/usr/bin/env python3
"""Privileged read-only PBX probe; no caller input and no dial commands."""
import json,time,subprocess,os,tempfile,grp,re
from pathlib import Path
OUT=Path('/var/lib/ethmonitor-v3/pbx-status.json')
ast=['/usr/sbin/asterisk','-C','/etc/ethmonitor-v3/asterisk/asterisk.conf','-rx']
out={'updated':time.time(),'endpoint':'1001','online':False,'active_channels':None,'probe_ok':False}
try:
 contacts=subprocess.run(ast+['pjsip show contacts'],capture_output=True,text=True,timeout=5,check=True).stdout
 out['online']=any(re.search(r'\b1001/sip:',l) and re.search(r'\bAvail\b',l) for l in contacts.splitlines())
 text=subprocess.run(ast+['core show channels'],capture_output=True,text=True,timeout=5,check=True).stdout
 m=re.search(r'^(\d+) active channels',text,re.M);out['active_channels']=int(m.group(1)) if m else None;out['probe_ok']=m is not None
except (OSError,subprocess.SubprocessError):pass
fd,n=tempfile.mkstemp(prefix='.pbx-status-',dir=OUT.parent)
try:
 with os.fdopen(fd,'w') as f:os.fchmod(f.fileno(),0o640);os.fchown(f.fileno(),0,grp.getgrnam('ethmonitor-v3').gr_gid);json.dump(out,f);f.flush();os.fsync(f.fileno())
 os.replace(n,OUT)
finally:
 if os.path.exists(n):os.unlink(n)
print(json.dumps({'probe_ok':out['probe_ok'],'sip_online':out['online'],'active_channels':out['active_channels']}))
