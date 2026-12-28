#!/usr/bin/env python3
"""Deterministic software acceptance. NO network, NO message provider, NO real calls."""
import json
from pathlib import Path
import sys
import tempfile
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from ethmonitor.config import load
from ethmonitor.engine import Engine
from ethmonitor.store import Store
from ethmonitor.voip import VoIP

def fixture(period):
    step=300000 if period=='5m' else 1800000
    return [[i*step,100,100,100,100,0,(i+1)*step-1] for i in range(499)]+[[499*step,90,90,90,90,0,500*step-1]]

def main():
    c=load(Path(__file__).resolve().parents[1]/'config.example.json')
    c['notifications'].update(feishu_enabled=True,voip_enabled=True)
    with tempfile.TemporaryDirectory() as d:
        root=Path(d);s=Store(root/'state.sqlite3');e=Engine(s)
        for symbol in c['symbols']:
            for period in c['periods']:e.process(symbol,period,fixture(period),c,now=1000)
        text=[]
        for t in range(1000,1020):
            while True:
                row=s.claim('feishu',t)
                if row is None:break
                text.append((row['id'],t));s.finish(row,'sent',now=t,interval=2)
        assert len(text)==20
        for name in ('out','tmp','done','results'):(root/name).mkdir()
        v=VoIP(s,root/'out',root/'tmp',root/'done',root/'results')
        first=s.claim('voip',1000);v.submit(first,c,now=1000)
        cid=s.db.execute('SELECT id FROM calls').fetchone()[0]
        # This receipt is SYNTHETIC, explicitly not Asterisk or handset evidence.
        (root/'results'/f'{cid}.json').write_text(json.dumps({'call_id':cid,'answered':True,'playback_complete':True,'ended':True}))
        v.reconcile(c,now=1012)
        assert s.db.execute('SELECT status FROM calls').fetchone()[0]=='completed'
        before=s.db.execute('SELECT COUNT(*) FROM events').fetchone()[0];s.close()
        s=Store(root/'state.sqlite3');e=Engine(s)
        replay=sum(len(e.process(sym,p,fixture(p),c,now=1020)) for sym in c['symbols'] for p in c['periods'])
        assert replay==0 and before==4
        s.close()
        print('OFFLINE_ACCEPTANCE_OK markets=4 persisted_events=4 text_fixture_deliveries=20 synthetic_call_receipts=1 restart_duplicates=0 real_notifications=0 real_calls=0')
if __name__=='__main__':main()
