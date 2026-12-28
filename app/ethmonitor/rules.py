"""Explicit, persistent alert semantics. Does not perform network delivery."""
import copy,hashlib,json,time,math

def fingerprint(value):return hashlib.sha256(json.dumps(value,sort_keys=True).encode()).hexdigest()

def route_config(config,kind,override='inherit'):
    c=copy.deepcopy(config);route=override if override!='inherit' else c.get('alert_routes',{}).get(kind,'inherit')
    if route!='inherit':
        for name in ('feishu','voip'):
            c['notifications'][name+'_enabled']=bool(c['notifications'][name+'_enabled'] and route in (name,'both'))
    return c

def range_event(store,symbol,period,rows,direction,config,now=None):
    now=time.time() if now is None else now;settings=config['strategy'];rev=fingerprint(settings)
    old=store.db.execute('SELECT * FROM range_states WHERE symbol=? AND period=?',(symbol,period)).fetchone()
    state=dict(old) if old and old['revision']==rev else dict(seed_count=0,lower=None,upper=None,locked=0,last_direction=None)
    row=rows[-1];low,high,close=map(float,(row[3],row[2],row[4]));event=None
    if not state['locked']:
        if direction and direction!=state['last_direction']:
            state['seed_count']+=1;state['lower']=low if state['lower'] is None else min(low,state['lower']);state['upper']=high if state['upper'] is None else max(high,state['upper']);state['last_direction']=direction
            event=('range_seed',direction)
            if state['seed_count']>=settings['seed_signals']:state['locked']=1
    else:
        above=(high if settings['breakout_basis']=='wick' else close)>state['upper'];below=(low if settings['breakout_basis']=='wick' else close)<state['lower']
        if above or below:
            # A candle spanning both boundaries emits one unambiguous side by its close.
            side=('ABOVE' if close>=(state['lower']+state['upper'])/2 else 'BELOW') if above and below else 'ABOVE' if above else 'BELOW'
            event=('range_breakout',side)
            if settings['reset_policy']=='restart':state.update(seed_count=1,lower=low,upper=high,locked=int(settings['seed_signals']==1),last_direction=direction or side)
            else:state['lower']=min(low,state['lower']);state['upper']=max(high,state['upper'])
    store.db.execute('INSERT OR REPLACE INTO range_states VALUES(?,?,?,?,?,?,?,?,?)',(symbol,period,state['seed_count'],state['lower'],state['upper'],state['locked'],state['last_direction'],rev,now))
    return event

def cache_market(store,symbol,period,rows):
    ema=float(rows[0][4]);values=[]
    for row in rows:
        ema=.2*float(row[4])+.8*ema;values.append(ema)
    store.db.execute('INSERT OR REPLACE INTO market_cache VALUES(?,?,?,?,?)',(symbol,period,json.dumps([[int(r[0]),*map(float,r[1:5])] for r in rows[-96:]]),json.dumps(values[-96:]),time.time()))

def process_price(store,symbol,price,config,now=None):
    if isinstance(price,bool) or not isinstance(price,(float,int)) or not math.isfinite(price) or price<=0:raise ValueError('Invalid price')
    now=time.time() if now is None else now;ids=[];store.begin()
    try:
        store.db.execute('INSERT OR REPLACE INTO prices VALUES(?,?,?)',(symbol,price,now))
        if config.get('point_policy',{}).get('mode')!='realtime':store.commit();return []
        for rule in config['points']:
            if not rule['enabled'] or rule['symbol']!=symbol:continue
            rev=fingerprint(rule);old=store.db.execute('SELECT * FROM point_states WHERE rule_id=?',(rule['id'],)).fetchone()
            same=old and old['revision']==rev;prev=old['last_price'] if same else None;last=old['last_fired'] if same else None;armed=bool(old['armed']) if same else True
            target=rule['price'];side='up' if prev is None or price>=prev else 'down'
            hit=(price==target or (prev is not None and ((prev<target<=price) or (prev>target>=price))))
            if prev is None and price==target and rule['direction']=='down':side='down'
            hit=hit and rule['direction'] in ('both',side) and armed and (last is None or now-last>=rule.get('cooldown_seconds',2))
            if hit:
                muted=any(m['enabled'] and m['symbol']==symbol and m['period']==rule['period'] and m['lower']<=price<=m['upper'] for m in config['mute_ranges'])
                key=fingerprint([symbol,rule['id'],rev,now,side]);event={'id':key,'symbol':symbol,'period':rule['period'],'candle_open':int(now*1000),'kind':'point:'+rule['id'],'direction':side,'muted':muted,'text':f"{symbol} 实时点位提醒\n目标 {target:g} · 当前 {price:g} · {'向上' if side=='up' else '向下'}触达\n事件 {key[:16]}"}
                if store.record_event(event,route_config(config,'point',rule.get('notify','inherit')),now):ids.append(key)
                last=now;armed=not rule.get('once',True)
            store.db.execute('INSERT OR REPLACE INTO point_states VALUES(?,?,?,?,?)',(rule['id'],price,last,int(armed),rev))
        store.commit();return ids
    except BaseException:store.rollback();raise
