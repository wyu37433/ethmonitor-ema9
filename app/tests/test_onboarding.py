import json,os,tempfile,time,unittest,subprocess
from pathlib import Path
from unittest.mock import patch
from ethmonitor.onboarding import Onboarding,valid_url
import test_console
URL='https://open.feishu.cn/page/cli?user_code=TEST-ONLY&lpv=1.0.98'
PNG='iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aX2sAAAAASUVORK5CYII='
class SetupTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.binary=self.root/'fake-cli';self.configure('import time; time.sleep(30)');self.m=Onboarding(self.root/'state',self.binary,timeout=3);real_popen=subprocess.Popen;self.mock=patch('ethmonitor.onboarding.subprocess.Popen',side_effect=lambda args,**kw:real_popen([str(self.binary)] if 'ethmonitor.registration_worker' in args else args,**kw));self.mock.start()
 def configure(self,body):
  import sys
  self.binary.write_text('#!'+sys.executable+'\nimport sys,pathlib,base64,json,time\nif sys.argv[1:3]==["auth","qrcode"]:\n pathlib.Path("setup.png").write_bytes(base64.b64decode('+repr(PNG)+'));sys.exit(0)\n'+body+'\n');self.binary.chmod(0o700)
 def tearDown(self):
  self.m.cancel()
  if self.m.thread:self.m.thread.join(6)
  self.mock.stop();self.tmp.cleanup()
 def wait(self,phase):
  for _ in range(150):
   s=self.m.snapshot()
   if s['phase']==phase:return s
   time.sleep(.03)
  self.fail(str(s))
 def test_url_validation(self):
  self.assertTrue(valid_url(URL));self.assertTrue(valid_url(URL.replace('/page/cli','/page/launcher')))
  for u in ['http://open.feishu.cn/page/cli?user_code=x','https://open.feishu.cn.evil/page/cli?user_code=x','https://open.feishu.cn@evil/page/cli?user_code=x','https://open.feishu.cn/page/cli','https://open.feishu.cn/page/cli?user_code=x#evil']:self.assertFalse(valid_url(u))
 def test_does_not_start_on_read(self):self.assertEqual(self.m.snapshot()['phase'],'idle');self.assertFalse((self.root/'state').exists())
 def test_missing_cli(self):
  with self.assertRaises(ValueError):Onboarding(self.root/'x',self.root/'missing').start()
 def test_link_qr_and_no_secrets(self):
  self.configure('print(json.dumps({"url":'+repr(URL)+',"expires_at":time.time()+60}),flush=True);import time;time.sleep(30)');self.m.start();s=self.wait('waiting')
  for _ in range(60):
   s=self.m.snapshot()
   if s.get('qr_data_url'):break
   time.sleep(.03)
  self.assertEqual(s['verification_url'],URL);self.assertTrue(s['qr_data_url'].startswith('data:image/png;base64,'));self.assertNotIn('secret-value',json.dumps(s));self.assertNotIn('TEST-ONLY',(self.m.root/'state.json').read_text());self.assertEqual(self.m.root.stat().st_mode&0o777,0o700)
 def test_duplicate_start_idempotent(self):
  self.m.start();thread=self.m.thread;self.m.start();self.assertIs(thread,self.m.thread)
 def test_cancel_hides_link(self):
  self.configure('print(json.dumps({"url":'+repr(URL)+',"expires_at":time.time()+60}),flush=True);import time;time.sleep(30)');self.m.start();self.wait('waiting');s=self.m.cancel();self.assertEqual(s['phase'],'cancelled');self.assertNotIn('verification_url',s);self.m.thread.join(5);self.assertIsNone(self.m.proc)
 def test_failure_does_not_leak_output(self):
  self.configure('print("app_secret=DO_NOT_RETURN");sys.exit(2)');self.m.start();s=self.wait('failed');self.assertNotIn('DO_NOT_RETURN',json.dumps(s))
 def test_expiry(self):
  self.m.timeout=.15;self.m.start();self.wait('expired');self.m.thread.join(5);self.assertIsNone(self.m.proc)
 def test_success_saved_no_automatic_restart(self):
  self.configure('sys.exit(0)');self.m.start();s=self.wait('candidate_ready');self.assertTrue((self.m.root/'candidate-home').is_file());self.assertFalse((self.m.root/'active-home').exists());self.assertNotIn('DO_NOT_RETURN',json.dumps(s))
  with self.assertRaises(ValueError):self.m.start()
 def test_restart_marks_interrupted(self):
  self.m.start();other=Onboarding(self.m.root,self.binary);self.assertEqual(other.snapshot()['phase'],'starting')
 def test_retries_isolated(self):
  self.configure('sys.exit(2)');self.m.start();self.wait('failed');self.m.thread.join(3);home=self.m.home;self.m.start();self.wait('failed');self.assertNotEqual(home,self.m.home)

 def test_preserves_existing_app_and_shared_qr(self):
  self.m.root.mkdir();(self.m.root/'active-home').write_text('original-app')
  self.configure('print(json.dumps({"url":'+repr(URL)+',"expires_at":time.time()+60}),flush=True);time.sleep(.4)')
  self.m.start();self.wait('waiting');other=Onboarding(self.m.root,self.binary)
  for _ in range(50):
   if other.snapshot().get('qr_data_url'):break
   time.sleep(.03)
  self.assertEqual(other.snapshot()['verification_url'],URL)
  other.start();self.assertIsNone(other.thread)
  self.wait('candidate_ready');self.assertEqual((self.m.root/'active-home').read_text(),'original-app')
 def test_external_cancel(self):
  self.m.start();other=Onboarding(self.m.root,self.binary);other.cancel();self.wait('cancelled')

class SetupApiTests(test_console.ConsoleTests):
 def test_setup_requires_auth(self):
  for method,path,body in [('GET','/api/feishu/setup',None),('POST','/api/feishu/setup/start',{}),('POST','/api/feishu/setup/cancel',{})]:self.assertEqual(self.request(method,path,body,auth=False)[0],401)
 def test_setup_read_no_creation(self):
  code,_,raw=self.request('GET','/api/feishu/setup');self.assertEqual(code,200);self.assertEqual(json.loads(raw)['phase'],'idle')
 def test_setup_cross_origin(self):self.assertEqual(self.request('POST','/api/feishu/setup/start',{},headers={'Origin':'https://evil.invalid'})[0],403)
 def test_setup_rejects_fields(self):self.assertEqual(self.request('POST','/api/feishu/setup/start',{'binary':'evil'})[0],400)
 def test_start_missing_cli_conflict(self):
  with patch('ethmonitor.console.manager') as get:
   get.return_value.start.side_effect=ValueError('cli_unavailable');self.assertEqual(self.request('POST','/api/feishu/setup/start',{})[0],409)
 def test_start_preserves_business_config(self):
  before=self.config.read_bytes()
  with patch('ethmonitor.console.manager') as get:
   get.return_value.start.return_value={'phase':'starting'};self.assertEqual(self.request('POST','/api/feishu/setup/start',{})[0],200)
  self.assertEqual(before,self.config.read_bytes())
 def test_cancel_api(self):
  with patch('ethmonitor.console.manager') as get:
   get.return_value.cancel.return_value={'phase':'cancelled'};code,_,raw=self.request('POST','/api/feishu/setup/cancel',{});self.assertEqual(code,200);self.assertEqual(json.loads(raw)['phase'],'cancelled')

class ControlApiTests(test_console.ConsoleTests):
 def test_control_requires_auth(self):
  for method,path,body in [('GET','/api/feishu/control',None),('POST','/api/feishu/control/settings',{}),('POST','/api/feishu/control/pair',{})]:self.assertEqual(self.request(method,path,body,auth=False)[0],401)
 def test_control_default_disabled(self):
  code,_,raw=self.request('GET','/api/feishu/control');self.assertEqual(code,200);self.assertFalse(json.loads(raw)['enabled'])
 def test_pair_requires_created_app(self):self.assertEqual(self.request('POST','/api/feishu/control/pair',{})[0],409)
 def test_no_automatic_app_create(self):
  self.request('GET','/api/feishu/control');self.assertFalse((self.config.parent/'feishu-onboarding'/'active-home').exists())
 def test_control_cross_origin(self):self.assertEqual(self.request('POST','/api/feishu/control/settings',{},headers={'Origin':'https://evil.invalid'})[0],403)
