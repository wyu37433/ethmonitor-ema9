"""Actual worker subprocess with fake authenticated CLI streams; no network calls."""
import hashlib,json,os,subprocess,sys,tempfile,time,unittest
from pathlib import Path
from ethmonitor.config import load,save
from ethmonitor.bot_control import Control
from ethmonitor.bot_cards import render
ROOT=Path(__file__).resolve().parents[1]
class CardWorkerTest(unittest.TestCase):
 def test_two_stream_form_confirmation_and_reply(self):
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp);config=root/'config.json';save(config,load(ROOT/'config.example.json'));control=Control(config)
   home=control.root/'attempt-fixture';home.mkdir();(control.root/'active-home').write_text(str(home));control.settings(True,'')
   with control.db() as d:
    d.execute('INSERT INTO admins VALUES(?)',('ou_owner',));card=render(control,d,'ou_owner','oc_test','add_point')
   form=next(e for e in card['body']['elements'] if e['tag']=='form');name=form['elements'][-1]['name']
   event=dict(type='card.action.trigger',event_id='fixture_submit',timestamp=str(int(time.time()*1000)),operator_id='ou_owner',message_id='om_menu',chat_id='oc_test',host='im_message',action_tag='button',action_value='',action_name=name,form_value=json.dumps(dict(symbol='ETHUSDT',period='5m',price='2500',direction='双向',notify='文字')),card_content=json.dumps(card))
   cli=root/'fake-cli';cli.write_text('#!'+sys.executable+'\n'+'''import sys,time,pathlib,os,json
home=pathlib.Path(os.environ['HOME'])
if 'event' in sys.argv:
 key=sys.argv[sys.argv.index('consume')+1]
 print('[event] ready event_key='+key,file=sys.stderr,flush=True)
 if key=='card.action.trigger':
  event='''+repr(event)+'''
  print(json.dumps(event),flush=True)
  for _ in range(200):
   found=False
   for p in home.glob('reply-*.json'):
    c=json.loads(p.read_text())
    for el in c.get('body',{}).get('elements',[]):
     if el.get('tag')=='button' and el['text']['content']=='确认保存':
      event.update(event_id='fixture_confirm',timestamp=str(int(time.time()*1000)),action_name='',form_value='',action_value=json.dumps(el['behaviors'][0]['value']))
      print(json.dumps(event),flush=True);found=True;break
    if found:break
   if found:break
   time.sleep(.05)
 time.sleep(30)
elif 'im' in sys.argv:
 key=sys.argv[sys.argv.index('--idempotency-key')+1]
 text=sys.stdin.read();json.loads(text)
 (home/('reply-'+key+'.json')).write_text(text)
else:raise SystemExit(2)
''');cli.chmod(0o700)
   env=dict(os.environ,EM_LARK_CLI=str(cli),PYTHONDONTWRITEBYTECODE='1',EM_LIVE_NOTIFICATIONS='NO');p=subprocess.Popen([sys.executable,'-m','ethmonitor','feishu-control','--config',str(config),'--db',str(root/'state.db')],cwd=ROOT,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
   try:
    for _ in range(240):
     if len(load(config)['points'])==1 and not control.pending_replies():break
     if p.poll() is not None:self.fail('worker exited')
     time.sleep(.05)
    self.assertEqual(load(config)['points'][0]['price'],2500);self.assertFalse(load(config)['notifications']['feishu_enabled']);self.assertFalse(load(config)['notifications']['voip_enabled'])
    self.assertEqual(len(list(home.glob('reply-*.json'))),2)
    listeners={r['name']:r['phase'] for r in control.status()['listeners']};self.assertEqual(listeners['cards'],'connected');self.assertEqual(listeners['messages'],'connected')
   finally:
    p.terminate()
    try:p.wait(timeout=15)
    except subprocess.TimeoutExpired:p.kill();p.wait(timeout=3)
   self.assertEqual(p.returncode,0)
