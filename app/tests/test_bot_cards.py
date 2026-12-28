import concurrent.futures,copy,hashlib,json,os,tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch
from ethmonitor.bot_control import Control
from ethmonitor.bot_cards import render,form_command
from ethmonitor.config import load,save
from ethmonitor.bot_worker import flush_replies,STOP
ROOT=Path(__file__).resolve().parents[1]
class CardTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.config=Path(self.tmp.name)/'config.json';save(self.config,load(ROOT/'config.example.json'));self.c=Control(self.config)
  home=self.c.root/'attempt-test';home.mkdir();(self.c.root/'active-home').write_text(str(home));self.c.settings(True,'')
  with self.c.db() as d:d.execute('INSERT INTO admins VALUES(?)',('ou_owner',))
 def tearDown(self):self.tmp.cleanup()
 def menu(self,view='home'):
  with self.c.db() as d:return render(self.c,d,'ou_owner','oc_test',view)
 def event(self,card,label=None,form=None):
  elements=card['body']['elements'];button=next(e for e in (elements) if e['tag']=='button' and (label is None or e['text']['content']==label)) if form is None else next(e for e in elements if e['tag']=='form')['elements'][-1]
  return dict(type='card.action.trigger',event_id=hashlib.sha256(str(time.time_ns()).encode()).hexdigest(),timestamp=str(int(time.time()*1000)),operator_id='ou_owner',message_id='om_menu',chat_id='oc_test',host='im_message',action_tag='button',action_value=json.dumps(button['behaviors'][0]['value']) if form is None else '',action_name=button.get('name',''),form_value=json.dumps(form) if form is not None else '',card_content=json.dumps(card))
 def latest(self):
  with self.c.db() as d:return json.loads(d.execute('SELECT card FROM card_outbox ORDER BY rowid DESC LIMIT 1').fetchone()[0])
 def point_preview(self):
  return self.event(self.menu('add_point'),form=dict(symbol='ETHUSDT',period='5m',price='2500',direction='向上',notify='文字'))
 def confirm(self):return self.c.handle_card(self.event(self.latest(),'确认保存'))
 def text(self,text):
  return self.c.handle(dict(message_id='om_'+hashlib.sha256(str(time.time_ns()).encode()).hexdigest()[:20],sender_id='ou_owner',chat_id='oc_test',sender_type='user',message_type='text',content=text,create_time=str(int(time.time()*1000)),chat_type='p2p'))
 def test_microsecond_home_buttons_all_reply(self):
  card=self.menu()
  for button in [x for x in card['body']['elements'] if x['tag']=='button']:
   with self.subTest(label=button['text']['content']):
    e=self.event(card,button['text']['content']);e['timestamp']=str(time.time_ns()//1000)
    self.assertIsNotNone(self.c.handle_card(e))
 def test_microsecond_form_confirmation_and_replay(self):
  e=self.point_preview();e['timestamp']=str(time.time_ns()//1000);reply=self.c.handle_card(e)
  self.assertIn('待确认',reply);self.assertEqual(reply,self.c.handle_card(e));self.assertEqual(load(self.config)['points'],[])
  confirm=self.event(self.latest(),'确认保存');confirm['timestamp']=str(time.time_ns()//1000)
  self.assertIn('已保存',self.c.handle_card(confirm));self.c.handle_card(confirm);self.assertEqual(len(load(self.config)['points']),1)
 def test_timestamp_units_keep_freshness_and_reject_invalid(self):
  card=self.menu()
  for scale in (1000,1000000):
   for delta in (-301,60):
    e=self.event(card,'运行状态');e['timestamp']=str(int((time.time()+delta)*scale));self.assertIsNone(self.c.handle_card(e))
  for invalid in ('NaN','Infinity','1793694369000000.0','1793694369',None,1793694369000000):
   e=self.event(card,'运行状态');e['timestamp']=invalid;self.assertIsNone(self.c.handle_card(e))
 def test_add_delete_point_requires_confirmation_and_persists(self):
  self.c.handle_card(self.point_preview());self.confirm();rid=load(self.config)['points'][0]['id']
  card=self.menu('points');e=self.event(card,'删除点位');reply=self.c.handle_card(e)
  self.assertIn('待确认',reply);self.assertIn('ETHUSDT',reply);self.assertIn('2500',reply);self.assertEqual(load(self.config)['points'][0]['id'],rid)
  self.assertIn('已保存',self.confirm());self.assertEqual(load(self.config)['points'],[])
  fresh=Control(self.config);self.assertEqual(load(fresh.config)['points'],[])
 def test_delete_cancel_and_concurrent_change_preserve_points(self):
  self.c.handle_card(self.point_preview());self.confirm();card=self.menu('points')
  self.c.handle_card(self.event(card,'删除点位'));preview=self.latest();self.c.handle_card(self.event(preview,'取消变更'));self.assertEqual(len(load(self.config)['points']),1)
  self.c.handle_card(self.event(self.menu('points'),'删除点位'));preview=self.latest()
  c=load(self.config);c['points'][0]['price']=2600;save(self.config,c)
  self.assertIn('配置已变更',self.c.handle_card(self.event(preview,'确认保存')));self.assertEqual(load(self.config)['points'][0]['price'],2600)
 def test_separate_home_add_and_delete_complete_flow(self):
  home=self.menu();labels=[x['text']['content'] for x in home['body']['elements'] if x['tag']=='button']
  self.assertIn('新增点位',labels);self.assertIn('删除点位',labels)
  self.c.handle_card(self.event(home,'新增点位'));form=self.latest()
  self.c.handle_card(self.event(form,form=dict(symbol='ETHUSDT',period='5m',price='2500',direction='向上',notify='文字')));self.confirm()
  self.c.handle_card(self.event(self.latest(),'查看已有点位'));self.assertIn('2500',json.dumps(self.latest()))
  self.c.handle_card(self.event(self.menu(),'删除点位'));listing=self.latest();self.assertIn('请选择要删除',json.dumps(listing,ensure_ascii=False))
  self.c.handle_card(self.event(listing,'选择删除 ETHUSDT 2500.0'));self.assertEqual(len(load(self.config)['points']),1)
  self.confirm();self.assertEqual(load(self.config)['points'],[])
 def test_delete_picker_empty_and_pagination(self):
  self.c.handle_card(self.event(self.menu(),'删除点位'));self.assertIn('当前没有可删除',json.dumps(self.latest(),ensure_ascii=False))
  c=load(self.config);c['points']=[dict(id='page_'+str(i),symbol='ETHUSDT',period='5m',price=2500+i,direction='up',enabled=True,once=True,cooldown_seconds=60,notify='none') for i in range(6)];save(self.config,c)
  self.c.handle_card(self.event(self.menu(),'删除点位'));listing=self.latest();self.assertIn('下一页',json.dumps(listing,ensure_ascii=False))
  self.c.handle_card(self.event(listing,'下一页'));last=self.latest();self.assertIn('2505',json.dumps(last));self.assertNotIn('选择删除 ETHUSDT 2500',json.dumps(last,ensure_ascii=False))
  self.c.handle_card(self.event(last,'选择删除 ETHUSDT 2505'));self.confirm();self.assertEqual(len(load(self.config)['points']),5)
 def test_status_repeated_click_and_clear_result(self):
  card=self.menu();first=self.event(card,'运行状态');self.c.handle_card(first)
  self.assertIn('运行状态',self.latest()['header']['title']['content'])
  second=self.event(card,'运行状态');self.assertIn('实时运行状态',self.c.handle_card(second))
  self.assertEqual(self.c.handle_card(first),self.c.handle_card(first))
  self.assertIn('刷新运行状态',json.dumps(self.latest(),ensure_ascii=False))
 def test_status_read_failure_returns_visible_reply(self):
  with patch('ethmonitor.health_report.read_report',side_effect=OSError('fixture')):
   reply=self.c.handle_card(self.event(self.menu(),'运行状态'))
  self.assertIn('暂时无法读取运行状态',reply);self.assertTrue(self.c.pending_replies())
 def test_strategy_card_uses_plain_chinese_without_config_dump(self):
  card=self.menu('strategy');text=json.dumps(card,ensure_ascii=False)
  for key in ('seed_signals','breakout_basis','reset_policy','"mode"'):self.assertNotIn(key,text)
  self.assertIn('涨跌方向变化几次',text);self.assertIn('下一步：核对设置',text)
  self.assertEqual(form_command('strategy',{'seeds':'3','basis':'收盘','reset':'扩展'}),['区间策略','3','收盘','扩展'])
 def test_menu_text_enqueues_interactive(self):
  self.text('菜单');self.assertEqual(self.latest()['schema'],'2.0')
 def test_preview_no_write_then_confirm(self):
  before=self.config.read_bytes();self.assertIn('待确认',self.c.handle_card(self.point_preview()));self.assertEqual(before,self.config.read_bytes());self.assertIn('已保存',self.confirm());self.assertEqual(load(self.config)['points'][0]['price'],2500)
 def test_callback_replay_not_double_apply(self):
  e=self.point_preview();a=self.c.handle_card(e);self.assertEqual(a,self.c.handle_card(e));confirm=self.event(self.latest(),'确认保存');a=self.c.handle_card(confirm);self.assertEqual(a,self.c.handle_card(confirm));self.assertEqual(len(load(self.config)['points']),1)
 def test_repeat_click_new_event_not_double_apply(self):
  self.c.handle_card(self.point_preview());card=self.latest();self.c.handle_card(self.event(card,'确认保存'));self.assertIn('已使用',self.c.handle_card(self.event(card,'确认保存')));self.assertEqual(len(load(self.config)['points']),1)
 def test_unauthorized_and_wrong_chat(self):
  e=self.point_preview()
  for k,v in [('operator_id','ou_stranger'),('chat_id','oc_other'),('host','im_top_notice'),('timestamp','1'),('timestamp','NaN')]:
   bad=dict(e,**{k:v});self.assertIsNone(self.c.handle_card(bad))
  self.assertEqual(load(self.config)['points'],[])
 def test_other_admin_cannot_confirm(self):
  self.c.handle_card(self.point_preview());e=self.event(self.latest(),'确认保存')
  with self.c.db() as d:d.execute('INSERT INTO admins VALUES(?)',('ou_second',))
  e['operator_id']='ou_second';self.assertIsNone(self.c.handle_card(e));self.assertEqual(load(self.config)['points'],[])
 def test_forged_action(self):
  e=self.point_preview();e['action_name']='a_'+'0'*32;self.assertIsNone(self.c.handle_card(e))
 def test_stale_card_revision(self):
  e=self.point_preview();c=load(self.config);c['poll_seconds']=25;save(self.config,c);self.assertIn('配置已变更',self.c.handle_card(e));self.assertEqual(load(self.config)['points'],[])
 def test_expired_action(self):
  e=self.point_preview()
  with self.c.db() as d:d.execute('UPDATE card_actions SET expires=0')
  self.assertIn('过期',self.c.handle_card(e))
 def test_expired_confirmation(self):
  self.c.handle_card(self.point_preview())
  with self.c.db() as d:d.execute('UPDATE pending SET expires=0')
  self.assertIn('过期',self.confirm());self.assertEqual(load(self.config)['points'],[])
 def test_cancel(self):
  self.c.handle_card(self.point_preview());card=self.latest();self.assertIn('取消',self.c.handle_card(self.event(card,'取消变更')));self.assertIn('不存在',self.c.handle_card(self.event(card,'确认保存')))
 def test_configuration_race_confirm(self):
  self.c.handle_card(self.point_preview());card=self.latest();events=[self.event(card,'确认保存') for _ in range(2)]
  with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(self.c.handle_card,events))
  self.assertEqual(sum('已保存' in x for x in results),1);self.assertEqual(len(load(self.config)['points']),1)
 def test_form_injection_invalid_numbers_and_fields(self):
  for change in [dict(price='NaN'),dict(price='-1'),dict(price='1\n通知方式 电话'),dict(symbol='XXX'),dict(price={}),dict(extra='x')]:
   e=self.point_preview();values=json.loads(e['form_value']);values.update(change);e['form_value']=json.dumps(values);self.assertIn('无效',self.c.handle_card(e));self.assertEqual(load(self.config)['points'],[])
 def test_strategy_semantics_and_gate(self):
  e=self.event(self.menu('strategy'),form=dict(seeds='4',basis='影线',reset='重建'));self.assertIn('已收盘',self.c.handle_card(e));self.confirm();c=load(self.config);self.assertEqual(c['strategy'],dict(mode='range',seed_signals=4,breakout_basis='wick',reset_policy='restart'));self.assertFalse(c['trading_enabled']);self.assertFalse(c['notifications']['feishu_enabled'])
 def test_mute_create_disable_delete(self):
  e=self.event(self.menu('add_mute'),form=dict(symbol='BTCUSDT',period='30m',lower='60000',upper='65000'));self.c.handle_card(e);self.confirm();self.c.handle_card(self.event(self.menu('mute_ranges'),'停用'));self.confirm();self.assertFalse(load(self.config)['mute_ranges'][0]['enabled']);self.c.handle_card(self.event(self.menu('mute_ranges'),'删除免打扰'));self.confirm();self.assertEqual(load(self.config)['mute_ranges'],[])
 def test_point_disable_enable(self):
  self.c.handle_card(self.point_preview());self.confirm();self.c.handle_card(self.event(self.menu('points'),'停用'));self.confirm();self.assertFalse(load(self.config)['points'][0]['enabled']);self.c.handle_card(self.event(self.menu('points'),'启用'));self.confirm();self.assertTrue(load(self.config)['points'][0]['enabled'])
 def test_notification_scope_explicit(self):
  self.c.handle_card(self.point_preview());self.confirm()
  for scope,expect in [('默认','feishu'),('全部点位','voip')]:
   e=self.event(self.menu('notifications'),form=dict(route='电话',scope=scope,fault='文字',repeat='5',interval='2'));self.c.handle_card(e)
   with patch.dict(os.environ,{'EM_LIVE_NOTIFICATIONS':'NO'}):self.confirm();self.assertEqual(os.environ['EM_LIVE_NOTIFICATIONS'],'NO')
   c=load(self.config);self.assertEqual(c['points'][0]['notify'],expect);self.assertEqual(c['notifications']['repeat'],5);self.assertEqual(c['notifications']['interval_seconds'],2)
 def test_disabled_rejects(self):
  e=self.point_preview();self.c.settings(False,'');self.assertIsNone(self.c.handle_card(e))
 def test_unknown_malformed_callbacks(self):
  for e in [None,{},dict(self.point_preview(),form_value='bad'),dict(self.point_preview(),action_name='',action_value='[]')]:
   result=self.c.handle_card(e);self.assertTrue(result is None or '无效' in result)
 def test_card_reply_target_and_stable_idempotency(self):
  self.text('菜单');STOP.clear()
  with patch('ethmonitor.bot_worker.call_cli',side_effect=RuntimeError('offline')) as send:
   with self.assertRaises(RuntimeError):flush_replies(self.c)
   first=send.call_args
  with patch('ethmonitor.bot_worker.call_cli') as send:flush_replies(self.c);self.assertEqual(first,send.call_args);self.assertIn('interactive',send.call_args.args[1])
  self.assertFalse(self.c.pending_replies())
 def test_audit_saved_only(self):
  self.c.handle_card(self.point_preview())
  with self.c.db() as d:self.assertEqual(d.execute('select count(*) from control_audit').fetchone()[0],0)
  self.confirm()
  with self.c.db() as d:self.assertEqual(d.execute('select count(*) from control_audit').fetchone()[0],1)
 def test_menu_bounds_and_form_names(self):
  for view in ('home','points','mute_ranges','add_point','add_mute','notifications','strategy'):
   card=self.menu(view);self.assertLess(len(json.dumps(card).encode()),28000);names=[]
   for el in card['body']['elements']:
    if el['tag']=='form':
     names += [x['name'] for x in el['elements']];self.assertEqual(el['elements'][-1]['form_action_type'],'submit')
   self.assertEqual(len(names),len(set(names)))
