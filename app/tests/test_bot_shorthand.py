import hashlib,os,tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch
from ethmonitor.config import load,save
from ethmonitor.bot_control import Control
ROOT=Path(__file__).resolve().parents[1]

class ShorthandTests(unittest.TestCase):
 symbols=''
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.c=Path(self.tmp.name)/'config.json'
  cfg=load(ROOT/'config.example.json');cfg['symbols']=['BTCUSDT','ETHUSDT'];cfg['periods']=['5m','30m'];save(self.c,cfg)
  self.env=patch.dict(os.environ,{'EM_FEISHU_SYMBOLS':self.symbols});self.env.start()
  self.bot=Control(self.c);self.home=self.bot.root/'attempt-fixture';self.home.mkdir();(self.bot.root/'active-home').write_text(str(self.home));self.bot.settings(True,'')
  code=self.bot.pairing()['pairing_code'];self.bot.handle(self.event('绑定 '+code))
 def tearDown(self):self.env.stop();self.tmp.cleanup()
 def event(self,text):
  return dict(type='im.message.receive_v1',message_id='om_'+hashlib.sha256((text+str(time.time_ns())).encode()).hexdigest()[:20],sender_id='ou_boss',chat_id='oc_private',sender_type='user',message_type='text',content=text,create_time=str(int(time.time()*1000)),chat_type='p2p')
 def say(self,text):return self.bot.handle(self.event(text))
 def confirm(self,text):
  reply=self.say(text);self.assertIn('待确认',reply,reply);code=reply.split('确认 ')[1].split()[0];return self.say('确认 '+code)

class ScopedShorthand(ShorthandTests):
 symbols='ETHUSDT'
 def test_point_plain(self):
  self.assertIn('已保存',self.confirm('提醒 2500'));p=load(self.c)['points'][-1]
  self.assertEqual((p['symbol'],p['period'],p['price'],p['direction'],p['notify'],p['once']),('ETHUSDT','5m',2500.0,'both','inherit',True))
 def test_point_variants(self):
  for text,price in (('到2501提醒我',2501.0),('点位 2502.5',2502.5),('ETH 2503 提醒',2503.0),('提醒 30m 2504',2504.0)):
   self.assertIn('已保存',self.confirm(text));self.assertEqual(load(self.c)['points'][-1]['price'],price)
  self.assertEqual(load(self.c)['points'][-1]['period'],'30m')
 def test_mute_all_periods(self):
  self.assertIn('已保存',self.confirm('2450-2400 不提醒'))
  m=load(self.c)['mute_ranges'];self.assertEqual(sorted(r['period'] for r in m),['30m','5m'])
  self.assertTrue(all(r['lower']==2400 and r['upper']==2450 and r['symbol']=='ETHUSDT' for r in m))
 def test_mute_single_period(self):
  self.confirm('免打扰 5分钟 2400 2450');m=load(self.c)['mute_ranges'];self.assertEqual([r['period'] for r in m],['5m'])
 def test_other_coin_redirected(self):
  before=self.c.read_bytes();self.assertIn('对应的机器人',self.say('提醒 BTC 80000'));self.assertEqual(before,self.c.read_bytes())
 def test_unclear_inputs_explained(self):
  before=self.c.read_bytes()
  self.assertIn('没看懂要提醒的价格',self.say('提醒 2400 2500'))
  self.assertIn('没看懂免打扰',self.say('2400 不提醒'))
  self.assertIn('不能相同',self.say('2400-2400 不提醒'))
  self.assertIn('只支持',self.say('提醒 15m 2500'))
  self.assertEqual(before,self.c.read_bytes())
 def test_existing_commands_untouched(self):
  r=self.say('查看提醒');self.assertNotIn('没看懂',r)
  self.assertIn('已保存',self.confirm('添加点位 ETHUSDT 5m 2600 向上 文字'));self.assertEqual(load(self.c)['points'][-1]['direction'],'up')
 def test_help_shows_quick_examples(self):self.assertIn('提醒 2500',self.say('帮助'))

class UnscopedShorthand(ShorthandTests):
 symbols=''
 def test_needs_symbol(self):self.assertIn('请写上币种',self.say('提醒 2500'))
 def test_with_symbol(self):
  self.assertIn('已保存',self.confirm('提醒 btc 80000'));self.assertEqual(load(self.c)['points'][-1]['symbol'],'BTCUSDT')
 def test_two_symbols(self):self.assertIn('一个币种',self.say('ETH BTC 提醒 2500'))

del ShorthandTests
if __name__=='__main__':unittest.main()
