import importlib.util
import tempfile
import unittest
from pathlib import Path
from ethmonitor.config import load,validate
from ethmonitor.voip import render_call
ROOT=Path(__file__).resolve().parents[1]

class DeploymentHandoffTests(unittest.TestCase):
 def config(self):return load(ROOT/'config.example.json')
 def renderer(self):
  spec=importlib.util.spec_from_file_location('handoff_renderer', ROOT/'deploy/render_asterisk.py')
  m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m
 def test_endpoint_1001_call(self):
  c=self.config();c['voip']['endpoint']='1001';validate(c)
  self.assertIn('Channel: PJSIP/1001\n',render_call('a'*32,c['voip']))
 def test_endpoint_9001_backward_compatible(self):
  c=self.config();c['voip']['endpoint']='9001';validate(c)
  self.assertIn('Channel: PJSIP/9001\n',render_call('a'*32,c['voip']))
 def test_endpoint_injection_rejected(self):
  for endpoint in ('1001\nApplication: System','1002','+86138','PJSIP/1001'):
   c=self.config();c['voip']['endpoint']=endpoint
   with self.assertRaises(ValueError):validate(c)
   with self.assertRaises(ValueError):render_call('a'*32,c['voip'])
 def test_renderer_1001_and_custom_module_path(self):
  with tempfile.TemporaryDirectory() as d:
   dest=Path(d)/'asterisk';self.renderer().render(dest,'10.77.0.1','1001','/usr/lib64/asterisk/modules')
   sip=(dest/'pjsip.conf').read_text()
   self.assertIn('username=1001',sip);self.assertIn('aors=1001',sip);self.assertNotIn('9001',sip)
   self.assertIn('bind=10.77.0.1:5068',sip)
   self.assertIn('astmoddir => /usr/lib64/asterisk/modules',(dest/'asterisk.conf').read_text())
   account=Path(d)/'sip-account.private.txt';self.assertEqual(account.stat().st_mode&0o777,0o600)
   password=next(l.split('=',1)[1] for l in account.read_text().splitlines() if l.startswith('Password='))
   self.assertEqual(len(password),48)
 def test_renderer_refuses_invalid_endpoint_before_writing(self):
  with tempfile.TemporaryDirectory() as d:
   dest=Path(d)/'asterisk'
   with self.assertRaises(ValueError):self.renderer().render(dest,'10.77.0.1','1001\nmalicious')
   self.assertFalse(dest.exists())
 def test_bootstrap_has_early_existing_pbx_guard(self):
  text=(ROOT/'deploy/bootstrap.sh').read_text()
  self.assertLess(text.index('systemctl is-active --quiet asterisk.service'),text.index('groupadd'))
  self.assertLess(text.index('systemctl is-active --quiet asterisk.service'),text.index('apt-get'))
 def test_activation_after_all_units_staged(self):
  text=(ROOT/'deploy/bootstrap.sh').read_text()
  self.assertGreater(text.index('mv -Tf'),text.index('systemctl daemon-reload'))
 def test_vpn_boot_order(self):
  text=(ROOT/'deploy/ethmonitor-asterisk.service').read_text()
  self.assertIn('Requires=wg-quick@wg0.service',text)
 def test_unchanged_default_off(self):
  c=self.config();self.assertFalse(c['trading_enabled']);self.assertFalse(c['notifications']['feishu_enabled']);self.assertFalse(c['notifications']['voip_enabled'])
