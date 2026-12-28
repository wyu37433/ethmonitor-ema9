"""Private SDK subprocess. Emits only validated QR metadata, never credentials."""
import json,os,re,resource,subprocess,sys,time
from pathlib import Path
from .vendor.registration import register_app

ADDONS={'preset':False,'scopes':{'tenant':['im:message.p2p_msg:readonly','im:message:send_as_bot','im:message:readonly']},'events':{'items':{'tenant':['im.message.receive_v1']}},'callbacks':{'items':['card.action.trigger']}}

def main():
    from .onboarding import valid_url
    resource.setrlimit(resource.RLIMIT_CORE,(0,0));os.umask(0o077)
    def qr(info):
        url=info['url'];expiry=info['expire_in']
        if not valid_url(url) or type(expiry) not in (int,float) or not 0<expiry<=3600:raise ValueError('invalid_qr')
        print(json.dumps({'url':url,'expires_at':time.time()+expiry}),flush=True)
    result=register_app(on_qr_code=qr,source='ethmonitor',addons=ADDONS,create_only=True,app_preset={'name':'行情监控测试机器人','desc':'私聊指令与卡片设置；正式告警和电话保持关闭'})
    app_id=result.get('client_id','');secret=result.get('client_secret','');identity=result.get('user_info') or {}
    if not re.fullmatch(r'cli_[A-Za-z0-9]+',app_id) or not secret or identity.get('tenant_brand','feishu')!='feishu':raise ValueError('invalid_receipt')
    saved=subprocess.run([sys.argv[1],'config','init','--name','ethmonitor','--app-id',app_id,'--app-secret-stdin','--brand','feishu'],input=(secret+'\n').encode(),stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=90)
    del secret;result.pop('client_secret',None)
    if saved.returncode:raise ValueError('save_failed')
    # No activation: retain a private receipt for subsequent recipient verification.
    fd=os.open('creation-receipt.json',os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
    with os.fdopen(fd,'w') as f:json.dump({'app_id':app_id,'owner_open_id':identity.get('open_id'),'requested':ADDONS,'verified':False},f)

if __name__=='__main__':
    try:main()
    except BaseException:sys.exit(1)
