"""V1 EMA9 whole-closed-candle semantics, namespaced by symbol and timeframe."""
import hashlib
import math
from .legacy_v1 import signal, verified_closed_rows
from .rules import range_event, route_config

PERIOD_MS={'5m':300000,'30m':1800000}

def checked_rows(rows, server_ms, period):
    closed=verified_closed_rows(rows,server_ms)
    step=PERIOD_MS[period]
    if len(rows)>500: raise ValueError('Too many candles')
    previous=None
    for r in rows:
        if not isinstance(r,list) or len(r)<7: raise ValueError('Malformed candle')
        stamp=int(r[0]);end=int(r[6]);o,h,l,c=map(float,r[1:5])
        if not all(math.isfinite(x) and x>0 for x in (o,h,l,c)) or l>min(o,c) or h<max(o,c) or l>h:
            raise ValueError('Invalid OHLC')
        if stamp%step or end!=stamp+step-1 or (previous is not None and stamp-previous!=step):
            raise ValueError('Candle gap or interval mismatch')
        previous=stamp
    if server_ms-int(closed[-1][6])>step: raise ValueError('Stale market')
    return closed

def matches(rule,symbol,period):
    return rule['enabled'] and rule['symbol']==symbol and rule['period']==period

def is_muted(config,symbol,period,row):
    # Any candle overlap with a mute interval suppresses alerts; inclusive boundaries.
    return any(matches(r,symbol,period) and ((r['lower']<=float(row[4])<=r['upper']) if config.get('mute_policy',{}).get('basis')=='last_price' else (float(row[3])<=r['upper'] and float(row[2])>=r['lower'])) for r in config['mute_ranges'])

def pattern(kind,prev,row):
    po,pc=float(prev[1]),float(prev[4]);o,c=float(row[1]),float(row[4])
    if kind=='bullish_engulfing': return pc<po and c>o and o<=pc and c>=po
    if kind=='bearish_engulfing': return pc>po and c<o and o>=pc and c<=po
    raise ValueError('Undefined pattern')

class Engine:
    def __init__(self, store): self.store=store
    def process(self,symbol,period,rows,config,now=None):
        if symbol not in config['symbols'] or period not in config['periods']: raise ValueError('Unexpected market')
        direction,ema=signal(rows);candle=int(rows[-1][0]);s=self.store
        s.begin()
        try:
            old=s.db.execute('SELECT * FROM markets WHERE symbol=? AND period=?',(symbol,period)).fetchone()
            if old and candle<=old['last_open']: s.commit();return []
            events=[]
            if config.get('strategy',{}).get('mode')=='range':
                found=range_event(s,symbol,period,rows,direction,config,now)
                if found:events.append(found)
            elif direction and (not old or direction!=old['direction']): events.append(('ema9',direction))
            for r in config['points']:
                if config.get('point_policy',{}).get('mode','closed')=='closed' and matches(r,symbol,period):
                    prev=float(rows[-2][4]);last=float(rows[-1][4]);p=r['price']
                    cross='up' if prev<=p<last else 'down' if prev>=p>last else None
                    if cross and r['direction'] in (cross,'both'): events.append(('point:'+r['id'],cross))
            for r in config['patterns']:
                if matches(r,symbol,period) and pattern(r['type'],rows[-2],rows[-1]): events.append(('pattern:'+r['id'],r['type']))
            ids=[];muted=is_muted(config,symbol,period,rows[-1])
            for kind,side in events:
                key=hashlib.sha256(f'{symbol}|{period}|{candle}|{kind}|{side}'.encode()).hexdigest()
                e={'id':key,'symbol':symbol,'period':period,'candle_open':candle,'kind':kind,'direction':side,'muted':muted,
                   'text':f'{symbol} U本位永续 {period}\n{kind} {side} | 已收盘K线\nHigh={rows[-1][2]} Low={rows[-1][3]} EMA9={ema:.6f}\nK线开盘毫秒={candle}\n事件={key[:16]}'}
                if s.record_event(e,route_config(config,'point' if kind.startswith('point:') else 'signal'),now):ids.append(key)
            s.db.execute('INSERT OR REPLACE INTO markets(symbol,period,last_open,direction,last_signal) VALUES(?,?,?,?,?)',(symbol,period,candle,direction or (old['direction'] if old else None),direction))
            s.commit();return ids
        except BaseException:s.rollback();raise
