import hashlib,json,os,tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch
from ethmonitor.config import load,save
from ethmonitor.bot_control import Control
from ethmonitor.bot_cards import render,form_command
ROOT=Path(__file__).resolve().parents[1]

class RangeCardTests(unittest.TestCase):
 symbols='ETHUSDT'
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
 def last_card(self):
  with self.bot.db() as d:return json.loads(d.execute('SELECT card FROM card_outbox ORDER BY rowid DESC LIMIT 1').fetchone()[0])
 def inputs(self,card):
  form=next(e for e in card['body']['elements'] if e.get('tag')=='form')
  return [e['name'] for e in form['elements'] if e.get('tag') in ('input','select_static')]

 def test_keyword_opens_two_input_cards(self):
  for word,title in (('提醒区间','ETH行情监控 · 提醒区间'),('免打扰区间','ETH行情监控 · 免打扰区间')):
   self.say(word);card=self.last_card()
   self.assertEqual(card['header']['title']['content'],title);self.assertEqual(self.inputs(card),['lower','upper'])
   self.assertIn('未设置',json.dumps(card,ensure_ascii=False))
 def test_alert_range_saves_two_points(self):
  self.assertIn('已保存',self.confirm('提醒区间 2400 2500'))
  pts={p['direction']:p for p in load(self.c)['points']}
  self.assertEqual((pts['down']['price'],pts['up']['price']),(2400,2500));self.assertTrue(all(p['symbol']=='ETHUSDT' and p['once'] and p['notify']=='inherit' for p in pts.values()))
 def test_alert_range_replaces_only_itself(self):
  self.confirm('提醒 2043');self.confirm('提醒区间 2400 2500');self.confirm('提醒区间 2300 2600')
  prices=sorted(p['price'] for p in load(self.c)['points']);self.assertEqual(prices,[2043,2300,2600])
  self.say('提醒区间');self.assertIn('2300 – 2600',json.dumps(self.last_card(),ensure_ascii=False))
 def test_mute_range_all_periods_and_replace(self):
  self.confirm('免打扰区间 2400 2450');r=self.confirm('免打扰区间 2410 2460');self.assertIn('替换原来的 2400 – 2450',r)
  m=load(self.c)['mute_ranges'];self.assertEqual(sorted(x['period'] for x in m),['30m','5m']);self.assertTrue(all((x['lower'],x['upper'])==(2410,2460) for x in m))
 def test_bad_values(self):
  before=self.c.read_bytes()
  self.assertIn('下限必须小于上限',self.say('提醒区间 2500 2400'))
  self.assertIn('无效',self.say('免打扰区间 abc 2450'))
  self.assertIn('无效',self.say('免打扰区间 -1 2450'))
  self.assertEqual(before,self.c.read_bytes())
 def test_form_submission(self):
  self.assertEqual(form_command('alert_range',{'lower':'2400','upper':'2500'}),['提醒区间','2400','2500'])
  self.assertEqual(form_command('mute_range',{'lower':'1','upper':'2'}),['免打扰区间','1','2'])
  with self.assertRaises(ValueError):form_command('mute_range',{'lower':'1'})
  with self.assertRaises(ValueError):form_command('mute_range',{'lower':'1','upper':'2','x':'3'})
 def test_other_bot_range_separate(self):
  self.confirm('提醒区间 2400 2500')
  with patch.dict(os.environ,{'EM_FEISHU_SYMBOLS':'BTCUSDT'}):
   self.assertIn('当前提醒区间：未设置',self.say('提醒区间'))
   self.assertIn('已保存',self.confirm('提醒区间 70000 80000'))
  syms=sorted((p['symbol'],p['price']) for p in load(self.c)['points'])
  self.assertEqual(syms,[('BTCUSDT',70000),('BTCUSDT',80000),('ETHUSDT',2400),('ETHUSDT',2500)])
  self.assertIn('对应的机器人',self.say('提醒区间 BTC 1 2'))
 def test_home_menu_has_buttons(self):
  self.say('菜单');s=json.dumps(self.last_card(),ensure_ascii=False);self.assertIn('提醒区间',s);self.assertIn('免打扰区间',s)

class UnscopedRangeCardTests(RangeCardTests):
 symbols=''
 def test_keyword_opens_two_input_cards(self):
  self.say('提醒区间');self.assertEqual(self.inputs(self.last_card()),['symbol','lower','upper'])
 def test_alert_range_saves_two_points(self):
  self.assertIn('请写上币种',self.say('提醒区间 2400 2500'));self.assertIn('已保存',self.confirm('提醒区间 ETH 2400 2500'))
 test_alert_range_replaces_only_itself=test_mute_range_all_periods_and_replace=test_bad_values=test_other_bot_range_separate=None

if __name__=='__main__':unittest.main()
