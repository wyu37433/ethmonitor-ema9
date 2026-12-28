import hashlib,json,os,tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch
from ethmonitor.config import load,save
from ethmonitor.bot_control import Control,root_for,control_root_name
from ethmonitor.bot_cards import render
ROOT=Path(__file__).resolve().parents[1]

class ScopedBotTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.c=Path(self.tmp.name)/'config.json'
  cfg=load(ROOT/'config.example.json');cfg['symbols']=['BTCUSDT','ETHUSDT'];save(self.c,cfg)
  self.env=patch.dict(os.environ,{'EM_FEISHU_CONTROL_ROOT':'feishu-onboarding-btc','EM_FEISHU_SYMBOLS':'BTCUSDT'});self.env.start()
  self.bot=Control(self.c);self.home=self.bot.root/'attempt-fixture';self.home.mkdir();(self.bot.root/'active-home').write_text(str(self.home));self.bot.settings(True,'')
  code=self.bot.pairing()['pairing_code'];self.assertIn('绑定成功',self.bot.handle(self.event('绑定 '+code)))
 def tearDown(self):self.env.stop();self.tmp.cleanup()
 def event(self,text,sender='ou_boss',chat='oc_private'):
  return dict(type='im.message.receive_v1',message_id='om_'+hashlib.sha256((text+str(time.time_ns())).encode()).hexdigest()[:20],sender_id=sender,chat_id=chat,sender_type='user',message_type='text',content=text,create_time=str(int(time.time()*1000)),chat_type='p2p')
 def confirm(self,text):
  reply=self.bot.handle(self.event(text));self.assertIn('待确认',reply);code=reply.split('确认 ')[1].split()[0];return self.bot.handle(self.event('确认 '+code))
 def add_eth_point(self):
  cfg=load(self.c);cfg['points'].append({'id':'fs_eth0000000000001','symbol':'ETHUSDT','period':'5m','enabled':True,'price':2500.0,'direction':'up','once':True,'cooldown_seconds':60,'notify':'feishu'});save(self.c,cfg)
 def test_separate_root(self):
  self.assertEqual(self.bot.root.name,'feishu-onboarding-btc');self.assertEqual(root_for(self.c).name,'feishu-onboarding-btc')
  with patch.dict(os.environ,{'EM_FEISHU_CONTROL_ROOT':''}):self.assertEqual(root_for(self.c).name,'feishu-onboarding')
  with patch.dict(os.environ,{'EM_FEISHU_CONTROL_ROOT':'../etc'}):
   with self.assertRaises(ValueError):control_root_name()
 def test_help_mentions_scope(self):
  r=self.bot.handle(self.event('帮助'));self.assertIn('只管理 BTCUSDT',r);self.assertIn('添加点位 BTCUSDT',r)
 def test_add_own_symbol_ok(self):
  self.assertIn('已保存',self.confirm('添加点位 BTCUSDT 5m 80000 向上 文字'));self.assertEqual(load(self.c)['points'][0]['symbol'],'BTCUSDT')
 def test_add_other_symbol_rejected(self):
  before=self.c.read_bytes();self.assertIn('无效',self.bot.handle(self.event('添加点位 ETHUSDT 5m 2500 向上 文字')));self.assertEqual(before,self.c.read_bytes())
  self.assertIn('无效',self.bot.handle(self.event('添加免打扰 ETHUSDT 5m 2400 2450')))
 def test_other_symbol_rules_hidden_and_untouchable(self):
  self.add_eth_point();before=self.c.read_bytes()
  self.assertEqual(self.bot.handle(self.event('查看点位')).split('\n')[0],'尚未设置规则。')
  for cmd in ('删除点位','停用点位'):self.assertIn('无效',self.bot.handle(self.event(cmd+' fs_eth0000000000001')))
  self.assertIn('无效',self.bot.handle(self.event('点位通知 fs_eth0000000000001 电话')))
  self.assertEqual(before,self.c.read_bytes())
 def test_all_points_override_limited_to_scope(self):
  self.add_eth_point();self.confirm('添加点位 BTCUSDT 5m 80000 向上 文字');self.confirm('通知方式 电话 全部点位')
  pts={p['symbol']:p['notify'] for p in load(self.c)['points']};self.assertEqual(pts,{'ETHUSDT':'feishu','BTCUSDT':'voip'})
 def test_cards_scoped(self):
  self.add_eth_point()
  with self.bot.db() as d:
   add=json.dumps(render(self.bot,d,'ou_boss','oc_private','add_point'),ensure_ascii=False)
   pts=json.dumps(render(self.bot,d,'ou_boss','oc_private','points'),ensure_ascii=False)
  self.assertIn('BTCUSDT',add);self.assertNotIn('"ETHUSDT"',add);self.assertIn('BTC行情监控',add)
  self.assertNotIn('fs_eth0000000000001',pts)
 def test_unscoped_sees_everything(self):
  self.add_eth_point()
  with patch.dict(os.environ,{'EM_FEISHU_SYMBOLS':''}):
   r=self.bot.handle(self.event('查看点位'));self.assertIn('fs_eth0000000000001',r)

if __name__=='__main__':unittest.main()
