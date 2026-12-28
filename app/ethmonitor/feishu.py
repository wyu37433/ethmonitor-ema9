"""Text messages only: no urgent_phone, phone numbers, paid voice, or trade endpoints."""
import json
import os
import time
from urllib.request import Request,urlopen

class Feishu:
    def __init__(self,config_path=None,store=None): self.token='';self.expiry=0;self.config_path=config_path;self.store=store
    def route(self,key):
        """Per-symbol bot: FEISHU_<SYMBOL>_APP_ID/_APP_SECRET/_CHAT_ID (e.g. BTCUSDT). Unset -> default channel."""
        if not self.store:return None
        r=self.store.db.execute('SELECT e.symbol FROM deliveries d JOIN events e ON e.id=d.event_id WHERE d.id=?',(key,)).fetchone()
        if not r or not r[0]:return None
        p='FEISHU_'+str(r[0]).upper()+'_'
        app,secret,chat=(os.environ.get(p+n) for n in ('APP_ID','APP_SECRET','CHAT_ID'))
        return (app,secret,chat) if app and secret and chat else None
    def send_routed(self,app,secret,chat,text,key):
        import hashlib
        tokens=self.__dict__.setdefault('route_tokens',{})
        token,expiry=tokens.get(app,('',0))
        if time.time()>=expiry:
            r=self.post('auth/v3/tenant_access_token/internal',{'app_id':app,'app_secret':secret})
            if r.get('code')!=0:raise RuntimeError('feishu_auth_failed')
            token=r['tenant_access_token'];tokens[app]=(token,time.time()+max(0,int(r['expire'])-120))
        r=self.post('im/v1/messages?receive_id_type=chat_id',{'receive_id':chat,'msg_type':'text','content':json.dumps({'text':text},ensure_ascii=False),'uuid':hashlib.sha256(key.encode()).hexdigest()[:40]},token)
        if r.get('code')!=0:
            if r.get('code') in (99991663,99991664,99991668):tokens.pop(app,None)
            raise RuntimeError('feishu_message_failed')
    def post(self,path,payload,token=None):
        headers={'Content-Type':'application/json'}
        if token:headers['Authorization']='Bearer '+token
        req=Request('https://open.feishu.cn/open-apis/'+path,data=json.dumps(payload,ensure_ascii=False).encode(),headers=headers,method='POST')
        with urlopen(req,timeout=12) as res:
            raw=res.read(262145)
            if len(raw)>262144:raise RuntimeError('oversized_response')
            return json.loads(raw)
    def send(self,text,key):
        if self.config_path:
            from .phone_message import event_message
            cached=self.store.db.execute('SELECT rendered_text FROM feishu_presentations WHERE delivery_id=?',(key,)).fetchone() if self.store else None
            if cached:text=cached['rendered_text']
            else:
                text=event_message(text,key,self.config_path)
                if self.store and self.store.db.execute('SELECT 1 FROM deliveries WHERE id=?',(key,)).fetchone():
                    self.store.db.execute('INSERT OR IGNORE INTO feishu_presentations VALUES(?,?,?)',(key,text,time.time()))
                    text=self.store.db.execute('SELECT rendered_text FROM feishu_presentations WHERE delivery_id=?',(key,)).fetchone()['rendered_text']
        routed=self.route(key)
        if routed:
            self.send_routed(*routed,text,key)
            return
        if self.config_path:
            from .bot_control import Control,cli_home
            if cli_home(self.config_path) is not None:
                from .bot_worker import call_cli
                import hashlib
                chat=Control(self.config_path).status()["chat_id"]
                if not chat:raise RuntimeError("feishu_chat_not_bound")
                call_cli(self.config_path,["im","+messages-send","--chat-id",chat,"--text","-","--idempotency-key",hashlib.sha256(key.encode()).hexdigest()[:40]],text)
                return
        if time.time()>=self.expiry:
            r=self.post('auth/v3/tenant_access_token/internal',{'app_id':os.environ['FEISHU_APP_ID'],'app_secret':os.environ['FEISHU_APP_SECRET']})
            if r.get('code')!=0:raise RuntimeError('feishu_auth_failed')
            self.token=r['tenant_access_token'];self.expiry=time.time()+max(0,int(r['expire'])-120)
        r=self.post('im/v1/messages?receive_id_type=chat_id',{'receive_id':os.environ['FEISHU_CHAT_ID'],'msg_type':'text','content':json.dumps({'text':text},ensure_ascii=False),'uuid':key},self.token)
        if r.get('code')!=0:
            if r.get('code') in (99991663,99991664,99991668):self.expiry=0
            raise RuntimeError('feishu_message_failed')
