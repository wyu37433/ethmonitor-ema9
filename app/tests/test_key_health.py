import unittest
from pathlib import Path
from ethmonitor.config import load
from ethmonitor.store import Store
from ethmonitor.key_health import evaluate
from ethmonitor.runtime import fault
class KeyTests(unittest.TestCase):
 def setUp(self):
  self.s=Store(':memory:');self.c=load(Path(__file__).resolve().parents[1]/'config.example.json');self.c['point_policy']['mode']='realtime';self.now=1800000100
  for sym in self.c['symbols']:
   self.s.db.execute('INSERT INTO prices VALUES(?,?,?)',(sym,100,self.now))
   for p in self.c['periods']:
    step=300 if p=='5m' else 1800;last=(int(self.now//step)-1)*step*1000
    self.s.db.execute('INSERT INTO markets VALUES(?,?,?,?,?)',(sym,p,last,None,None))
    self.s.db.execute('INSERT INTO market_cache VALUES(?,?,?,?,?)',(sym,p,'[]','[]',self.now))
  for k in ('worker:feishu','worker:voip','sip:1001'):self.s.heartbeat(k,True,now=self.now)
 def tearDown(self):self.s.close()
 def metrics(self,master=True):return {x['component']:x for x in evaluate(self.s.db,self.c,self.now,master)}
 def test_four_only_and_disabled_channels_standby(self):
  r=self.metrics();self.assertEqual(len(r),4);self.assertEqual(r['key:market']['state'],'ok');self.assertEqual(r['key:processing']['state'],'ok');self.assertEqual(r['key:phone']['state'],'standby')
 def test_market_aggregation_and_progress_are_distinct(self):
  self.s.db.execute('UPDATE prices SET stamp=stamp-100');self.assertEqual(self.metrics()['key:market']['state'],'failed')
  self.assertEqual(self.metrics()['key:processing']['state'],'ok');self.s.db.execute('UPDATE markets SET last_open=last_open-18000000');self.assertEqual(self.metrics()['key:processing']['state'],'failed')
 def test_enabled_phone_failure_but_master_closed_standby(self):
  self.c['notifications']['voip_enabled']=True;self.s.heartbeat('sip:1001',False,now=self.now)
  self.assertEqual(self.metrics()['key:phone']['state'],'failed');self.assertEqual(self.metrics(False)['key:phone']['state'],'standby')
 def test_recent_failed_delivery_not_suppressed_work(self):
  self.c['notifications']['feishu_enabled']=True
  self.s.record_event(dict(id='x',symbol='ETHUSDT',period='5m',candle_open=0,kind='ema9',direction='BELOW',text='fixture'),self.c,self.now-5)
  self.s.db.execute("UPDATE deliveries SET status='unknown' WHERE channel='feishu'");self.assertEqual(self.metrics()['key:feishu']['state'],'failed')
  self.s.db.execute("UPDATE deliveries SET status='suppressed'");self.assertEqual(self.metrics()['key:feishu']['state'],'ok')
 def test_raw_component_failure_never_creates_customer_event(self):
  for t in (100,150,200):fault(self.s,'ETHUSDT:5m',False,self.c,t,notify=False)
  self.assertEqual(self.s.db.execute('SELECT count(*) FROM events').fetchone()[0],0);self.assertEqual(self.s.db.execute('SELECT count(*) FROM health_detections').fetchone()[0],3)
 def test_unresolved_failure_does_not_age_into_normal(self):
  self.c['notifications']['feishu_enabled']=True
  self.s.record_event(dict(id='old',symbol='ETHUSDT',period='5m',candle_open=0,kind='ema9',direction='BELOW',text='fixture'),self.c,self.now-3600)
  self.s.db.execute("UPDATE deliveries SET status='unknown' WHERE channel='feishu'")
  self.assertEqual(self.metrics()['key:feishu']['state'],'failed')
