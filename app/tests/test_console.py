import hashlib
import http.client
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from ethmonitor.config import load,save
from ethmonitor.console import make_server

ROOT=Path(__file__).resolve().parents[1]
TOKEN='fixture-not-a-real-credential-'+'x'*20

class ConsoleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory();cls.config=Path(cls.tmp.name)/'config.json';save(cls.config,load(ROOT/'config.example.json'))
        cls.server=make_server(cls.config,Path(cls.tmp.name)/'db',0,TOKEN);cls.port=cls.server.server_port
        cls.thread=threading.Thread(target=cls.server.serve_forever,daemon=True);cls.thread.start()
    @classmethod
    def tearDownClass(cls):cls.server.shutdown();cls.server.server_close();cls.thread.join();cls.tmp.cleanup()
    def request(self,method,path,body=None,auth=True,headers=None):
        h={'Host':f'127.0.0.1:{self.port}'}
        if auth:h['Authorization']='Bearer '+TOKEN
        if body is not None:h['Content-Type']='application/json';body=json.dumps(body)
        h.update(headers or {});c=http.client.HTTPConnection('127.0.0.1',self.port,timeout=5)
        try:c.request(method,path,body,headers=h);r=c.getresponse();return r.status,dict(r.headers),r.read()
        finally:c.close()
    def current(self):return json.loads(self.request('GET','/api/status')[2])
    def test_static_no_token(self):self.assertEqual(self.request('GET','/',auth=False)[0],200)
    def test_status_requires_token(self):self.assertEqual(self.request('GET','/api/status',auth=False)[0],401)
    def test_wrong_token(self):self.assertEqual(self.request('GET','/api/status',headers={'Authorization':'Bearer wrong'})[0],401)
    def test_dns_rebinding_blocked(self):self.assertEqual(self.request('GET','/api/status',headers={'Host':'attacker.invalid'})[0],403)
    def test_cross_origin_blocked(self):self.assertEqual(self.request('POST','/api/config',{},headers={'Origin':'https://attacker.invalid'})[0],403)
    def test_no_secret_in_status(self):
        raw=self.request('GET','/api/status')[2].decode();self.assertNotIn(TOKEN,raw);self.assertNotIn('FEISHU_APP_SECRET',raw)
    def test_trading_cannot_be_set(self):
        s=self.current();code,_,_=self.request('POST','/api/config',{'revision':s['revision'],'patch':{'trading_enabled':True}});self.assertEqual(code,400)
    def test_revision_conflict(self):self.assertEqual(self.request('POST','/api/config',{'revision':'old','patch':{}})[0],409)
    def test_invalid_repeat(self):
        s=self.current();n=dict(s['config']['notifications'],repeat=0);self.assertEqual(self.request('POST','/api/config',{'revision':s['revision'],'patch':{'notifications':n}})[0],400)
    def test_valid_settings_persist(self):
        s=self.current();n=dict(s['config']['notifications'],repeat=6);self.assertEqual(self.request('POST','/api/config',{'revision':s['revision'],'patch':{'notifications':n}})[0],200);self.assertEqual(load(self.config)['notifications']['repeat'],6)
    def test_gate_visible_as_off(self):
        with patch.dict('os.environ',{'EM_LIVE_NOTIFICATIONS':'NO'}):self.assertEqual(self.current()['effective_channels'],{'feishu':False,'voip':False})
    def test_security_headers(self):
        _,h,_=self.request('GET','/');self.assertEqual(h['Cache-Control'],'no-store');self.assertIn("frame-ancestors 'none'",h['Content-Security-Policy'])
    def test_content_type(self):self.assertEqual(self.request('POST','/api/config',{},headers={'Content-Type':'text/plain'})[0],415)
    def test_weak_token_rejected(self):
        with self.assertRaises(ValueError):make_server(self.config,Path(self.tmp.name)/'db',0,'short')

    def test_point_add_delete_persistence_and_stale_revision(self):
        initial=self.current();original=initial['config']['points']
        rule=dict(id='isolated_delete_fixture',symbol='ETHUSDT',period='5m',price=2500,direction='up',enabled=True,once=True,cooldown_seconds=60,notify='none')
        self.assertEqual(self.request('POST','/api/config',{'revision':initial['revision'],'patch':{'points':original+[rule]}})[0],200)
        self.assertIn(rule,load(self.config)['points']);added=self.current()
        self.assertEqual(self.request('POST','/api/config',{'revision':initial['revision'],'patch':{'points':original}})[0],409)
        self.assertIn(rule,load(self.config)['points'])
        self.assertEqual(self.request('POST','/api/config',{'revision':added['revision'],'patch':{'points':original}})[0],200)
        self.assertEqual(load(self.config)['points'],original)
        self.assertEqual(self.current()['config']['points'],original)

if __name__=='__main__':unittest.main()
