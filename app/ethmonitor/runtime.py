import copy
import hashlib
import json
import logging
import os
import re
import signal as signals
import threading
import time
from pathlib import Path
from . import market, close_schedule, close_telemetry
from .config import load
from .engine import Engine
from .feishu import Feishu
from .store import Store
from .voip import VoIP
from .rules import route_config, process_price, cache_market
from .health_report import format_fault

STOP=threading.Event()

def channel_live(config,channel):
    return os.getenv('EM_LIVE_NOTIFICATIONS')=='YES' and config['notifications'][channel+'_enabled']

def fault(store,component,ok,config,now=None,detail='',elapsed_ms=None,notify=True):
    now=time.time() if now is None else now
    reason=detail if isinstance(detail,str) and re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,47}',detail) else ('ok' if ok else 'stale_heartbeat' if component.startswith('freshness:worker:') else 'stale_data' if component.startswith('freshness:') else 'receiver_unavailable' if component.startswith('sip:') else 'check_failed')
    policy=config.get('fault_policy',{'failure_seconds':30,'recovery_seconds':30})
    store.begin()
    try:
        store.db.execute('INSERT INTO health_detections(component,ok,stamp,reason,elapsed_ms) VALUES(?,?,?,?,?)',(component,int(ok),now,reason,elapsed_ms))
        # Bounded raw history: keep every observation for at least 24 hours.
        if store.db.execute('SELECT last_insert_rowid()').fetchone()[0]%1000==0:
            store.db.execute('DELETE FROM health_detections WHERE stamp<?',(now-86400,))
        if not notify:
            store.heartbeat(component,ok,detail=reason,now=now);store.commit();return
        old=store.db.execute('SELECT * FROM fault_windows WHERE component=?',(component,)).fetchone()
        notified=bool(old['notified']) if old else False
        started=old['failure_since'] if old else None;recovery=old['recovery_since'] if old else None
        if old and now<old['last_stamp']:
            started=None;recovery=None  # restart elapsed windows after a backward clock jump
        if old and now-old['last_stamp']>max(60,config['poll_seconds']*3):recovery=None
        direction=None
        if not ok:
            recovery=None
            if started is None:started=now
            if not notified and now-started>=policy['failure_seconds']:direction='FAILED';notified=True
            store.db.execute('INSERT OR REPLACE INTO health_incidents VALUES(?,?)',(component,started))
        elif notified:
            if recovery is None:recovery=now
            if now-recovery>=policy['recovery_seconds']:direction='RECOVERED';notified=False
        else:started=None;recovery=None
        if direction:
            key=hashlib.sha256(f'fault|{component}|{direction}|{now}'.encode()).hexdigest()
            routed=route_config(config,'fault')
            store.record_event({'id':key,'symbol':'SYSTEM','period':'health','candle_open':int(now*1000),'kind':'fault','direction':direction,'text':format_fault(component,ok,config,now,started,reason)},routed,now)
            if direction=='RECOVERED':started=None;recovery=None
        if ok and not notified:store.db.execute('DELETE FROM health_incidents WHERE component=?',(component,))
        store.db.execute('INSERT OR REPLACE INTO fault_windows VALUES(?,?,?,?,?)',(component,int(notified),started,recovery,now))
        store.heartbeat(component,ok,detail=reason,now=now);store.commit()
    except BaseException:store.rollback();raise

def run(role,config_path,db_path,once=False):
    store=Store(db_path);engine=Engine(store);bot=Feishu(config_path,store);voip=VoIP(store)
    close_telemetry.initialize(store.db)
    if role in ('sample','price'):market.configure_cooldown(db_path)
    for sig in (signals.SIGTERM,signals.SIGINT):signals.signal(sig,lambda *_:STOP.set())
    failed=False; started_at=time.time()
    try:
        while not STOP.is_set():
            start=time.monotonic();failed=False
            config=load(config_path)
            # Events observed while the master gate is OFF are never replayed later.
            if os.getenv('EM_LIVE_NOTIFICATIONS')!='YES':
                config=copy.deepcopy(config)
                config['notifications']['feishu_enabled']=False
                config['notifications']['voip_enabled']=False
            if role=='sample':
                for symbol in config['symbols']:
                    for period in config['periods']:
                        component=symbol+':'+period
                        check_started=time.monotonic()
                        try:
                            rows=market.fetch(symbol,period,config.get('market_retry'))
                            fetched_at=time.time();fetched_mono=time.monotonic()
                            cache_market(store,symbol,period,rows);engine.process(symbol,period,rows,config)
                            close_telemetry.observed(store.db,symbol,period,rows[-1],fetched_at,time.time(),(fetched_mono-check_started)*1000,(time.monotonic()-fetched_mono)*1000)
                            fault(store,component,True,config,elapsed_ms=(time.monotonic()-check_started)*1000,notify=False)
                        except Exception as exc:
                            failed=True;fault(store,component,False,config,detail=getattr(exc,'code',type(exc).__name__),elapsed_ms=(time.monotonic()-check_started)*1000,notify=False)
                            logging.error('%s check failed: %s',component,type(exc).__name__)
            elif role=='price':
                for symbol in config['symbols']:
                    check_started=time.monotonic()
                    try:
                        price=market.price(symbol);process_price(store,symbol,price,config);fault(store,'price:'+symbol,True,config,elapsed_ms=(time.monotonic()-check_started)*1000,notify=False)
                    except Exception as exc:
                        failed=True;fault(store,'price:'+symbol,False,config,detail=type(exc).__name__,elapsed_ms=(time.monotonic()-check_started)*1000,notify=False)
                        logging.error('price check failed: %s',type(exc).__name__)
            elif role in ('feishu','voip'):
                if role=='voip':voip.reconcile(config)
                if channel_live(config,role):
                    row=store.claim(role)
                    if row:
                        try:
                            if role=='feishu':
                                bot.send(row['text'],row['id']);store.finish(row,'sent',interval=config['notifications']['interval_seconds'])
                                store.db.execute('INSERT OR IGNORE INTO delivery_receipts VALUES(?,?)',(row['id'],time.time()))
                            else:voip.submit(row,config)
                        except Exception as exc:
                            failed=True
                            if role=='feishu':store.finish(row,'pending',error=type(exc).__name__)
                            logging.error('%s delivery failed: %s',role,type(exc).__name__)
                else:store.suppress_pending(role)
            elif role=='watchdog':
                stamp=time.time()
                for sym in config['symbols']:
                    for period in config['periods']:
                        component=sym+':'+period
                        r=store.db.execute('SELECT updated AS stamp FROM market_cache WHERE symbol=? AND period=?',(sym,period)).fetchone()
                        if not r and stamp-started_at<180:continue
                        ok=bool(r and stamp-r['stamp']<max(180,config['poll_seconds']*6))
                        fault(store,'freshness:'+component,ok,config,notify=False)
                if config.get('point_policy',{}).get('mode')=='realtime':
                    for sym in config['symbols']:
                        r=store.db.execute('SELECT stamp FROM prices WHERE symbol=?',(sym,)).fetchone()
                        if r or stamp-started_at>=180:fault(store,'freshness:price:'+sym,bool(r and stamp-r['stamp']<max(30,config['point_policy']['tick_seconds']*6)),config,notify=False)
                for name in ('sample','price','feishu','voip'):
                    component='worker:'+name;r=store.db.execute('SELECT stamp,ok FROM health WHERE component=?',(component,)).fetchone()
                    if r or stamp-started_at>=180:fault(store,'freshness:'+component,bool(r and stamp-r['stamp']<180),config,notify=False)
                pbx=Path('/var/lib/ethmonitor-v3/pbx-status.json')
                if pbx.exists():
                    try:
                        info=json.loads(pbx.read_text());ok=bool(info.get('probe_ok') and info.get('online') and stamp-info['updated']<60)
                        fault(store,'sip:1001',ok,config,notify=False)
                    except (ValueError,KeyError,OSError):fault(store,'sip:1001',False,config,notify=False)
                elif stamp-started_at>=60:fault(store,'sip:1001',False,config,notify=False)
                from .key_health import evaluate
                for metric in evaluate(store.db,config,stamp,os.getenv('EM_LIVE_NOTIFICATIONS')=='YES',stamp-started_at<180):
                    passive=metric['state'] in ('standby','unknown')
                    fault(store,metric['component'],metric['state'] in ('ok','standby'),config,now=stamp,detail='awaiting_initial_checks' if metric['state']=='unknown' else metric['reason'],notify=not passive)
                    if metric['state']=='standby':
                        store.db.execute('DELETE FROM fault_windows WHERE component=?',(metric['component'],))
                        store.db.execute('DELETE FROM health_incidents WHERE component=?',(metric['component'],))
            else:raise ValueError('Unknown worker')
            store.heartbeat('worker:'+role,not failed)
            if once:return 1 if failed else 0
            if role=='sample':
                STOP.wait(close_schedule.wait_seconds(time.time(),time.monotonic()-start,config['poll_seconds'],config['periods'],boundary_retry=failed))
                continue
            STOP.wait(max(.1,(config['poll_seconds'] if role=='sample' else config.get('point_policy',{}).get('tick_seconds',2) if role=='price' else 15 if role=='watchdog' else 1)-(time.monotonic()-start)))
    finally:
        if role in ('sample','price'):market.configure_cooldown(None)
        store.close()
