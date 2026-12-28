"""Owner-initiated CLI app setup. No raw CLI output or credentials cross the API."""
import fcntl
import sys
import base64
import json
import os
from pathlib import Path
import re
import selectors
import subprocess
import tempfile
import threading
import time
from urllib.parse import urlsplit,parse_qs

ACTIVE={'starting','waiting'}
MANAGERS={}
MANAGERS_LOCK=threading.Lock()

def valid_url(url):
    try:
        u=urlsplit(url);q=parse_qs(u.query)
        return u.scheme=='https' and u.netloc=='open.feishu.cn' and u.path in ('/page/cli','/page/launcher') and not u.fragment and bool(q.get('user_code')) and len(url)<8192
    except ValueError:return False

def manager(config_path):
    root=Path(config_path).resolve().parent/'feishu-onboarding'
    with MANAGERS_LOCK:
        if str(root) not in MANAGERS:MANAGERS[str(root)]=Onboarding(root,os.getenv('EM_LARK_CLI','/opt/ethmonitor-v3/tools/lark-cli-1.0.98/lark-cli'))
        return MANAGERS[str(root)]

class Onboarding:
    def __init__(self,root,binary,timeout=3600):
        self.root=Path(root);self.binary=str(binary);self.timeout=timeout;self.lock=threading.RLock();self.proc=None;self.thread=None
        self.state={'phase':'idle'};self.qr=None;self.lock_fd=None
        if (self.root/'state.json').exists():
            try:
                saved=json.loads((self.root/'state.json').read_text())
                self.state={k:saved[k] for k in ('phase','started_at','updated_at') if k in saved}
                if self.state.get('phase') in ACTIVE and not self.external_running():self.state={'phase':'interrupted'}
            except (OSError,ValueError):self.state={'phase':'interrupted'}
    def external_running(self):
        if self.lock_fd is not None:return True
        if not (self.root/'.creation.lock').exists():return False
        with (self.root/'.creation.lock').open('r') as f:
            try:fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:return True
        return False
    def snapshot(self):
        with self.lock:
            if self.lock_fd is None and (self.root/'state.json').exists():
                try:
                    self.state=json.loads((self.root/'state.json').read_text());self.qr=None
                    if self.state.get('phase') in ACTIVE:
                        if not self.external_running():self.state={'phase':'interrupted'}
                        else:
                            q=json.loads((self.root/'qr.json').read_text())
                            if q['expires_at']>time.time() and valid_url(q['verification_url']):self.state.update(q)
                            self.qr=self.state.pop('qr',None)
                except (OSError,ValueError,KeyError):pass
            result=dict(self.state)
            if self.qr:result['qr_data_url']='data:image/png;base64,'+self.qr
            result['cli_available']=Path(self.binary).is_file() and os.access(self.binary,os.X_OK)
            result['notifications_changed']=False
            result['message_control_connected']=False
            return result
    def persist(self):
        self.root.mkdir(mode=0o700,parents=True,exist_ok=True);self.root.chmod(0o700)
        # Phase file excludes URLs and credentials; ephemeral QR metadata lives in a separate owner-only file until completion.
        data={k:self.state[k] for k in ('phase','started_at','updated_at') if k in self.state}
        temp=self.root/'state.tmp';fd=os.open(temp,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
        with os.fdopen(fd,'w') as f:json.dump(data,f);f.flush();os.fsync(f.fileno())
        os.replace(temp,self.root/'state.json')
    def set_phase(self,phase):
        self.state['phase']=phase;self.state['updated_at']=time.time()
        if phase not in ACTIVE:self.state.pop('verification_url',None);self.state.pop('expires_at',None);self.qr=None
        self.persist()
    def start(self):
        with self.lock:
            if self.external_running():return self.snapshot()
            if self.snapshot().get('phase') in ('completed','candidate_ready'):raise ValueError('already_created')
            if self.thread and self.thread.is_alive():raise ValueError('cleanup_in_progress')
            if not Path(self.binary).is_file() or not os.access(self.binary,os.X_OK):raise ValueError('cli_unavailable')
            self.root.mkdir(parents=True,mode=0o700,exist_ok=True);self.root.chmod(0o700)
            self.lock_fd=os.open(self.root/'.creation.lock',os.O_CREAT|os.O_RDWR,0o600)
            try:fcntl.flock(self.lock_fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:
                os.close(self.lock_fd);self.lock_fd=None;return self.snapshot()
            (self.root/'cancel.request').unlink(missing_ok=True)
            (self.root/'qr.json').unlink(missing_ok=True)
            # Every attempt gets a separate CLI home. A cancelled attempt cannot clobber a prior app.
            import secrets
            self.home=self.root/('attempt-'+secrets.token_hex(8));self.home.mkdir(mode=0o700)
            self.state={'phase':'starting','started_at':time.time()};self.qr=None;self.persist()
            self.thread=threading.Thread(target=self.run,daemon=True);self.thread.start()
            return self.snapshot()
    def cancel(self):
        with self.lock:
            self.snapshot()
            if self.state.get('phase') in ACTIVE:
                fd=os.open(self.root/'cancel.request',os.O_CREAT|os.O_WRONLY,0o600);os.close(fd)
                if self.lock_fd is None:return {'phase':'cancelled','notifications_changed':False}
                self.set_phase('cancelled')
                if self.proc and self.proc.poll() is None:self.proc.terminate()
            return self.snapshot()
    def run(self):
        env={'PYTHONPATH':str(Path(__file__).resolve().parent.parent),'PATH':'/usr/bin:/bin','HOME':str(self.home),'XDG_CONFIG_HOME':str(self.home/'config'),'XDG_CACHE_HOME':str(self.home/'cache'),'LARKSUITE_CLI_NO_UPDATE_NOTIFIER':'1','LARKSUITE_CLI_NO_SKILLS_NOTIFIER':'1'}
        p=None
        try:
            with self.lock:
                if self.state['phase'] not in ACTIVE:return
                p=subprocess.Popen([sys.executable,'-m','ethmonitor.registration_worker',self.binary],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,env=env,cwd=self.home,umask=0o077)
                self.proc=p
            deadline=time.monotonic()+self.timeout;tail=b'';sel=selectors.DefaultSelector();sel.register(p.stdout,selectors.EVENT_READ)
            try:
                while True:
                    with self.lock:
                        if self.state['phase'] not in ACTIVE:return
                        if (self.root/'cancel.request').exists():self.set_phase('cancelled');return
                    if time.monotonic()>=deadline:
                        with self.lock:self.set_phase('expired')
                        return
                    events=sel.select(0.2)
                    for key,_ in events:
                        chunk=os.read(key.fileobj.fileno(),4096)
                        if not chunk:sel.unregister(key.fileobj);continue
                        tail+=chunk
                        if len(tail)>32768:raise ValueError('invalid_worker_output')
                        while b'\n' in tail:
                            line,tail=tail.split(b'\n',1)
                            info=json.loads(line);url=info['url'];expires_at=info['expires_at']
                            if not valid_url(url) or not time.time()<expires_at<=time.time()+3600:raise ValueError('invalid_qr')
                            with self.lock:
                                self.state['verification_url']=url;self.state['expires_at']=expires_at;self.set_phase('waiting')
                            deadline=min(deadline,time.monotonic()+expires_at-time.time())
                            self.make_qr(url,env)
                            with self.lock:
                                fd=os.open(self.root/'qr.tmp',os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
                                with os.fdopen(fd,'w') as f:json.dump({'verification_url':url,'expires_at':expires_at,'qr':self.qr},f)
                                os.replace(self.root/'qr.tmp',self.root/'qr.json')
                    if p.poll() is not None and not sel.get_map():break
            finally:sel.close()
            with self.lock:
                if self.state['phase'] not in ACTIVE:return
                if p.returncode==0:
                    # Save only a private pointer; CLI owns its credential storage.
                    ptr=self.root/'candidate-home';fd=os.open(ptr,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
                    with os.fdopen(fd,'w') as f:f.write(str(self.home))
                    self.set_phase('candidate_ready')
                else:self.set_phase('failed')
        except Exception:
            with self.lock:
                if self.state.get('phase') in ACTIVE:self.set_phase('failed')
        finally:
            if p:
                if p.poll() is None:
                    p.terminate()
                    try:p.wait(timeout=3)
                    except subprocess.TimeoutExpired:p.kill();p.wait(timeout=3)
                p.stdout.close()
            with self.lock:
                self.proc=None
                (self.root/'qr.json').unlink(missing_ok=True)
                (self.home/'setup.png').unlink(missing_ok=True)
                if self.lock_fd is not None:os.close(self.lock_fd);self.lock_fd=None
    def make_qr(self,url,env):
        try:
            # CLI intentionally refuses writing under /etc. Generate only the public
            # authorization QR in a private temporary directory, then remove it.
            with tempfile.TemporaryDirectory(prefix='ethmonitor-qr-') as tmp:
                q=subprocess.run([self.binary,'auth','qrcode',url,'--output','setup.png'],env=env,cwd=tmp,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=10,umask=0o077)
                path=Path(tmp)/'setup.png'
                if q.returncode==0 and path.is_file() and path.stat().st_size<=131072:
                    data=path.read_bytes()
                    if data.startswith(b'\x89PNG\r\n\x1a\n'):
                        with self.lock:
                            if self.state.get('verification_url')==url and self.state['phase'] in ACTIVE:self.qr=base64.b64encode(data).decode()
        except (OSError,subprocess.TimeoutExpired):pass

if __name__=='__main__':
    m=Onboarding(sys.argv[1],sys.argv[2]);m.start()
    if m.thread:m.thread.join()
