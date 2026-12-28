"""Four customer-facing metrics; raw component diagnostics remain separate."""
LABELS={'key:market':'行情数据新鲜度','key:processing':'收盘K线处理进度','key:feishu':'飞书投递状态','key:phone':'电话就绪及投递状态'}
def evaluate(db,c,now,master_enabled=False,grace=False):
 out=[]
 def add(key,errors,standby=False):out.append({'component':key,'state':'standby' if standby else 'unknown' if errors and grace else 'failed' if errors else 'ok','reason':'standby' if standby else errors[0] if errors else 'ok'})
 def fresh(component,limit):
  r=db.execute('SELECT stamp,ok FROM health WHERE component=?',(component,)).fetchone()
  return bool(r and r['ok'] and 0<=now-r['stamp']<limit)
 data=[];processing=[]
 for sym in c['symbols']:
  for period in c['periods']:
   r=db.execute('SELECT updated FROM market_cache WHERE symbol=? AND period=?',(sym,period)).fetchone()
   if not r or not 0<=now-r['updated']<max(180,c['poll_seconds']*6):data.append('kline_stale')
   r=db.execute('SELECT last_open FROM markets WHERE symbol=? AND period=?',(sym,period)).fetchone();step=300 if period=='5m' else 1800
   # Grace after a candle closes; no signal is required, only processing progress.
   expected=(int((now-max(60,c['poll_seconds']*3))//step)-1)*step*1000
   if not r or r['last_open']<expected or r['last_open']>=int(now//step)*step*1000:processing.append('processing_lag')
  if c['point_policy']['mode']=='realtime':
   r=db.execute('SELECT stamp FROM prices WHERE symbol=?',(sym,)).fetchone()
   if not r or not 0<=now-r['stamp']<max(30,c['point_policy']['tick_seconds']*6):data.append('price_stale')
 add('key:market',data);add('key:processing',processing)
 for channel,key in [('feishu','key:feishu'),('voip','key:phone')]:
  if not master_enabled or not c['notifications'][channel+'_enabled']:add(key,[],True);continue
  errors=[]
  if not fresh('worker:'+channel,180):errors.append('delivery_worker_unavailable')
  if channel=='voip' and not fresh('sip:1001',60):errors.append('receiver_unavailable')
  # A failed/uncertain delivery must not become healthy solely by aging out.
  # A later successful event demonstrates channel recovery; raw failures remain stored.
  last_success=db.execute("SELECT max(e.created) FROM deliveries d JOIN events e ON e.id=d.event_id WHERE d.channel=? AND d.status='sent'",(channel,)).fetchone()[0]
  rows=db.execute("SELECT d.status,d.due,d.expires,e.created FROM deliveries d JOIN events e ON e.id=d.event_id WHERE d.channel=? AND e.created>=? AND d.status NOT IN ('sent','suppressed')",(channel,last_success if last_success is not None else 0)).fetchall()
  for r in rows:
   if r['status'] in ('failed','unknown','expired') or r['expires']<=now:errors.append('delivery_failed_or_uncertain')
   elif r['status'] in ('pending','inflight') and now-r['due']>60:errors.append('delivery_overdue')
  if channel=='voip':
   last_call=db.execute('SELECT status FROM calls ORDER BY created DESC LIMIT 1').fetchone()
   if last_call and last_call['status'] in ('unknown','failed_playback','failed_no_answer_or_error'):errors.append('call_failed_or_uncertain')
  add(key,errors)
 return out
