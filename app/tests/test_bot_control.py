import hashlib,json,os,tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch
from ethmonitor.config import load,save
from ethmonitor.bot_control import Control,cli_home
from ethmonitor.feishu import Feishu
ROOT=Path(__file__).resolve().parents[1]
class BotTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.c=Path(self.tmp.name)/'config.json';save(self.c,load(ROOT/'config.example.json'));self.bot=Control(self.c);self.home=self.bot.root/'attempt-fixture';self.home.mkdir();(self.bot.root/'active-home').write_text(str(self.home));self.bot.settings(True,'');self.bind()
 def tearDown(self):self.tmp.cleanup()
 def event(self,text,sender='ou_boss',mid=None,chat='oc_private',**kwargs):
  return dict(type='im.message.receive_v1',message_id=mid or 'om_'+hashlib.sha256((text+str(time.time_ns())).encode()).hexdigest()[:20],sender_id=sender,chat_id=chat,sender_type='user',message_type='text',content=text,create_time=str(int(time.time()*1000)),chat_type='p2p',**kwargs)
 def bind(self):
  code=self.bot.pairing()['pairing_code'];self.assertIn('绑定成功',self.bot.handle(self.event('绑定 '+code)))
 def confirm(self,text):
  reply=self.bot.handle(self.event(text));self.assertIn('待确认',reply);code=reply.split('确认 ')[1].split()[0];return self.bot.handle(self.event('确认 '+code))
 def private_scope(self):
  (self.home/'creation-receipt.json').write_text(json.dumps({'app_id':'cli_test','owner_open_id':'ou_boss'}))
  (self.bot.root/'owner-chat.json').write_text(json.dumps({'app_id':'cli_test','owner_open_id':'ou_boss','chat_id':'oc_private','chat_type':'p2p'}))
  (self.bot.root/'owner-scope-required').touch()
 def test_private_scope_denies_other_chat_and_group(self):
  self.private_scope();self.assertIsNotNone(self.bot.handle(self.event('帮助')))
  self.assertIsNone(self.bot.handle(self.event('帮助',chat='oc_other')))
  e=self.event('帮助');e['chat_type']='group';self.assertIsNone(self.bot.handle(e))
 def test_private_scope_rejects_other_user_pairing(self):
  self.private_scope();code=self.bot.pairing()['pairing_code'];self.assertIsNone(self.bot.handle(self.event('绑定 '+code,sender='ou_other')))
 def test_private_scope_fails_closed(self):
  self.private_scope();(self.bot.root/'owner-chat.json').unlink();self.assertIsNone(self.bot.handle(self.event('帮助')))
  self.private_scope();(self.home/'creation-receipt.json').write_text('{}');self.assertIsNone(self.bot.handle(self.event('帮助')))
 def test_untrusted_sender_ignored(self):self.assertIsNone(self.bot.handle(self.event('通知方式 电话',sender='ou_other')))
 def test_help(self):self.assertIn('添加点位',self.bot.handle(self.event('帮助')))
 def test_read_state(self):
  reply=self.bot.handle(self.event('查看状态'));self.assertIn('实时运行状态',reply);self.assertIn('总门禁关闭',reply);self.assertFalse(load(self.c)['trading_enabled'])
 def test_preview_not_saved(self):
  before=self.c.read_bytes();self.bot.handle(self.event('添加点位 ETHUSDT 5m 2500 向上 文字'));self.assertEqual(before,self.c.read_bytes())
 def test_point_confirm_and_panel_sync(self):
  self.assertIn('已保存',self.confirm('添加点位 ETHUSDT 5m 2500 向上 文字'));r=load(self.c)['points'][0];self.assertEqual(r['price'],2500);self.assertEqual(r['notify'],'feishu');self.assertEqual(r['direction'],'up');self.assertTrue(r['once'])
 def test_default_period(self):self.confirm('添加点位 ETHUSDT 2500 双向 电话');self.assertEqual(load(self.c)['points'][0]['period'],'5m')
 def test_mute(self):self.confirm('添加免打扰 ETHUSDT 30m 2400 2450');self.assertEqual(load(self.c)['mute_ranges'][0]['upper'],2450)
 def test_delete(self):
  self.confirm('添加点位 ETHUSDT 2500 双向 电话');rid=load(self.c)['points'][0]['id'];self.confirm('删除点位 '+rid);self.assertEqual(load(self.c)['points'],[])
 def test_route(self):
  with patch.dict(os.environ,{'EM_LIVE_NOTIFICATIONS':'NO'}):self.confirm('通知方式 电话');self.assertEqual(os.environ['EM_LIVE_NOTIFICATIONS'],'NO')
  self.assertEqual(load(self.c)['alert_routes']['point'],'voip');self.assertFalse(load(self.c)['trading_enabled'])
 def test_fault_route(self):self.confirm('异常提醒 两者');self.assertEqual(load(self.c)['alert_routes']['fault'],'both')
 def test_repeat(self):self.confirm('消息连发 5 2');self.assertEqual(load(self.c)['notifications']['repeat'],5)
 def test_invalid_values_no_write(self):
  before=self.c.read_bytes()
  for text in ['消息连发 5 0','添加点位 ETHUSDT NaN 双向 电话','添加免打扰 ETHUSDT 2450 2400','添加点位 ETHUSDT -1 向上 文字']:
   self.assertIn('无效',self.bot.handle(self.event(text)));self.assertEqual(before,self.c.read_bytes())
 def test_unsupported_command_no_write(self):
  before=self.c.read_bytes();self.bot.handle(self.event('执行 rm -rf /'));self.assertEqual(before,self.c.read_bytes())
 def test_replayed_message_same_result(self):
  e=self.event('添加点位 ETHUSDT 2500 双向 文字');a=self.bot.handle(e);self.assertEqual(a,self.bot.handle(e))
 def test_confirmation_wrong_sender(self):
  r=self.bot.handle(self.event('通知方式 电话'));code=r.split('确认 ')[1].split()[0];self.assertIsNone(self.bot.handle(self.event('确认 '+code,sender='ou_other')))
 def test_confirmation_wrong_chat(self):
  r=self.bot.handle(self.event('通知方式 电话'));code=r.split('确认 ')[1].split()[0];self.assertIn('不存在',self.bot.handle(self.event('确认 '+code,chat='oc_other')))
 def test_conflict_with_panel(self):
  r=self.bot.handle(self.event('通知方式 电话'));code=r.split('确认 ')[1].split()[0];c=load(self.c);c['poll_seconds']=25;save(self.c,c);self.assertIn('未保存',self.bot.handle(self.event('确认 '+code)));self.assertEqual(load(self.c)['poll_seconds'],25)
 def test_old_message_ignored(self):
  e=self.event('通知方式 电话');e['create_time']='1';self.assertIsNone(self.bot.handle(e))
 def test_bot_message_ignored(self):
  e=self.event('通知方式 电话');e['sender_type']='bot';self.assertIsNone(self.bot.handle(e))
 def test_pair_code_single_use(self):
  code=self.bot.pairing()['pairing_code'];self.assertIn('成功',self.bot.handle(self.event('绑定 '+code,sender='ou_second')));self.assertIsNone(self.bot.handle(self.event('绑定 '+code,sender='ou_third')))
 def test_binding_rejected_in_group(self):
  code=self.bot.pairing()['pairing_code'];e=self.event('绑定 '+code,sender='ou_other');e['chat_type']='group';self.assertIsNone(self.bot.handle(e))
 def test_disabled_ignores(self):self.bot.settings(False,'');self.assertIsNone(self.bot.handle(self.event('帮助')))
 def test_chat_validation(self):
  with self.assertRaises(ValueError):self.bot.settings(True,'https://evil')
 def test_home_cannot_escape(self):
  (self.bot.root/'active-home').write_text('/tmp');self.assertIsNone(cli_home(self.c))
 def test_pair_hash_not_exposed(self):self.assertNotIn('pairing_hash',json.dumps(self.bot.status()))
 def test_pending_replies(self):
  for r in self.bot.pending_replies():self.bot.replied(r['id'])
  self.assertEqual(self.bot.pending_replies(),[])
 def test_cli_alert_sending_uses_bound_group(self):
  self.bot.settings(True,'oc_alerts')
  with patch('ethmonitor.bot_worker.call_cli') as call:
   Feishu(self.c).send('fixture','key');self.assertIn('oc_alerts',call.call_args.args[1])
 def test_no_group_refuses_alert(self):
  with self.assertRaises(RuntimeError):Feishu(self.c).send('fixture','key')
