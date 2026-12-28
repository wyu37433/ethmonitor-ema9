#!/usr/bin/python3
"""Read-only post-install checks. No tokens, participant IDs or market prices in output."""
import http.client, json, os, time, sqlite3, pathlib, subprocess, hashlib, socket, sys
from pathlib import Path
from urllib.parse import urlparse
def run(*args):
    return subprocess.run(args,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True).stdout.strip()
def require(ok,reason):
    if not ok:raise RuntimeError(reason)
if os.geteuid()!=0:sys.exit("Run diagnostics locally with sudo")
root=Path('/opt/ethmonitor-v3')
base=Path('/etc/ethmonitor-v3')
require((root/'.clean-v47-install').is_file(),'Missing installation marker')
cfg=json.loads((base/'settings/config.json').read_bytes())
secretfile=base/'console.env'
require(secretfile.stat().st_mode&0o077==0 and not secretfile.is_symlink(),'Permission check failed')
token=secretfile.read_text().strip().split('=',1)[1]
require(len(token)>=32,'Token missing')
def get(path,auth=True):
    c=http.client.HTTPConnection('127.0.0.1',8088,timeout=12)
    try:
        c.request('GET',path,headers={'Authorization':'Bearer '+token} if auth else {})
        r=c.getresponse()
        return r.status,r.read()
    finally:c.close()
roles=['console','price','sample','watchdog','feishu','voip','feishu-control','feishu-control-btc']
units=['ethmonitor-v3-'+r+'.service' for r in roles]
units+=['ethmonitor-asterisk.service','ethmonitor-v3-pbx-probe.timer']
service_state={}
for unit in units:
    service_state[unit]=[run('systemctl','is-active',unit),run('systemctl','is-enabled',unit),run('systemctl','show','-p','NRestarts','--value',unit)]
print('Units',json.dumps(service_state,sort_keys=True),flush=True)
require(all(v[:2]==['active','enabled'] for v in service_state.values()),'Unit status')
require(get('/',False)[0]==200,'Console document')
require(get('/api/status',False)[0]==401,'Console must demand authentication')
status,body=get('/api/status')
require(status==200 and token.encode() not in body,'Console authenticated response')
data=json.loads(body)
status,voice=get('/api/voice/catalog')
voice=json.loads(voice)
require(status==200 and voice['count']==84 and voice['ready'],'Voice catalog')
status,audio=get('/api/voice/audio/generic_alert')
require(status==200 and audio[:4]==b'RIFF' and audio[8:12]==b'WAVE','WAV streaming')
require(cfg['trading_enabled'] is False and not data['integrations']['feishu_configured'],'Previous integrations found')
require(data['master_gate']=='NO' and not any(data['effective_channels'].values()),'Notifications must stay off')
require(not any(cfg[k] for k in ('points','patterns','mute_ranges')),'Old rules')
require(not any((base/'settings').glob('**/active-home')),'Old user binding')
require(not any((base/'settings').glob('**/owner-chat.json')),'Old chat')
require(all(not f.read_text().strip() for f in [base/'feishu.env',base/'feishu-btc.env']),'Feishu environment must stay blank')
for p in (base/'sip-account.private.txt',base/'runtime.env'):
    require(p.stat().st_mode & 0o077==0,'Unexpected credential permissions')
lines=run('ss','-H','-lnutp').splitlines()
relevant=[x.split()[4] for x in lines if ('asterisk' in x or x.split()[4].endswith(':8088'))]
print('Local listeners',relevant)
require('127.0.0.1:8088' in relevant,'Missing console binding')
pid=run('systemctl','show','-p','MainPID','--value','ethmonitor-asterisk.service')
require(pid.isdigit() and int(pid)>1,'Missing PBX process')
require(os.readlink('/proc/'+pid+'/ns/net')!=os.readlink('/proc/1/ns/net'),'PBX must be isolated')
adapters=run('nsenter','-t',pid,'-n','ip','-o','link','show')
sip=run('nsenter','-t',pid,'-n','ss','-H','-lun')
require('127.0.0.1:5068' in sip and len(adapters.splitlines())==1 and ': lo:' in adapters,'PBX must be on private loopback')
pbx=json.loads(Path('/var/lib/ethmonitor-v3/pbx-status.json').read_text())
require(pbx.get('probe_ok') and not pbx.get('online') and pbx.get('active_channels')==0 and time.time()-pbx['updated']<60,'PBX standby diagnostics')
print('Asterisk private namespace, no connected device and no active call')
require(all(x.startswith('127.0.0.1:') or x.startswith('[::1]:') for x in relevant),'Public listener')
print('Console HTTP 200 / guest API 401 / authorized API 200 / 84 WAVs / notifications disabled / trading disabled')
db=sqlite3.connect('file:/var/lib/ethmonitor-v3/state.sqlite3?mode=ro',uri=True,timeout=15)
try:
    require(db.execute('PRAGMA quick_check').fetchone()==('ok',),'SQLite')
    require(db.execute('PRAGMA foreign_key_check').fetchone() is None,'SQLite reference integrity')
    calls=db.execute('select count(*) from calls').fetchone()[0]
    attempted=db.execute("select count(*) from deliveries where status IS NOT 'suppressed' or attempts IS NOT 0").fetchone()[0]
    receipts=db.execute('select count(*) from delivery_receipts').fetchone()[0]
    blocked=db.execute("select count(*) from deliveries where status='suppressed' and attempts=0").fetchone()[0]
    require(calls==0 and attempted==0 and receipts==0,'Unexpected outgoing activity or queued work')
    print('SQLite OK / zero calls, receipts or attempts / suppressed entries',blocked)
    workers=[tuple(row) for row in db.execute("select component,ok,round(?-stamp,1) from health where component like 'worker:%' order by component",(time.time(),))]
    charts=[tuple(row) for row in db.execute('SELECT symbol,period,round(?-updated,1) FROM market_cache ORDER BY symbol,period',(time.time(),))]
    prices=[tuple(row) for row in db.execute('SELECT symbol,round(?-stamp,1) FROM prices ORDER BY symbol',(time.time(),))]
    key_health=[tuple(r) for r in db.execute("SELECT component,ok,detail FROM health where component like 'key:%' order by component")]
    print('Workers (seconds)',workers)
    print('Charts (seconds)',charts)
    print('Prices (seconds)',prices)
    print('Health (no provider accounts)',key_health)
    require(len(charts)==4 and all(-5<=x[2]<180 for x in charts),'Check four market data feeds')
    require(len(prices)==2 and all(-5<=x[1]<30 for x in prices),'Check two price feeds')
    require(len(workers)==5 and all(x[1] and -5<=x[2]<180 for x in workers),'Worker health')
    require({r[0] for r in key_health if r[1]}=={'key:processing','key:market','key:feishu','key:phone'},'Processing health')
    require({r[0] for r in key_health if r[2]=='standby'}=={'key:phone','key:feishu'},'Unexpected notification state')
finally:db.close()
print('CHECK_OK',flush=True)
