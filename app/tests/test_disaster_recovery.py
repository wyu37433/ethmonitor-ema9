"""Isolated failure injection. Never contacts production or a notification provider."""
import hashlib,json,os,socket,sqlite3,tempfile,threading,time,unittest
from pathlib import Path
from unittest.mock import patch
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from urllib.error import URLError,HTTPError
from ethmonitor import market
from ethmonitor.config import load,save
from ethmonitor.store import Store
from ethmonitor.runtime import fault
from ethmonitor.key_health import evaluate
ROOT=Path(__file__).resolve().parents[1]
class Handler(BaseHTTPRequestHandler):
 mode='ok'
 def log_message(self,*a):pass
 def do_GET(self):
  if self.mode=='http500':self.send_response(500);self.end_headers();return
  if self.mode=='invalid_json':body=b'{broken'
  else:body=json.dumps({'price':'123.5'}).encode()
  self.send_response(200);self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
class NetworkTests(unittest.TestCase):
 def setUp(self):
  self.server=ThreadingHTTPServer(('127.0.0.1',0),Handler);self.t=threading.Thread(target=self.server.serve_forever,daemon=True);self.t.start();self.base=patch.object(market,'BASE','http://127.0.0.1:'+str(self.server.server_port));self.base.start();Handler.mode='ok'
 def tearDown(self):self.base.stop();self.server.shutdown();self.server.server_close();self.t.join()
 def test_http_error_and_json_error_recover_without_success_fabrication(self):
  for mode,error in [('http500',HTTPError),('invalid_json',ValueError)]:
   Handler.mode=mode
   with self.assertRaises(error):market.price('ETHUSDT')
   Handler.mode='ok';self.assertEqual(market.price('ETHUSDT'),123.5)
 def test_dns_failure_then_recovery(self):
  with patch('socket.getaddrinfo',side_effect=socket.gaierror(socket.EAI_AGAIN,'fixture DNS failure')):
   with self.assertRaises(URLError):market.price('ETHUSDT')
  self.assertEqual(market.price('ETHUSDT'),123.5)
 def test_timeout_then_recovery(self):
  with patch('socket.create_connection',side_effect=TimeoutError('fixture timeout')):
   with self.assertRaises((URLError,TimeoutError)):market.price('ETHUSDT')
  self.assertEqual(market.price('ETHUSDT'),123.5)
class PersistenceTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.path=self.root/'state.sqlite3';self.s=Store(self.path);self.c=load(ROOT/'config.example.json');self.c['notifications'].update(feishu_enabled=True,voip_enabled=True)
 def tearDown(self):self.s.close();self.tmp.cleanup()
 def event(self,key='fixture',now=100):
  return self.s.record_event(dict(id=key,symbol='ETHUSDT',period='5m',candle_open=0,kind='ema9',direction='BELOW',text='fixture'),self.c,now)
 def test_database_lock_failure_does_not_partially_commit_and_recovers(self):
  blocker=sqlite3.connect(self.path);blocker.execute('BEGIN IMMEDIATE');self.s.db.execute('PRAGMA busy_timeout=20')
  try:
   with self.assertRaises(sqlite3.OperationalError):fault(self.s,'key:market',False,self.c,100)
  finally:blocker.rollback();blocker.close()
  fault(self.s,'key:market',False,self.c,100);fault(self.s,'key:market',False,self.c,130)
  self.assertEqual(self.s.db.execute('SELECT count(*) FROM events').fetchone()[0],1)
  self.assertEqual(self.s.db.execute('SELECT count(*) FROM health_detections').fetchone()[0],2)
 def test_disk_capacity_failure_atomic_then_recover(self):
  self.s.db.execute('CREATE TABLE capacity_fixture(payload BLOB)');pages=self.s.db.execute('PRAGMA page_count').fetchone()[0];self.s.db.execute('PRAGMA max_page_count='+str(pages+1))
  with self.assertRaisesRegex(sqlite3.OperationalError,'full'):self.s.db.execute('INSERT INTO capacity_fixture VALUES(?)',(b'x'*2000000,))
  self.assertEqual(self.s.db.execute('SELECT count(*) FROM capacity_fixture').fetchone()[0],0)
  self.s.db.execute('PRAGMA max_page_count=100000');self.assertTrue(self.event());self.assertEqual(self.s.db.execute('PRAGMA integrity_check').fetchone()[0],'ok')
 def test_sqlite_backup_restore_retains_ids_and_duplicate_protection(self):
  self.event();claimed=self.s.claim('feishu',100);backup=self.root/'backup.sqlite3';dest=sqlite3.connect(backup);self.s.db.backup(dest);dest.close()
  recovered=Store(backup)
  try:
   new=recovered.claim('feishu',281);self.assertEqual(claimed['id'],new['id']);self.assertFalse(recovered.finish(claimed,'sent',now=282));self.assertTrue(recovered.finish(new,'sent',now=282))
   self.assertEqual(recovered.db.execute('PRAGMA integrity_check').fetchone()[0],'ok')
  finally:recovered.close()
 def test_corrupt_database_is_not_silently_reinitialized(self):
  bad=self.root/'corrupt.sqlite3';bad.write_bytes(b'corrupt-fixture');before=bad.read_bytes()
  with self.assertRaises(sqlite3.DatabaseError):Store(bad)
  self.assertEqual(bad.read_bytes(),before)
 def test_text_retry_keeps_identity_but_expires_without_backlog_replay(self):
  self.event();r=self.s.claim('feishu',100);self.s.finish(r,'pending','TimeoutError',now=100);self.assertIsNone(self.s.claim('feishu',101))
  retry=self.s.claim('feishu',102);self.assertEqual(retry['id'],r['id']);self.s.finish(retry,'pending','URLError',now=102)
  self.s.close();self.s=Store(self.path);self.assertIsNone(self.s.claim('feishu',1000));self.assertEqual(self.s.db.execute("SELECT count(*) FROM deliveries WHERE channel='feishu' AND status='expired'").fetchone()[0],5)
 def test_uncertain_phone_does_not_redial_after_database_reopen(self):
  self.event();r=self.s.claim('voip',100);self.s.close();self.s=Store(self.path)
  self.assertIsNone(self.s.claim('voip',281));self.assertIsNone(self.s.claim('voip',400));self.assertEqual(self.s.db.execute('SELECT status FROM deliveries WHERE id=?',(r['id'],)).fetchone()[0],'unknown')
 def test_bad_config_never_overwrites_last_good_copy(self):
  path=self.root/'config.json';save(path,self.c);before=path.read_bytes();bad=dict(self.c,trading_enabled=True)
  with self.assertRaises(ValueError):save(path,bad)
  self.assertEqual(path.read_bytes(),before)
 def test_boot_order_missing_dependencies_unknown_then_ready(self):
  now=1800000100
  states=evaluate(self.s.db,self.c,now,master_enabled=False,grace=True)
  self.assertEqual([r['state'] for r in states],['unknown','unknown','standby','standby'])
  states=evaluate(self.s.db,self.c,now,master_enabled=False,grace=False)
  self.assertEqual([r['state'] for r in states],['failed','failed','standby','standby'])
  for sym in self.c['symbols']:
   for p in self.c['periods']:
    step=300 if p=='5m' else 1800;last=(int(now//step)-1)*step*1000
    self.s.db.execute('INSERT INTO market_cache VALUES(?,?,?,?,?)',(sym,p,'[]','[]',now));self.s.db.execute('INSERT INTO markets VALUES(?,?,?,?,?)',(sym,p,last,None,None))
   self.s.db.execute('INSERT INTO prices VALUES(?,?,?)',(sym,100,now))
  self.assertEqual([r['state'] for r in evaluate(self.s.db,self.c,now,False)],['ok','ok','standby','standby'])
