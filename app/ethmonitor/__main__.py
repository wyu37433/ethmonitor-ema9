import argparse
import json
import logging
import os
from pathlib import Path
from .config import load
from .store import Store

def main():
    p=argparse.ArgumentParser(description='ETHMonitor V3 staging: market reads only; notifications gated')
    p.add_argument('command',choices=['check-config','status','feishu-control','sample','price','feishu','voip','watchdog','console','probe-market'])
    p.add_argument('--config',default=os.getenv('EM_CONFIG','config.example.json'))
    p.add_argument('--db',default=os.getenv('EM_DB','state.sqlite3'))
    p.add_argument('--once',action='store_true');p.add_argument('--port',type=int,default=8088)
    a=p.parse_args();c=load(a.config)
    if a.command=='check-config':print('CONFIG_OK trading=false feishu='+str(c['notifications']['feishu_enabled']).lower()+' voip='+str(c['notifications']['voip_enabled']).lower());return 0
    if a.command=='probe-market':
        from .market import fetch
        from .legacy_v1 import signal
        for sym in c['symbols']:
            for period in c['periods']:
                rows=fetch(sym,period);side,ema=signal(rows)
                print(json.dumps({'symbol':sym,'period':period,'closed_rows':len(rows),'last_open':rows[-1][0],'direction':side,'ema9':ema}))
        return 0
    if a.command=='status':
        s=Store(a.db)
        try:print(json.dumps(s.snapshot(),ensure_ascii=False,indent=2))
        finally:s.close()
        return 0
    if a.command=='feishu-control':
        from .bot_worker import run
        import fcntl
        from .bot_control import control_root_name
        suffix=control_root_name()[len('feishu-onboarding'):]
        with open(str(Path(a.db).resolve())+'.feishu-control'+suffix+'.lock','a') as lock:
            fcntl.flock(lock.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
            return run(a.config)
    if a.command=='console':
        from .console import serve
        return serve(a.config,a.db,a.port)
    logging.basicConfig(level=logging.INFO,format='%(asctime)s %(levelname)s %(message)s')
    # OS-held lock per role and database; startup never creates an accidental duplicate dialler.
    import fcntl
    with open(str(Path(a.db).resolve())+'.'+a.command+'.lock','a') as lock:
        fcntl.flock(lock.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        from .runtime import run
        return run(a.command,a.config,a.db,a.once)

if __name__=='__main__':
    try:raise SystemExit(main())
    except Exception as exc:
        # Avoid leaking exception strings with credential-bearing URLs or remote bodies.
        print('ETHMonitor error: '+type(exc).__name__)
        raise SystemExit(2)
