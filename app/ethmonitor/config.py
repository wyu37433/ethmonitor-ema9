"""Strict configuration. No trade execution exists in this application."""
import copy
import ipaddress
import json
import math
import os
import tempfile
from pathlib import Path


def number(value, low, high):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not low <= value <= high:
        raise ValueError('Invalid numeric setting')
    return value


def validate(raw):
    c = copy.deepcopy(raw)
    optional={'strategy','point_policy','mute_policy','alert_routes','integrations','fault_policy','market_retry'}
    base = {'schema_version','trading_enabled','symbols','periods','poll_seconds','notifications','mute_ranges','points','patterns','voip'}
    if not base <= set(c) or not set(c) <= base|optional or c['schema_version'] != 3 or c['trading_enabled'] is not False:
        raise ValueError('Schema mismatch or trading requested')
    for key, choices in [('symbols', {'BTCUSDT','ETHUSDT'}), ('periods', {'5m','30m'})]:
        values = c[key]
        if not isinstance(values, list) or not values or any(not isinstance(x,str) or x not in choices for x in values) or len(set(values)) != len(values):
            raise ValueError('Invalid market selection')
    number(c['poll_seconds'], 5, 300)
    n = c['notifications']
    if set(n) != {'feishu_enabled','voip_enabled','repeat','interval_seconds','max_age_seconds'}:
        raise ValueError('Invalid notification keys')
    if type(n['feishu_enabled']) is not bool or type(n['voip_enabled']) is not bool:
        raise ValueError('Invalid channel switches')
    if type(n['repeat']) is not int: raise ValueError('Repeat must be integer')
    number(n['repeat'], 1, 20); number(n['interval_seconds'], 2, 120); number(n['max_age_seconds'], 30, 3600)
    defaults={
        'strategy':{'mode':'legacy','seed_signals':3,'breakout_basis':'close','reset_policy':'expand'},
        'point_policy':{'mode':'closed','tick_seconds':2},
        'mute_policy':{'basis':'candle_overlap'},
        'alert_routes':{'signal':'inherit','point':'inherit','fault':'inherit'},
        'integrations':{'feishu_listener_port':None}}
    for k,v in defaults.items():c.setdefault(k,copy.deepcopy(v))
    st=c['strategy']
    if not isinstance(st,dict) or set(st)!=set(defaults['strategy']) or st['mode'] not in ('legacy','range') or type(st['seed_signals']) is not int or not 1<=st['seed_signals']<=10 or st['breakout_basis'] not in ('close','wick') or st['reset_policy'] not in ('expand','restart'):raise ValueError('Invalid range strategy')
    pp=c['point_policy']
    if not isinstance(pp,dict) or set(pp)!=set(defaults['point_policy']) or pp['mode'] not in ('closed','realtime'):raise ValueError('Invalid point policy')
    number(pp['tick_seconds'],2,60)
    if c['mute_policy'] not in ({'basis':'candle_overlap'},{'basis':'last_price'}):raise ValueError('Invalid mute policy')
    if not isinstance(c['alert_routes'],dict) or set(c['alert_routes'])!=set(defaults['alert_routes']) or any(v not in ('inherit','feishu','voip','both','none') for v in c['alert_routes'].values()):raise ValueError('Invalid routes')
    if c['integrations']!={'feishu_listener_port':None}:raise ValueError('Feishu listener must remain unconfigured')
    fp=c.get('fault_policy',{'failure_seconds':30,'recovery_seconds':30})
    if not isinstance(fp,dict) or set(fp)!={'failure_seconds','recovery_seconds'}:raise ValueError('Invalid fault policy')
    for value in fp.values():number(value,0,600)
    retry=c.get('market_retry',{'attempts':2,'delay_seconds':0.25})
    if not isinstance(retry,dict) or set(retry)!={'attempts','delay_seconds'} or type(retry['attempts']) is not int:raise ValueError('Invalid market retry')
    number(retry['attempts'],1,3);number(retry['delay_seconds'],0,2)
    seen = set()
    for kind in ('mute_ranges','points','patterns'):
        if not isinstance(c[kind], list) or len(c[kind]) > 100: raise ValueError('Too many rules')
        for rule in c[kind]:
            keys = {'id','symbol','period','enabled'} | ({'lower','upper'} if kind=='mute_ranges' else {'price','direction'} if kind=='points' else {'type'})
            extra={'once','cooldown_seconds','notify'} if kind=='points' else set()
            if not keys <= set(rule) or not set(rule)<=keys|extra: raise ValueError('Invalid rule keys')
            if kind=='points':
                if 'once' in rule and type(rule['once']) is not bool:raise ValueError('Invalid one-shot')
                if 'cooldown_seconds' in rule:number(rule['cooldown_seconds'],2,86400)
                if 'notify' in rule and rule['notify'] not in ('inherit','feishu','voip','both','none'):raise ValueError('Invalid point route')
            rid=rule['id']
            if not isinstance(rid,str) or not rid.isascii() or not rid.replace('-','').replace('_','').isalnum() or len(rid)>48 or rid in seen:
                raise ValueError('Invalid or duplicate rule id')
            seen.add(rid)
            if rule['symbol'] not in c['symbols'] or rule['period'] not in c['periods'] or type(rule['enabled']) is not bool:
                raise ValueError('Invalid rule market')
            if kind=='mute_ranges':
                number(rule['lower'], 0.000001, 1e9); number(rule['upper'], rule['lower'], 1e9)
            elif kind=='points':
                number(rule['price'], .000001, 1e9)
                if rule['direction'] not in ('up','down','both'): raise ValueError('Invalid crossing direction')
            elif rule['type'] not in ('bullish_engulfing','bearish_engulfing'):
                raise ValueError('Unknown pattern; customer definition required')
    v=c['voip']
    vextra={'enforce_limits','queue_on_limit'}
    vpolicy={'signal_periods','max_retries','retry_seconds'}
    vbase={'endpoint','sound','wait_seconds','max_call_seconds','cooldown_seconds','daily_limit'}
    if not vbase<=set(v) or not set(v)<=vbase|vextra|vpolicy or v['endpoint'] not in ('9001','1001') or v['sound']!='custom/ethmonitor':
        raise ValueError('VoIP endpoint and recording are fixed allowlisted values')
    for key,lo,hi in [('wait_seconds',5,60),('max_call_seconds',5,120),('cooldown_seconds',60,86400),('daily_limit',0,50)]:
        if type(v[key]) is not int: raise ValueError('VoIP setting must be integer')
        number(v[key],lo,hi)
    for k in vextra:
        if k in v and type(v[k]) is not bool:raise ValueError('Invalid phone limits')
    if 'signal_periods' in v:
        periods=v['signal_periods']
        if not isinstance(periods,list) or not periods or any(not isinstance(x,str) or x not in ('5m','30m') for x in periods) or len(set(periods))!=len(periods):
            raise ValueError('Invalid phone signal periods')
    from .phone_policy import retry_policy
    retry_policy(v)
    return c


def load(path):
    return validate(json.loads(Path(path).read_text(encoding='utf-8')))


def save(path, config):
    c=validate(config); path=Path(path)
    fd,name=tempfile.mkstemp(dir=path.parent, prefix='.config-')
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as f:
            os.fchmod(f.fileno(),0o640)
            json.dump(c,f,ensure_ascii=False,indent=2); f.write('\n'); f.flush(); os.fsync(f.fileno())
        os.replace(name,path)
    finally:
        if os.path.exists(name): os.unlink(name)


def private_address(value):
    ip=ipaddress.ip_address(value)
    if not (ip.is_private and not ip.is_unspecified and not ip.is_multicast):
        raise ValueError('Use a private VPN/LAN address for SIP binding')
    return str(ip)
