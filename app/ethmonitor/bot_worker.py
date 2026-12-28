"""Two authenticated CLI streams share one bus; no public callback port or secret copying."""
import hashlib,json,os,selectors,signal,subprocess,threading,time
from .bot_control import Control,cli_home,cli_env
STOP=threading.Event()
def binary():return os.getenv('EM_LARK_CLI','/opt/ethmonitor-v3/tools/lark-cli-1.0.98/lark-cli')
def call_cli(config,args,text):
    home=cli_home(config)
    if home is None:raise RuntimeError('app_not_configured')
    p=subprocess.run([binary(),'--profile','ethmonitor',*args,'--as','bot'],input=text.encode(),stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,env=cli_env(home),cwd=home,timeout=25,umask=0o077)
    if p.returncode:raise RuntimeError('feishu_cli_failed')
def flush_replies(control):
    if not control.status()['enabled']:return
    for r in control.pending_replies():
        if STOP.is_set():break
        key=hashlib.sha256(('reply:'+r['id']).encode()).hexdigest()[:40]
        if r.get('card'):
            args=['im','+messages-reply','--message-id',r['target'],'--msg-type','interactive','--content','-','--idempotency-key',key];text=r['card']
        else:
            from .phone_message import fit_message
            args=['im','+messages-reply','--message-id',r['id'],'--text','-','--idempotency-key',key];text=fit_message(r['reply'])
        call_cli(control.config,args,text);control.replied(r['id'])
def consume(control,event_key):
    # CLI acknowledges card callbacks immediately; application response is a new reply card.
    name='cards' if event_key=='card.action.trigger' else 'messages'
    def heartbeat(phase):
        control.listener_heartbeat(name,phase)
        if name=='messages':control.heartbeat(phase)
    while not STOP.is_set():
        home=cli_home(control.config)
        if not control.status()['enabled'] or home is None:
            heartbeat('disabled' if home else 'awaiting_app');STOP.wait(5);continue
        p=None
        try:
            heartbeat('connecting')
            p=subprocess.Popen([binary(),'--profile','ethmonitor','event','consume',event_key,'--as','bot','--timeout','5m'],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,env=cli_env(home),cwd=home,umask=0o077)
            sel=selectors.DefaultSelector();sel.register(p.stderr,selectors.EVENT_READ,'err');buffers={'out':b'','err':b''};ready=False;started=time.monotonic();last=0;failure=None
            try:
                while not STOP.is_set() and (p.poll() is None or sel.get_map()):
                    if time.monotonic()-last>=5:
                        if not control.status()['enabled'] or cli_home(control.config)!=home:break
                        heartbeat('connected' if ready else 'connecting');last=time.monotonic()
                    if not ready and time.monotonic()-started>45:raise RuntimeError('ready_timeout')
                    for key,_ in sel.select(.5):
                        stream=key.data;chunk=os.read(key.fileobj.fileno(),8192)
                        if not chunk:sel.unregister(key.fileobj);continue
                        buffers[stream]+=chunk
                        if len(buffers[stream])>262144:raise RuntimeError('event_oversized')
                        while b'\n' in buffers[stream]:
                            line,buffers[stream]=buffers[stream].split(b'\n',1)
                            if stream=='err':
                                if ('[event] ready event_key='+event_key).encode() in line and not ready:
                                    ready=True;sel.register(p.stdout,selectors.EVENT_READ,'out');heartbeat('connected')
                                try:
                                    error=json.loads(line).get('error',{})
                                    if error.get('type')=='authorization':failure='authorization_required'
                                except (ValueError,AttributeError):pass
                                continue
                            if not ready:raise RuntimeError('event_before_ready')
                            try:event=json.loads(line)
                            except (ValueError,UnicodeError):continue
                            if name=='cards':control.handle_card(event)
                            else:control.handle(event)
                if failure:heartbeat(failure)
                elif p.poll() not in (None,0):heartbeat('retrying')
            finally:sel.close()
        except Exception:heartbeat('retrying')
        finally:
            if p:
                if p.poll() is None:
                    p.terminate()
                    try:p.wait(timeout=5)
                    except subprocess.TimeoutExpired:p.kill();p.wait(timeout=3)
                p.stdout.close();p.stderr.close()
        STOP.wait(5)
    heartbeat('stopped')
def run(config):
    control=Control(config)
    for sig in (signal.SIGTERM,signal.SIGINT):signal.signal(sig,lambda *_:STOP.set())
    threads=[threading.Thread(target=consume,args=(control,key),daemon=True) for key in ('im.message.receive_v1','card.action.trigger')]
    for t in threads:t.start()
    try:
        while not STOP.is_set():
            try:flush_replies(control);control.listener_heartbeat('replies','ready')
            except Exception:control.listener_heartbeat('replies','retrying')
            STOP.wait(1)
    finally:
        STOP.set()
        for t in threads:t.join(timeout=10)
        control.heartbeat('stopped')
