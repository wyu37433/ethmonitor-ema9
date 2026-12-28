import copy,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import URLError
from ethmonitor.config import load,validate
from ethmonitor import market
from ethmonitor.runtime import fault
from ethmonitor.store import Store
ROOT=Path(__file__).resolve().parents[1]
def rows(offset=0):
 return [[offset+i*300000,100,101,99,100,0,offset+(i+1)*300000-1] for i in range(500)]
class BoundaryTests(unittest.TestCase):
 def test_boundary_retried_with_new_time_and_still_closed(self):
  r=rows();start=r[-1][0]
  with patch.object(market,'get',side_effect=[{'serverTime':start-1},r,{'serverTime':start+100},r]) as get,patch.object(market.time,'sleep') as sleep:
   result=market.fetch('ETHUSDT','5m');self.assertEqual(result,r[:-1]);self.assertEqual(get.call_count,4);sleep.assert_called_once_with(.25)
 def test_lagging_klines_retry_and_cap(self):
  r=rows();end=r[-1][6]
  with patch.object(market,'get',side_effect=[{'serverTime':end+1},r]*2) as get,patch.object(market.time,'sleep'):
   with self.assertRaisesRegex(market.MarketValidationError,'candle_boundary_mismatch'):market.fetch('ETHUSDT','5m')
   self.assertEqual(get.call_count,4)
 def test_far_mismatch_no_retry(self):
  r=rows()
  with patch.object(market,'get',side_effect=[{'serverTime':r[-1][0]-3000},r]) as get:
   with self.assertRaises(market.MarketValidationError):market.fetch('ETHUSDT','5m')
   self.assertEqual(get.call_count,2)
 def test_bad_ohlc_not_retried(self):
  r=rows();r[-3][2]=90
  with patch.object(market,'get',side_effect=[{'serverTime':r[-1][0]+100},r]) as get:
   with self.assertRaisesRegex(market.MarketValidationError,'invalid_ohlc'):market.fetch('ETHUSDT','5m')
   self.assertEqual(get.call_count,2)
 def test_network_failure_not_boundary_retry(self):
  with patch.object(market,'get',side_effect=URLError('fixture')) as get:
   with self.assertRaises(URLError):market.fetch('ETHUSDT','5m')
   self.assertEqual(get.call_count,1)
class WindowTests(unittest.TestCase):
 def setUp(self):
  self.s=Store(':memory:');self.c=load(ROOT/'config.example.json');self.c['notifications'].update(feishu_enabled=True,voip_enabled=False)
 def tearDown(self):self.s.close()
 def check(self,ok,now,component='test'):fault(self.s,component,ok,self.c,now,detail='URLError' if not ok else '',elapsed_ms=12)
 def events(self):return [r[0] for r in self.s.db.execute('SELECT direction FROM events ORDER BY created')]
 def test_short_failure_recorded_but_not_notified(self):
  self.check(False,100);self.check(True,120);self.check(True,160)
  self.assertEqual(self.events(),[]);self.assertEqual(self.s.db.execute('SELECT count(*) FROM health_detections').fetchone()[0],3)
 def test_sustained_fault_single_and_stable_recovery(self):
  for t in (100,115,129,130,145,160):self.check(False,t)
  self.assertEqual(self.events(),['FAILED'])
  self.check(True,170);self.check(True,199);self.assertEqual(self.events(),['FAILED'])
  self.check(True,200);self.assertEqual(self.events(),['FAILED','RECOVERED'])
  self.check(True,230);self.assertEqual(self.events(),['FAILED','RECOVERED'])
 def test_recovery_flap_merges_same_incident(self):
  for ok,t in [(False,100),(False,130),(True,140),(False,150),(True,160),(True,180)]:self.check(ok,t)
  self.assertEqual(self.events(),['FAILED']);self.check(True,190);self.assertEqual(self.events(),['FAILED','RECOVERED'])
 def test_real_stagnation_not_suppressed_forever(self):
  for t in range(100,401,15):self.check(False,t,'freshness:price:ETHUSDT')
  self.assertEqual(self.events(),['FAILED']);self.assertEqual(self.s.db.execute('SELECT ok FROM health').fetchone()[0],0)
 def test_independent_components_and_gates(self):
  self.c['notifications']['feishu_enabled']=False
  self.check(False,100,'a');self.check(False,130,'a');self.check(False,130,'b');self.check(True,140,'b')
  self.assertEqual(self.events(),['FAILED']);self.assertEqual(self.s.db.execute("SELECT count(*) FROM deliveries WHERE status='pending'").fetchone()[0],0)
 def test_safe_reason_and_elapsed(self):
  fault(self.s,'a',False,self.c,100,detail='https://secret.example/token',elapsed_ms=35)
  r=self.s.db.execute('SELECT reason,elapsed_ms FROM health_detections').fetchone();self.assertEqual(tuple(r),('check_failed',35))
 def test_restart_retains_window(self):
  with tempfile.TemporaryDirectory() as tmp:
   p=Path(tmp)/'db';s=Store(p);fault(s,'a',False,self.c,100);s.close();s=Store(p);fault(s,'a',False,self.c,130)
   self.assertEqual(s.db.execute('SELECT count(*) FROM events').fetchone()[0],1);s.close()
 def test_policy_bounds(self):
  for policy in ({'failure_seconds':-1,'recovery_seconds':30},{'failure_seconds':30},{'failure_seconds':float('nan'),'recovery_seconds':30}):
   c=copy.deepcopy(self.c);c['fault_policy']=policy
   with self.assertRaises(ValueError):validate(c)
 def test_backward_clock_does_not_false_recover(self):
  self.check(False,100);self.check(False,130);self.check(True,140);self.check(True,120)
  self.assertEqual(self.events(),['FAILED']);self.check(True,150);self.assertEqual(self.events(),['FAILED','RECOVERED'])
 def test_missing_checks_not_proof_of_stable_recovery(self):
  self.check(False,100);self.check(False,130);self.check(True,140);self.check(True,300)
  self.assertEqual(self.events(),['FAILED']);self.check(True,330);self.assertEqual(self.events(),['FAILED','RECOVERED'])
 def test_raw_history_retention(self):
  self.check(True,100)
  for i in range(999):self.check(True,90000+i)
  self.assertEqual(self.s.db.execute('SELECT min(stamp) FROM health_detections').fetchone()[0],90000)
 def test_gate_off_incident_never_replayed_when_channel_enabled(self):
  self.c['notifications']['feishu_enabled']=False;self.check(False,100);self.check(False,130)
  self.c['notifications']['feishu_enabled']=True;self.check(False,160)
  self.assertEqual(self.events(),['FAILED']);self.assertEqual(self.s.db.execute("SELECT count(*) FROM deliveries WHERE status='pending'").fetchone()[0],0)
 def test_retry_configuration_bounds(self):
  for p in ({'attempts':4,'delay_seconds':.25},{'attempts':True,'delay_seconds':.25},{'attempts':2,'delay_seconds':-1}):
   c=copy.deepcopy(self.c);c['market_retry']=p
   with self.assertRaises(ValueError):validate(c)
 def test_stale_detection_reason(self):
  fault(self.s,'freshness:price:ETHUSDT',False,self.c,100)
  self.assertEqual(self.s.db.execute('SELECT reason FROM health_detections').fetchone()[0],'stale_data')
