"""Loopback-only authenticated control plane. Never toggles the process-level send gate."""
import copy,hashlib,hmac,json,os,secrets,threading,time,subprocess
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from http.cookies import SimpleCookie
from urllib.parse import urlsplit
from .config import load,save,validate,private_address
from .runtime import channel_live
from .store import Store
from .onboarding import manager
from .config_lock import config_lock
from .bot_control import Control,cli_home
from .health_report import build_report
from .narration import public_catalog,audio_file
ASSETS=Path(__file__).resolve().parent.parent/'web'
CONFIG_LOCK=threading.RLock()

def revision(c):return hashlib.sha256(json.dumps(c,sort_keys=True).encode()).hexdigest()

def expanded_status(config_path,db_path):
    c=load(config_path);s=Store(db_path)
    try:
        r=s.snapshot();r['prices']=[dict(x) for x in s.db.execute('SELECT * FROM prices')];r['ranges']=[dict(x) for x in s.db.execute('SELECT * FROM range_states')];r['point_states']=[dict(x) for x in s.db.execute('SELECT rule_id,last_price,last_fired,armed FROM point_states')]
        r['charts']=[dict(symbol=x['symbol'],period=x['period'],candles=json.loads(x['candles']),ema=json.loads(x['ema']),updated=x['updated']) for x in s.db.execute('SELECT * FROM market_cache')]
        r['audit']=[dict(x) for x in s.db.execute('SELECT stamp,actor,action,summary FROM audit_log ORDER BY id DESC LIMIT 30')]
        r['totals']={'events':s.db.execute('SELECT COUNT(*) FROM events').fetchone()[0],'pending':s.db.execute("SELECT COUNT(*) FROM deliveries WHERE status='pending'").fetchone()[0],'calls_today':s.db.execute("SELECT COUNT(*) FROM calls WHERE created>=?",(time.time()-86400,)).fetchone()[0]}
    finally:s.close()
    r.update(config=c,revision=revision(c),server_time=time.time(),version='3.1.0',effective_channels={key:channel_live(c,key) for key in ('feishu','voip')},master_gate=os.getenv('EM_LIVE_NOTIFICATIONS','NO'),integrations={'feishu_configured':(all(os.getenv(k,'').strip() for k in ['FEISHU_APP_ID','FEISHU_APP_SECRET','FEISHU_CHAT_ID']) or (cli_home(config_path) is not None and bool(Control(config_path).status()['chat_id']))),'feishu_listener_port':None,'feishu_listener_active':False,'external_probe':'endpoint_ready_not_connected','sip_endpoint':c['voip']['endpoint']})
    r['pbx']=None
    try:
        pbx=json.loads(Path('/var/lib/ethmonitor-v3/pbx-status.json').read_text())
        r['pbx']={k:pbx.get(k) for k in ('online','updated','probe_ok','active_channels','endpoint')}
    except (ValueError,OSError):pass
    r['health_report']=build_report(r,c,Control(config_path).status(),r['server_time'])
    return r

def make_server(config_path,db_path,port,token,bind='127.0.0.1'):
    bind=private_address(bind)
    if len(token)<32:raise ValueError('EM_CONSOLE_TOKEN needs at least 32 characters')
    public_origin=os.getenv('EM_PUBLIC_ORIGIN','').strip()
    public_host=''
    if public_origin:
        u=urlsplit(public_origin)
        if u.scheme!='https' or not u.hostname or u.username or u.password or u.port not in (None,443) or u.path or u.query or u.fragment:
            raise ValueError('EM_PUBLIC_ORIGIN must be an exact HTTPS origin')
        public_host=u.netloc
    lock=CONFIG_LOCK;sessions={};attempts={}
    class Handler(BaseHTTPRequestHandler):
        def setup(self):super().setup();self.connection.settimeout(10)
        def log_message(self,*args):pass
        def reply(self,status,body,ctype='application/json; charset=utf-8',headers=None):
            if not isinstance(body,bytes):body=json.dumps(body,ensure_ascii=False).encode()
            self.send_response(status);self.send_header('Content-Type',ctype);self.send_header('Content-Length',str(len(body)));self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff')
            self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
            self.send_header('Referrer-Policy','no-referrer')
            for k,v in (headers or {}).items():self.send_header(k,v)
            self.end_headers();self.wfile.write(body)
        def public_https(self):
            return bool(public_host and self.client_address[0] in ('127.0.0.1','::1') and self.headers.get('Host','')==public_host and self.headers.get('X-Forwarded-Proto','')=='https')
        def origin_ok(self):
            host=self.headers.get('Host','');origin=self.headers.get('Origin')
            if public_host and host==public_host:
                return self.public_https() and (origin is None or origin==public_origin)
            hosts={f'127.0.0.1:{self.server.server_port}',f'localhost:{self.server.server_port}',f'{bind}:{self.server.server_port}'}
            return host in hosts and (origin is None or origin=='http://'+host)
        def authorized(self):
            if hmac.compare_digest(self.headers.get('Authorization',''),'Bearer '+token):return True
            try:
                c=SimpleCookie();c.load(self.headers.get('Cookie',''));sid=c['em_session'].value
                with lock:
                    expires=sessions.get(sid,0)
                    if expires<time.time():sessions.pop(sid,None);return False
                return True
            except (KeyError,ValueError):return False
        def body(self):
            if self.headers.get('Content-Type')!='application/json':raise TypeError('json_required')
            n=int(self.headers.get('Content-Length','0'))
            if not 0<n<=32768:raise ValueError('body_size')
            return json.loads(self.rfile.read(n))
        def audit(self,action,summary):
            s=Store(db_path)
            try:s.db.execute('INSERT INTO audit_log(stamp,actor,action,summary) VALUES(?,?,?,?)',(time.time(),'panel',action,summary))
            finally:s.close()
        def do_GET(self):
            if not self.origin_ok():self.reply(403,{'error':'host_or_origin'});return
            assets={'/':('index.html','text/html; charset=utf-8'),'/app.js':('app.js','text/javascript; charset=utf-8'),'/style.css':('style.css','text/css; charset=utf-8'),'/favicon.svg':('favicon.svg','image/svg+xml')}
            if self.path in assets:
                n,ctype=assets[self.path];self.reply(200,(ASSETS/n).read_bytes(),ctype);return
            if not self.authorized():self.reply(401,{'error':'authentication_required'});return
            try:
                if self.path in ('/api/status','/api/export'):
                    with lock:r=expanded_status(config_path,db_path)
                    self.reply(200,r,headers={'Content-Disposition':'attachment; filename="ethmonitor-diagnostics.json"'} if self.path=='/api/export' else None)
                elif self.path=='/api/voice/catalog':
                    self.reply(200,public_catalog())
                elif self.path.startswith('/api/voice/audio/'):
                    key=self.path.removeprefix('/api/voice/audio/')
                    try:self.reply(200,audio_file(key).read_bytes(),'audio/wav')
                    except ValueError:self.reply(404,{'error':'voice_not_found'})
                elif self.path=='/api/health/report':
                    with lock:r=expanded_status(config_path,db_path)['health_report']
                    self.reply(200,r)
                elif self.path=='/api/feishu/control':
                    self.reply(200,Control(config_path).status())
                elif self.path=='/api/feishu/setup':
                    self.reply(200,manager(config_path).snapshot())
                elif self.path=='/api/health':
                    s=Store(db_path)
                    try:h=[dict(x) for x in s.db.execute('SELECT * FROM health')]
                    finally:s.close()
                    now=time.time();ok=bool(h) and all(x['ok'] and now-x['stamp']<180 for x in h if x['component'].startswith(('worker:','price:','freshness:')))
                    self.reply(200 if ok else 503,{'ok':ok,'time':now,'version':'3.1.0','components':h})
                else:self.reply(404,{'error':'not_found'})
            except Exception:self.reply(500,{'error':'status_read_failed'})
        def do_POST(self):
            if not self.origin_ok():self.reply(403,{'error':'host_or_origin'});return
            if self.path=='/api/session':
                try:
                    payload=self.body();key=self.client_address[0];now=time.time()
                    with lock:
                        attempts[key]=[x for x in attempts.get(key,[]) if now-x<60]
                        if len(attempts[key])>=5:self.reply(429,{'error':'too_many_attempts'});return
                        if not hmac.compare_digest(str(payload.get('token','')),token):attempts[key].append(now);self.reply(401,{'error':'authentication_required'});return
                        sid=secrets.token_urlsafe(32)
                        for old in [k for k,v in sessions.items() if v<now]:sessions.pop(old,None)
                        if len(sessions)>=128:sessions.pop(next(iter(sessions)))
                        sessions[sid]=now+8*3600;attempts.pop(key,None)
                    self.reply(200,{'authenticated':True},headers={'Set-Cookie':'em_session='+sid+'; HttpOnly; SameSite=Strict; Path=/; Max-Age=28800'+('; Secure' if self.public_https() else '')});return
                except (ValueError,TypeError,KeyError):self.reply(400,{'error':'invalid_request'});return
            if not self.authorized():self.reply(401,{'error':'authentication_required'});return
            try:
                payload=self.body()
                if self.path in ('/api/feishu/control/settings','/api/feishu/control/pair'):
                    control=Control(config_path)
                    try:
                        if self.path.endswith('/pair'):
                            if payload!={}:raise ValueError('unexpected_fields')
                            r=control.pairing()
                        else:
                            if set(payload)!={'enabled','chat_id'}:raise ValueError('invalid_control_settings')
                            r=control.settings(payload['enabled'],payload['chat_id'])
                    except ValueError as e:
                        self.reply(409,{'error':str(e)});return
                    self.audit('feishu_control_settings' if self.path.endswith('/settings') else 'feishu_pairing_issued','administrator action; notification gate unchanged')
                    self.reply(200,r);return
                if self.path in ('/api/feishu/setup/start','/api/feishu/setup/cancel'):
                    if payload != {}:raise ValueError('unexpected_fields')
                    setup=manager(config_path)
                    try:r=setup.start() if self.path.endswith('/start') else setup.cancel()
                    except ValueError as e:
                        self.reply(409,{'error':str(e)});return
                    self.audit('feishu_setup_started' if self.path.endswith('/start') else 'feishu_setup_cancelled','owner self-service; notification gate unchanged')
                    self.reply(200,r);return
                if self.path=='/api/logout':
                    try:
                        c=SimpleCookie();c.load(self.headers.get('Cookie',''))
                        with lock:sessions.pop(c['em_session'].value,None)
                    except KeyError:pass
                    self.reply(200,{'logged_out':True},headers={'Set-Cookie':'em_session=; Max-Age=0; HttpOnly; SameSite=Strict; Path=/'+('; Secure' if self.public_https() else '')});return
                if self.path in ('/api/config','/api/validate'):
                    allowed={'notifications','mute_ranges','points','patterns','strategy','point_policy','mute_policy','alert_routes','voip','symbols','periods','poll_seconds','integrations'}
                    if set(payload)!={'revision','patch'} or not isinstance(payload['patch'],dict) or not set(payload['patch'])<=allowed:raise ValueError('patch_keys')
                    with lock,config_lock(config_path):
                        c=load(config_path)
                        if payload['revision']!=revision(c):self.reply(409,{'error':'configuration_changed_refresh_first'});return
                        updated=copy.deepcopy(c);updated.update(payload['patch']);updated=validate(updated)
                        if self.path=='/api/config':save(config_path,updated)
                    if self.path=='/api/config':self.audit('config_saved',', '.join(sorted(payload['patch'])))
                    self.reply(200,{'saved':self.path=='/api/config','valid':True,'revision':revision(updated),'master_gate_unchanged':True});return
                if self.path=='/api/strategy/reset':
                    c=load(config_path)
                    if set(payload)!={'symbol','period','revision'} or payload['symbol'] not in c['symbols'] or payload['period'] not in c['periods']:raise ValueError('market')
                    if payload['revision']!=revision(c):self.reply(409,{'error':'configuration_changed_refresh_first'});return
                    s=Store(db_path)
                    try:s.db.execute('DELETE FROM range_states WHERE symbol=? AND period=?',(payload['symbol'],payload['period']))
                    finally:s.close()
                    self.audit('range_reset',payload['symbol']+' '+payload['period']);self.reply(200,{'reset':True});return
                if self.path=='/api/point/rearm':
                    c=load(config_path)
                    if set(payload)!={'id','revision'} or payload['id'] not in {r['id'] for r in c['points']}:raise ValueError('point')
                    if payload['revision']!=revision(c):self.reply(409,{'error':'configuration_changed_refresh_first'});return
                    s=Store(db_path)
                    try:s.db.execute('DELETE FROM point_states WHERE rule_id=?',(payload['id'],))
                    finally:s.close()
                    self.audit('point_rearm',payload['id']);self.reply(200,{'rearmed':True});return
                if self.path=='/api/self-test':
                    c=load(config_path);validate(c);s=Store(db_path)
                    try:integrity=s.db.execute('PRAGMA quick_check').fetchone()[0]
                    finally:s.close()
                    self.audit('self_test','read-only diagnostics')
                    self.reply(200,{'config_valid':True,'database':integrity,'notifications_sent':0,'calls_started':0,'feishu_listener_active':False,'master_gate':os.getenv('EM_LIVE_NOTIFICATIONS','NO')});return
                self.reply(404,{'error':'not_found'})
            except TypeError:self.reply(415,{'error':'json_required'})
            except (ValueError,KeyError,OverflowError):self.reply(400,{'error':'invalid_configuration'})
            except Exception:self.reply(500,{'error':'operation_failed'})
    server=ThreadingHTTPServer((bind,port),Handler);server.daemon_threads=True;return server

def serve(config_path,db_path,port):
    server=make_server(config_path,db_path,port,os.environ.get('EM_CONSOLE_TOKEN',''))
    vpn=None
    if os.getenv('EM_CONSOLE_VPN_BIND'):
        vpn=make_server(config_path,db_path,server.server_port,os.environ.get('EM_CONSOLE_TOKEN',''),os.environ['EM_CONSOLE_VPN_BIND'])
        threading.Thread(target=vpn.serve_forever,daemon=True).start()
    print('Console: loopback'+(' + WireGuard private interface' if vpn else ''),flush=True)
    try:server.serve_forever()
    finally:
        server.server_close()
        if vpn:vpn.shutdown();vpn.server_close()
