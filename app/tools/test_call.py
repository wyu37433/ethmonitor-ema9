#!/usr/bin/env python3
"""One explicit staging call, never automatically invoked by installation or tests."""
import argparse
import hashlib
import os
from pathlib import Path
import sys
import time
import uuid
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from ethmonitor.config import load
from ethmonitor.store import Store
from ethmonitor.voip import VoIP
p=argparse.ArgumentParser();p.add_argument('--config',required=True);p.add_argument('--db',required=True);p.add_argument('--confirm-call',action='store_true');a=p.parse_args()
c=load(a.config)
if not (a.confirm_call and os.getenv('EM_LIVE_NOTIFICATIONS')=='YES' and c['notifications']['voip_enabled']):
    raise SystemExit('No call made: --confirm-call, master gate YES and voip_enabled=true are all required')
s=Store(a.db)
try:
    key=hashlib.sha256(str(uuid.uuid4()).encode()).hexdigest();test=dict(c);test['notifications']=dict(c['notifications'],feishu_enabled=False)
    s.begin();s.record_event({'id':key,'symbol':'TEST','period':'manual','candle_open':int(time.time()*1000),'kind':'manual_test','direction':'TEST','text':'中文录音电话测试'},test);s.commit()
    # Claim only this test event, never another queued customer's alert.
    row=s.db.execute("SELECT d.*,e.text FROM deliveries d JOIN events e ON e.id=d.event_id WHERE d.event_id=? AND d.channel='voip'",(key,)).fetchone()
    row=dict(row);row['lease']=str(uuid.uuid4());row['attempts']=1
    s.db.execute("UPDATE deliveries SET status='inflight',lease=?,attempts=1 WHERE id=?",(row['lease'],row['id']))
    cid=VoIP(s).submit(row,c)
    print('Test submitted; awaiting actual receipt, not yet accepted.' if cid else 'Test suppressed by cooldown/quota; no call submitted.')
finally:s.close()
