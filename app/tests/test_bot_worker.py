import hashlib,json,os,subprocess,sys,tempfile,time,unittest
from pathlib import Path
from ethmonitor.config import load,save
from ethmonitor.bot_control import Control
ROOT=Path(__file__).resolve().parents[1]
class WorkerTests(unittest.TestCase):
 def test_stream_ready_and_reply_end_to_end_offline(self):
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp);config=root/'config.json';save(config,load(ROOT/'config.example.json'));control=Control(config)
   home=control.root/'attempt-fixture';home.mkdir();(control.root/'active-home').write_text(str(home));control.settings(True,'')
   with control.db() as d:d.execute('INSERT INTO admins VALUES(?)',('ou_owner',))
   event={'type':'im.message.receive_v1','message_id':'om_workerfixture','sender_id':'ou_owner','sender_type':'user','chat_id':'oc_fixture','chat_type':'p2p','message_type':'text','content':'帮助','create_time':str(int(time.time()*1000))}
   cli=root/'fake-cli';cli.write_text('#!'+sys.executable+'\nimport sys,time,pathlib,os,json\nif "event" in sys.argv:\n print("[event] ready event_key=im.message.receive_v1",file=sys.stderr,flush=True)\n print('+repr(json.dumps(event))+',flush=True)\n time.sleep(60)\nelif "im" in sys.argv:\n text=sys.stdin.read()\n pathlib.Path(os.environ["HOME"],"fixture-reply.txt").write_text(text)\n');cli.chmod(0o700)
   env=dict(os.environ,EM_LARK_CLI=str(cli),PYTHONDONTWRITEBYTECODE='1',EM_LIVE_NOTIFICATIONS='NO');before=config.read_bytes()
   p=subprocess.Popen([sys.executable,'-m','ethmonitor','feishu-control','--config',str(config),'--db',str(root/'state.db')],cwd=ROOT,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
   try:
    for _ in range(150):
     if (home/'fixture-reply.txt').exists():break
     if p.poll() is not None:self.fail('worker exited before fixture reply')
     time.sleep(.05)
    self.assertIn('添加点位',(home/'fixture-reply.txt').read_text());self.assertEqual(config.read_bytes(),before)
    for _ in range(30):
     if not control.pending_replies():break
     time.sleep(.05)
    self.assertEqual(control.pending_replies(),[])
   finally:
    p.terminate()
    try:p.wait(timeout=8)
    except subprocess.TimeoutExpired:p.kill();p.wait(timeout=3)
   self.assertEqual(p.returncode,0)
