import copy,json,tempfile,threading,http.client,time,unittest,math,hashlib,os,importlib.util
from pathlib import Path
from ethmonitor.config import load,validate,save
from ethmonitor.store import Store
from ethmonitor.engine import Engine,is_muted
from ethmonitor.rules import process_price,cache_market
from ethmonitor.runtime import fault
from ethmonitor.voip import publish
from ethmonitor.console import make_server
ROOT=Path(__file__).resolve().parents[1]
TOKEN='local-test-only-'+'t'*40

def candles(p,offset=0):
 r=[[i*300000+offset,100,100,100,100,0,(i+1)*300000-1+offset] for i in range(220)];r[-1][1:5]=[p,p,p,p];return r

class Rules31(unittest.TestCase):
 def setUp(self):
  self.c=load(ROOT/'config.example.json');self.c['notifications'].update(feishu_enabled=True,voip_enabled=True);self.c['strategy']['mode']='range';self.c['point_policy']['mode']='realtime';self.c['mute_policy']['basis']='last_price';self.c['voip'].update(enforce_limits=False,queue_on_limit=True);self.s=Store(':memory:');self.e=Engine(self.s)
 def tearDown(self):self.s.close()
 def seed(self):
  for i,p in enumerate([90,110,95]):self.e.process('ETHUSDT','5m',candles(p,i*300000),self.c,now=100+i)
 def point(self,**kw):
  r=dict(id='p',symbol='ETHUSDT',period='5m',enabled=True,price=100,direction='both',once=True,cooldown_seconds=2);r.update(kw);self.c['points']=[r]
 def test_three_seed_then_inside_silent(self):
  self.seed();self.assertEqual(self.e.process('ETHUSDT','5m',candles(105,900000),self.c),[]);r=self.s.db.execute('select * from range_states').fetchone();self.assertEqual((r['lower'],r['upper'],r['locked']),(90,110,1))
 def test_upper_breakout_same_direction(self):
  self.seed();ids=self.e.process('ETHUSDT','5m',candles(111,900000),self.c);self.assertEqual(len(ids),1);self.assertEqual(self.s.db.execute('select kind from events order by created desc limit 1').fetchone()[0],'range_breakout')
 def test_lower_breakout_same_direction(self):
  self.seed();self.assertEqual(len(self.e.process('ETHUSDT','5m',candles(89,900000),self.c)),1)
 def test_exact_range_boundary_silent(self):
  self.seed();self.assertEqual(self.e.process('ETHUSDT','5m',candles(110,900000),self.c),[])
 def test_expand_boundary_prevents_duplicate_break(self):
  self.seed();self.e.process('ETHUSDT','5m',candles(111,900000),self.c);self.assertEqual(self.e.process('ETHUSDT','5m',candles(110.5,1200000),self.c),[])
 def test_restart_policy(self):
  self.c['strategy']['reset_policy']='restart';self.seed();self.e.process('ETHUSDT','5m',candles(111,900000),self.c);r=self.s.db.execute('select * from range_states').fetchone();self.assertEqual((r['seed_count'],r['locked']),(1,0))
 def test_wick_breakout(self):
  self.c['strategy']['breakout_basis']='wick';self.seed();r=candles(105,900000);r[-1][2]=112;self.assertEqual(len(self.e.process('ETHUSDT','5m',r,self.c)),1)
 def test_close_mode_ignores_wick(self):
  self.seed();r=candles(105,900000);r[-1][2]=112;self.assertEqual(self.e.process('ETHUSDT','5m',r,self.c),[])
 def test_markets_have_independent_ranges(self):
  self.seed();self.e.process('BTCUSDT','5m',candles(90),self.c);self.assertEqual(self.s.db.execute('select count(*) from range_states').fetchone()[0],2)
 def test_exact_touch_is_event(self):
  self.point();process_price(self.s,'ETHUSDT',99,self.c,100);self.assertEqual(len(process_price(self.s,'ETHUSDT',100,self.c,101)),1)
 def test_jump_across_target_is_event(self):
  self.point();process_price(self.s,'ETHUSDT',99,self.c,100);self.assertEqual(len(process_price(self.s,'ETHUSDT',101,self.c,101)),1)
 def test_first_above_target_not_a_false_touch(self):
  self.point();self.assertEqual(process_price(self.s,'ETHUSDT',101,self.c,100),[])
 def test_one_shot_does_not_repeat(self):
  self.point();process_price(self.s,'ETHUSDT',100,self.c,100);self.assertEqual(process_price(self.s,'ETHUSDT',100,self.c,200),[])
 def test_direction_filter(self):
  self.point(direction='up');process_price(self.s,'ETHUSDT',101,self.c,100);self.assertEqual(process_price(self.s,'ETHUSDT',99,self.c,101),[])
 def test_repeat_cooldown(self):
  self.point(once=False,cooldown_seconds=10);process_price(self.s,'ETHUSDT',100,self.c,100);self.assertEqual(process_price(self.s,'ETHUSDT',100,self.c,105),[]);self.assertEqual(len(process_price(self.s,'ETHUSDT',100,self.c,110)),1)
 def test_no_network_delivery_from_price_processing(self):
  self.point();process_price(self.s,'ETHUSDT',100,self.c,100);self.assertEqual(self.s.db.execute('select count(*) from calls').fetchone()[0],0)
 def test_touch_inside_mute_suppresses_both(self):
  self.point();self.c['mute_ranges']=[dict(id='m',symbol='ETHUSDT',period='5m',enabled=True,lower=99,upper=101)];process_price(self.s,'ETHUSDT',100,self.c,100);self.assertIsNone(self.s.claim('voip',100));self.assertIsNone(self.s.claim('feishu',100))
 def test_mute_last_price_not_whole_candle(self):
  self.c['mute_ranges']=[dict(id='m',symbol='ETHUSDT',period='5m',enabled=True,lower=90,upper=100)];r=candles(111)[-1];r[3]=80;self.assertFalse(is_muted(self.c,'ETHUSDT','5m',r));self.c['mute_policy']['basis']='candle_overlap';self.assertTrue(is_muted(self.c,'ETHUSDT','5m',r))
 def test_fault_can_route_phone(self):
  self.c['fault_policy']={'failure_seconds':0,'recovery_seconds':0}  # explicit immediate-policy compatibility
  self.c['alert_routes']['fault']='voip';fault(self.s,'test',False,self.c,100);self.assertIsNotNone(self.s.claim('voip',100));self.assertIsNone(self.s.claim('feishu',100))
 def test_fault_transition_dedup(self):
  self.c['fault_policy']={'failure_seconds':0,'recovery_seconds':0}  # explicit immediate-policy compatibility
  fault(self.s,'test',False,self.c,100);fault(self.s,'test',False,self.c,101);fault(self.s,'test',True,self.c,102);self.assertEqual(self.s.db.execute('select count(*) from events').fetchone()[0],2)
 def reserve(self,eid,symbol,now):
  self.s.begin();self.s.record_event(dict(id=eid,symbol=symbol,period='5m',candle_open=now*1000,kind='ema9',direction='ABOVE',text='LOCAL_TEST'),self.c,now);self.s.commit();r=self.s.claim('voip',now);return r,self.s.reserve_call(r,self.c,now)
 def test_cross_symbol_call_queued_not_suppressed(self):
  a,first=self.reserve('eth','ETHUSDT',100);b,second=self.reserve('btc','BTCUSDT',101);self.assertTrue(first);self.assertIsNone(second);self.assertEqual(self.s.db.execute('select status from deliveries where id=?',(b['id'],)).fetchone()[0],'pending');self.s.db.execute("update calls set status='completed'");r=self.s.claim('voip',104);self.assertTrue(self.s.reserve_call(r,self.c,104))
 def test_feishu_listener_stays_null(self):
  self.c['integrations']['feishu_listener_port']=8089
  with self.assertRaises(ValueError):validate(self.c)
 def test_realtime_price_invalid(self):
  for x in [float('nan'),0,-1,True]:
   with self.assertRaises(ValueError):process_price(self.s,'ETHUSDT',x,self.c)
 def test_market_cache_is_real_rows(self):
  cache_market(self.s,'ETHUSDT','5m',candles(90));r=self.s.db.execute('select * from market_cache').fetchone();self.assertEqual(len(json.loads(r['candles'])),96);self.assertEqual(json.loads(r['candles'])[-1][-1],90)
 def test_shared_call_file_permissions(self):
  with tempfile.TemporaryDirectory() as n:
   root=Path(n);(root/'q').mkdir();(root/'s').mkdir();publish('a'*32,self.c['voip'],root/'q',root/'s');self.assertEqual((root/'q'/('ethmonitor-'+'a'*32+'.call')).stat().st_mode&0o777,0o640)
 def test_shared_agi_receipt_permissions(self):
  spec=importlib.util.spec_from_file_location('agi31',ROOT/'deploy/agi_status.py');m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
  with tempfile.TemporaryDirectory() as n:m.record(n,'a'*32,'answered');self.assertEqual((Path(n)/('a'*32+'.json')).stat().st_mode&0o777,0o640)

class API31(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name)/'c.json';save(self.path,load(ROOT/'config.example.json'));self.server=make_server(self.path,Path(self.tmp.name)/'db',0,TOKEN);self.port=self.server.server_port;self.t=threading.Thread(target=self.server.serve_forever,daemon=True);self.t.start()
 def tearDown(self):self.server.shutdown();self.server.server_close();self.t.join();self.tmp.cleanup()
 def req(self,method,path,body=None,auth=True,cookie=None,origin=None):
  h={'Host':f'127.0.0.1:{self.port}'}
  if auth:h['Authorization']='Bearer '+TOKEN
  if cookie:h['Cookie']=cookie
  if origin:h['Origin']=origin
  if body is not None:h['Content-Type']='application/json';body=json.dumps(body)
  c=http.client.HTTPConnection('127.0.0.1',self.port,timeout=3);c.request(method,path,body,h);r=c.getresponse();out=(r.status,dict(r.headers),r.read());c.close();return out
 def current(self):return json.loads(self.req('GET','/api/status')[2])
 def test_session_cookie(self):
  code,h,_=self.req('POST','/api/session',{'token':TOKEN},False);self.assertEqual(code,200);self.assertIn('HttpOnly',h['Set-Cookie']);self.assertEqual(self.req('GET','/api/status',auth=False,cookie=h['Set-Cookie'].split(';')[0])[0],200)
 def test_session_bad_credential(self):self.assertEqual(self.req('POST','/api/session',{'token':'incorrect'},False)[0],401)
 def test_rate_limit(self):
  for _ in range(5):self.req('POST','/api/session',{'token':'wrong'},False)
  self.assertEqual(self.req('POST','/api/session',{'token':'wrong'},False)[0],429)
 def test_new_status_fields(self):
  d=self.current()
  for k in ['charts','prices','ranges','audit','point_states','integrations']:self.assertIn(k,d)
  self.assertIsNone(d['integrations']['feishu_listener_port'])
 def test_validate_does_not_write(self):
  s=self.current();before=self.path.read_bytes();n=dict(s['config']['strategy'],mode='range');self.assertEqual(self.req('POST','/api/validate',{'revision':s['revision'],'patch':{'strategy':n}})[0],200);self.assertEqual(before,self.path.read_bytes())
 def test_self_test_never_dials(self):
  d=json.loads(self.req('POST','/api/self-test',{})[2]);self.assertEqual(d['calls_started'],0);self.assertEqual(d['notifications_sent'],0)
 def test_export_authenticated(self):self.assertEqual(self.req('GET','/api/export',auth=False)[0],401)
 def test_port_field_rejected(self):
  s=self.current();self.assertEqual(self.req('POST','/api/config',{'revision':s['revision'],'patch':{'integrations':{'feishu_listener_port':8090}}})[0],400)
 def test_unknown_reset_market_rejected(self):
  s=self.current();self.assertEqual(self.req('POST','/api/strategy/reset',{'revision':s['revision'],'symbol':'DOGEUSDT','period':'5m'})[0],400)
 def test_new_config_audited(self):
  s=self.current();self.assertEqual(self.req('POST','/api/config',{'revision':s['revision'],'patch':{'point_policy':{'mode':'realtime','tick_seconds':2}}})[0],200);self.assertEqual(self.current()['audit'][0]['action'],'config_saved')
 def test_cross_origin_session_blocked(self):self.assertEqual(self.req('POST','/api/session',{'token':TOKEN},False,origin='https://evil.invalid')[0],403)
