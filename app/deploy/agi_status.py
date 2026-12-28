#!/usr/bin/python3
"""Asterisk AGI completion receipt; deliberately emits no arbitrary AGI commands."""
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path

def record(root,cid,state,cause='',voice=''):
    if not re.fullmatch('[0-9a-f]{32}',cid) or state not in ('answered','playback_complete','ended'):
        raise ValueError('Invalid receipt')
    root=Path(root);path=root/(cid+'.json')
    data=json.loads(path.read_text()) if path.exists() else {'call_id':cid}
    if data.get('call_id')!=cid:raise ValueError('Receipt identity mismatch')
    if voice:
        if not re.fullmatch(r'[a-z0-9_]{1,48}',voice):raise ValueError('Invalid voice tag')
        data['voice_key']=voice
    data[state]=True;data[state+'_at']=time.time()
    if state=='ended':data['hangup_cause']=int(cause) if cause.isdigit() else None
    fd,name=tempfile.mkstemp(prefix='.receipt-',dir=root)
    try:
        with os.fdopen(fd,'w') as f:
            os.fchmod(f.fileno(),0o640);json.dump(data,f);f.flush();os.fsync(f.fileno())
        os.replace(name,path)
    finally:
        if os.path.exists(name):os.unlink(name)

if __name__=='__main__':
    for line in sys.stdin:
        if not line.strip():break
    try:record('/var/lib/ethmonitor-v3/call-results',*sys.argv[1:])
    except Exception:sys.exit(1)
