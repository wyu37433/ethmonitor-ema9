"""Persistent outbox. Text and VoIP have separate claims and failure states."""
import json
import sqlite3
import time
import uuid
from datetime import datetime
from zoneinfo import ZoneInfo
from .phone_policy import phone_event_allowed

class Store:
    def __init__(self, path):
        self.db=sqlite3.connect(path,timeout=15,isolation_level=None)
        self.db.row_factory=sqlite3.Row
        self.db.execute('PRAGMA journal_mode=WAL'); self.db.execute('PRAGMA foreign_keys=ON'); self.db.execute('PRAGMA busy_timeout=15000')
        self.db.executescript('''
        CREATE TABLE IF NOT EXISTS markets(symbol TEXT,period TEXT,last_open INTEGER,direction TEXT,last_signal TEXT, PRIMARY KEY(symbol,period));
        CREATE TABLE IF NOT EXISTS events(id TEXT PRIMARY KEY,symbol TEXT,period TEXT,candle_open INTEGER,kind TEXT,direction TEXT,text TEXT,created REAL,muted INTEGER);
        CREATE TABLE IF NOT EXISTS deliveries(id TEXT PRIMARY KEY,event_id TEXT REFERENCES events(id),channel TEXT,ordinal INTEGER,status TEXT,due REAL,expires REAL,attempts INTEGER DEFAULT 0,lease TEXT,last_error TEXT, UNIQUE(event_id,channel,ordinal));
        CREATE INDEX IF NOT EXISTS delivery_due ON deliveries(channel,status,due);
        CREATE TABLE IF NOT EXISTS health(component TEXT PRIMARY KEY,ok INTEGER,stamp REAL,detail TEXT);
        CREATE TABLE IF NOT EXISTS calls(id TEXT PRIMARY KEY,delivery_id TEXT UNIQUE REFERENCES deliveries(id),status TEXT,created REAL,updated REAL,day TEXT);
        ''')
        self.db.executescript('''
        CREATE TABLE IF NOT EXISTS range_states(symbol TEXT,period TEXT,seed_count INTEGER,lower REAL,upper REAL,locked INTEGER,last_direction TEXT,revision TEXT,updated REAL,PRIMARY KEY(symbol,period));
        CREATE TABLE IF NOT EXISTS point_states(rule_id TEXT PRIMARY KEY,last_price REAL,last_fired REAL,armed INTEGER,revision TEXT);
        CREATE TABLE IF NOT EXISTS prices(symbol TEXT PRIMARY KEY,price REAL,stamp REAL);
        CREATE TABLE IF NOT EXISTS market_cache(symbol TEXT,period TEXT,candles TEXT,ema TEXT,updated REAL,PRIMARY KEY(symbol,period));
        CREATE TABLE IF NOT EXISTS feishu_presentations(delivery_id TEXT PRIMARY KEY REFERENCES deliveries(id),rendered_text TEXT NOT NULL,created REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS call_narrations(call_id TEXT PRIMARY KEY REFERENCES calls(id),voice_key TEXT,audio TEXT,narration TEXT,seconds REAL,created REAL);
        CREATE TABLE IF NOT EXISTS call_policies(call_id TEXT PRIMARY KEY REFERENCES calls(id),max_retries INTEGER NOT NULL,retry_seconds INTEGER NOT NULL,wait_seconds INTEGER NOT NULL,max_call_seconds INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS health_detections(id INTEGER PRIMARY KEY,component TEXT NOT NULL,ok INTEGER NOT NULL,stamp REAL NOT NULL,reason TEXT NOT NULL,elapsed_ms REAL);
        CREATE INDEX IF NOT EXISTS health_detection_stamp ON health_detections(stamp);
        CREATE TABLE IF NOT EXISTS fault_windows(component TEXT PRIMARY KEY,notified INTEGER NOT NULL,failure_since REAL,recovery_since REAL,last_stamp REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS health_incidents(component TEXT PRIMARY KEY,started REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS audit_log(id INTEGER PRIMARY KEY AUTOINCREMENT,stamp REAL,actor TEXT,action TEXT,summary TEXT);
        ''')
        if 'last_signal' not in {r[1] for r in self.db.execute('PRAGMA table_info(markets)')}:
            self.db.execute('ALTER TABLE markets ADD COLUMN last_signal TEXT')
    def close(self): self.db.close()
    def begin(self): self.db.execute('BEGIN IMMEDIATE')
    def commit(self): self.db.commit()
    def rollback(self): self.db.rollback()
    def record_event(self, event, config, now=None):
        """Caller holds transaction so candle, event and every outbox row commit together."""
        now=time.time() if now is None else now
        cur=self.db.execute('INSERT OR IGNORE INTO events VALUES(?,?,?,?,?,?,?,?,?)',
            (event['id'],event['symbol'],event['period'],event['candle_open'],event['kind'],event['direction'],event['text'],now,int(event.get('muted',False))))
        if not cur.rowcount: return False
        n=config['notifications']
        for channel,count in [('feishu',n['repeat']),('voip',1)]:
            period_filtered=channel=='voip' and not phone_event_allowed(event,config)
            status='pending' if n[channel+'_enabled'] and not event.get('muted') and not period_filtered else 'suppressed'
            for ordinal in range(count):
                key=str(uuid.uuid5(uuid.NAMESPACE_URL,f"ethmonitor/{event['id']}/{channel}/{ordinal}"))
                self.db.execute('INSERT INTO deliveries(id,event_id,channel,ordinal,status,due,expires,last_error) VALUES(?,?,?,?,?,?,?,?)',
                    (key,event['id'],channel,ordinal,status,now+ordinal*n['interval_seconds'],now+n['max_age_seconds'],'phone_period_filtered' if period_filtered else None))
        return True
    def claim(self,channel,now=None):
        now=time.time() if now is None else now
        self.begin()
        try:
            # Text can be retried with the same Feishu uuid. A lost VoIP claim is uncertain, never redialled automatically.
            self.db.execute("UPDATE deliveries SET status=?,last_error='lease_expired' WHERE channel=? AND status='inflight' AND due<?",
                            ('pending' if channel=='feishu' else 'unknown',channel,now-180))
            self.db.execute("UPDATE deliveries SET status='expired' WHERE status='pending' AND expires<=?",(now,))
            row=self.db.execute('''SELECT d.*,e.text FROM deliveries d JOIN events e ON e.id=d.event_id
              WHERE d.channel=? AND d.status='pending' AND d.due<=?
              AND NOT EXISTS(SELECT 1 FROM deliveries p WHERE p.event_id=d.event_id AND p.channel=d.channel AND p.ordinal<d.ordinal AND p.status NOT IN ('sent','suppressed','expired','failed','unknown'))
              ORDER BY d.due,d.ordinal,d.id LIMIT 1''',(channel,now)).fetchone()
            if row:
                lease=str(uuid.uuid4())
                self.db.execute("UPDATE deliveries SET status='inflight',lease=?,due=?,attempts=attempts+1 WHERE id=?",(lease,now,row['id']))
                row=dict(row);row['lease']=lease;row['attempts']+=1
            self.commit();return row
        except BaseException: self.rollback();raise
    def finish(self,row,status,error=None,now=None,interval=2):
        now=time.time() if now is None else now
        self.begin()
        try:
            changed=self.db.execute('UPDATE deliveries SET status=?,last_error=?,due=? WHERE id=? AND lease=? AND status=\'inflight\'',
                (status,error,now+min(300,2**min(row['attempts'],8)),row['id'],row['lease'])).rowcount
            if changed and status=='sent' and row['channel']=='feishu':
                self.db.execute("UPDATE deliveries SET due=MAX(due,?) WHERE event_id=? AND channel='feishu' AND ordinal>? AND status='pending'",(now+interval,row['event_id'],row['ordinal']))
            self.commit();return bool(changed)
        except BaseException: self.rollback();raise
    def suppress_pending(self, channel):
        self.db.execute("UPDATE deliveries SET status='suppressed' WHERE channel=? AND status='pending'",(channel,))
    def heartbeat(self,component,ok,detail='',now=None):
        self.db.execute('INSERT OR REPLACE INTO health VALUES(?,?,?,?)',(component,int(ok),time.time() if now is None else now,detail))
    def reserve_call(self,row,config,now=None):
        now=time.time() if now is None else now
        day=datetime.fromtimestamp(now,ZoneInfo('Asia/Shanghai')).date().isoformat();v=config['voip']
        self.begin()
        try:
            # Single reservation is durable before touching Asterisk. Ambiguous submission is not retried.
            old=self.db.execute('SELECT id FROM calls WHERE delivery_id=?',(row['id'],)).fetchone()
            last=self.db.execute('SELECT MAX(created) FROM calls').fetchone()[0]
            count=self.db.execute('SELECT COUNT(*) FROM calls WHERE day=?',(day,)).fetchone()[0]
            if old: self.commit();return None
            active=self.db.execute("SELECT COUNT(*) FROM calls WHERE status IN ('reserved','submitted','answered')").fetchone()[0]
            if active and v.get('queue_on_limit',False):
                self.db.execute("UPDATE deliveries SET status='pending',due=?,lease=NULL,last_error='call_queued' WHERE id=? AND lease=?",(now+2,row['id'],row['lease']))
                self.commit();return None
            if v.get('enforce_limits',True) and (count>=v['daily_limit'] or (last is not None and now-last<v['cooldown_seconds'])):
                if v.get('queue_on_limit',False):
                    due=max(now+2,(last or now)+v['cooldown_seconds'])
                    if count>=v['daily_limit']:
                        from datetime import timedelta
                        due=(datetime.fromtimestamp(now,ZoneInfo('Asia/Shanghai')).replace(hour=0,minute=0,second=0,microsecond=0)+timedelta(days=1)).timestamp()
                    self.db.execute("UPDATE deliveries SET status='pending',due=?,lease=NULL,last_error='call_queued_by_limit' WHERE id=? AND lease=?",(due,row['id'],row['lease']))
                    self.commit();return None
                self.db.execute("UPDATE deliveries SET status='suppressed',last_error='call_quota_or_cooldown' WHERE id=? AND lease=?",(row['id'],row['lease']))
                self.commit();return None
            cid=uuid.UUID(row['id']).hex
            self.db.execute('INSERT INTO calls VALUES(?,?,?,?,?,?)',(cid,row['id'],'reserved',now,now,day))
            self.commit();return cid
        except BaseException: self.rollback();raise
    def snapshot(self):
        return {'health':[dict(r) for r in self.db.execute('SELECT * FROM health ORDER BY component')],
                'markets':[dict(r) for r in self.db.execute('SELECT * FROM markets ORDER BY symbol,period')],
                'deliveries':[dict(r) for r in self.db.execute('SELECT channel,status,COUNT(*) AS count FROM deliveries GROUP BY channel,status')],
                'calls':[dict(r) for r in self.db.execute('SELECT c.id,c.status,c.created,c.updated,n.voice_key,n.narration,n.seconds AS narration_seconds FROM calls c LEFT JOIN call_narrations n ON n.call_id=c.id ORDER BY c.created DESC LIMIT 30')],
                'events':[dict(r) for r in self.db.execute('SELECT symbol,period,kind,direction,candle_open,muted FROM events ORDER BY created DESC LIMIT 30')]}
