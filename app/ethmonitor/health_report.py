"""Human-readable live health and Feishu alert text; never sends a message."""
import json,os,re,sqlite3,time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

PANEL=os.environ.get('EM_PANEL_URL', 'http://127.0.0.1:8088/#operations')
def clock(stamp):
    return datetime.fromtimestamp(stamp,ZoneInfo('Asia/Shanghai')).strftime('%Y-%m-%d %H:%M:%S')
def describe(component):
    fresh=component.startswith('freshness:');base=component[10:] if fresh else component
    if base.startswith('price:'):
        return {'key':base,'label':base.split(':',1)[1]+' 实时价格','category':'market','reason':'价格数据超过允许时间未更新' if fresh else '实时价格采集失败','suggestion':'检查价格采集服务、服务器网络和币安公开行情接口。'}
    if re.fullmatch(r'(BTCUSDT|ETHUSDT):(5m|30m)',base):
        sym,period=base.split(':');return {'key':base,'label':sym+' '+period+' 已收盘K线','category':'market','reason':'K线缓存超过允许时间未更新' if fresh else '已收盘K线采集或校验失败','suggestion':'检查行情采样服务、网络以及币安公开K线接口。'}
    if base.startswith('worker:'):
        role=base.split(':',1)[1];names={'sample':'行情采样进程','price':'实时价格进程','feishu':'飞书投递进程','voip':'电话投递进程','watchdog':'看门狗进程'}
        return {'key':base,'label':names.get(role,'后台进程'),'category':'worker','reason':('后台进程心跳超过阈值未更新' if fresh else '工作进程本轮报告失败或运行异常'),'suggestion':'检查服务器对应服务和近期错误日志。'+('进程存活不代表机器人已经接通。' if role=='feishu' else '')}
    if base.startswith('sip:'):
        return {'key':base,'label':'SIP 电话分机 '+base.split(':',1)[1],'category':'voice','reason':'接收电话的 SIP 分机当前不可达，或电话状态探测失败','suggestion':'检查接收设备的 WireGuard、baresip 是否运行及 SIP 注册状态；VPN 在线不等于电话可达。行情采集不受此项影响。'}
    return {'key':base[:80],'label':base[:80],'category':'other','reason':'组件报告异常','suggestion':'打开运行诊断查看具体组件。'}
def limit_for(component,c):
    base=component.removeprefix('freshness:')
    if base.startswith('price:'):return max(30,c.get('point_policy',{}).get('tick_seconds',2)*6)
    if re.fullmatch(r'(BTCUSDT|ETHUSDT):(5m|30m)',base):return max(180,c['poll_seconds']*6)
    if base.startswith('sip:'):return 60
    return 180

def format_fault(component,ok,c,now,started=None,detail=''):
    info=describe(component);title='恢复正常' if ok else '运行异常';text=['【ETHMonitor · '+title+'】','项目：'+info['label'],'时间：'+clock(now)+'（北京时间）']
    text.append('状态：'+('检查已恢复正常' if ok else info['reason']))
    if started is not None:text.append(('本次异常持续约：' if ok else '已记录异常约：')+str(max(0,int(now-started)))+' 秒')
    if detail and re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,47}',detail):text.append('错误类型：'+detail)
    if not ok:text.append('处理建议：'+info['suggestion'])
    if info['category']=='voice' and ok:text.append('电话分机已重新可达；是否拨号仍取决于通知开关和业务规则。')
    text.append('诊断面板：'+PANEL)
    return '\n'.join(text)

def build_report(snapshot,c,control=None,now=None):
    now=time.time() if now is None else now;control=control or {};views=[];lookup={x['component']:dict(x) for x in snapshot.get('health',[])}
    expected=[sym+':'+period for sym in c['symbols'] for period in c['periods']]+['worker:'+x for x in ('sample','price','feishu','voip','watchdog')]
    if c.get('point_policy',{}).get('mode')=='realtime':expected+=['price:'+sym for sym in c['symbols']]
    for name in expected:lookup.setdefault(name,{'component':name,'ok':None,'stamp':None,'detail':''})
    for name,row in sorted(lookup.items()):
        info=describe(name);stamp=row.get('stamp');age=max(0,now-stamp) if isinstance(stamp,(int,float)) else None;limit=limit_for(name,c)
        state='unknown' if row['ok'] is None else 'stale' if age is None or age>=limit else 'ok' if row['ok'] else 'failed'
        info.update(component=name,state=state,age_seconds=None if age is None else round(age,1),last_checked=stamp)
        if state=='unknown':info['reason']='尚无可核对的运行记录'
        elif state=='stale':info['reason']='状态心跳超过 '+str(limit)+' 秒未更新'
        views.append(info)
    # Read current phone probe directly; do not present old heartbeat as a fresh registration.
    pbx=snapshot.get('pbx')
    if isinstance(pbx,dict):
        name='sip:'+str(pbx.get('endpoint','1001'));info=describe(name);age=max(0,now-(pbx.get('updated') if isinstance(pbx.get('updated'),(int,float)) else 0));info.update(component=name,state='ok' if pbx.get('probe_ok') and pbx.get('online') and age<60 else 'failed',age_seconds=round(age,1),last_checked=pbx.get('updated'))
        if not pbx.get('probe_ok'):info['reason']='电话状态探测失败，当前分机状态未确认'
        elif age>=60:info['reason']='电话探测结果超过 60 秒未更新'
        views=[x for x in views if x['component']!=name]+[info]
    failures={}
    for x in views:
        if x['state']!='ok':
            old=failures.get(x['key'])
            if old is None or (old['state']=='unknown' and x['state']!='unknown'):failures[x['key']]=x
    # Data freshness is based on stored prices/cache, not a heartbeat refreshed by failed attempts.
    data=[]
    for x in snapshot.get('prices',[]):
        age=max(0,now-x['stamp']);data.append({'label':x['symbol']+' 实时价格','age_seconds':round(age,1),'updated':x['stamp'],'state':'ok' if age<limit_for('price:'+x['symbol'],c) else 'stale'})
        if age>=limit_for('price:'+x['symbol'],c):
            name='freshness:price:'+x['symbol'];info=describe(name);info.update(component=name,state='stale',age_seconds=round(age,1),last_checked=x['stamp']);failures[info['key']]=info
    for x in snapshot.get('charts',[]):
        age=max(0,now-x['updated']);data.append({'label':x['symbol']+' '+x['period']+' K线缓存','age_seconds':round(age,1),'updated':x['updated'],'state':'ok' if age<max(180,c['poll_seconds']*6) else 'stale'})
    gate=os.getenv('EM_LIVE_NOTIFICATIONS','NO');configured=bool(control.get('app_configured') and control.get('chat_id')) or all(os.getenv(k,'').strip() for k in ('FEISHU_APP_ID','FEISHU_APP_SECRET','FEISHU_CHAT_ID'))
    notes=[]
    if not control.get('app_configured'):notes.append('飞书应用机器人尚未创建绑定，指令连接未接通。')
    elif not control.get('enabled'):notes.append('飞书指令连接开关关闭。')
    elif not control.get('worker') or control['worker']['phase']!='connected' or now-control['worker']['stamp']>=30:notes.append('飞书指令长连接当前尚未就绪。')
    if not configured:notes.append('未配置可用的飞书告警接收群或发送凭据。')
    if gate!='YES':notes.append('服务器正式通知总门禁关闭：当前只记录，不发送行情/故障告警。')
    if not c['notifications']['feishu_enabled']:notes.append('飞书正式通知通道关闭。')
    if c['alert_routes']['fault'] not in ('inherit','feishu','both'):notes.append('异常提醒没有选择飞书文字通道。')
    phone_types=[]
    try:
        from .narration import fault_voice_key,catalog
        voices=catalog()
        for item in failures.values():
            if item['state']=='unknown':item['phone_alert_type']='状态待确认，不生成故障电话类型';continue
            key=fault_voice_key(item['component'],False);item['phone_alert_type']=voices[key]['title']
            if item['phone_alert_type'] not in phone_types:phone_types.append(item['phone_alert_type'])
    except (OSError,ValueError,KeyError,AssertionError):phone_types=['电话类型暂未读取到']
    return {'last_phone_call':next(iter(snapshot.get('calls',[])),None),'phone_alert_types':phone_types,'voip_enabled':c['notifications']['voip_enabled'],'as_of':now,'as_of_text':clock(now),'available':snapshot.get('available',True),'components':views,'anomalies':list(failures.values()),'data':data,'notes':notes,'master_gate':gate,'feishu_alert_ready':bool(configured and gate=='YES' and c['notifications']['feishu_enabled'] and c['alert_routes']['fault'] in ('inherit','feishu','both')),'bot_connection':control.get('worker'),'phone':pbx}

def read_report(config_path,c,control=None,db_path=None):
    path=Path(db_path or os.getenv('EM_DB','/var/lib/ethmonitor-v3/state.sqlite3')).resolve();snap={'health':[],'prices':[],'charts':[],'available':False}
    if path.is_file():
        d=None
        try:
            d=sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=5);d.row_factory=sqlite3.Row;d.execute('BEGIN')
            snap={'health':[dict(x) for x in d.execute('SELECT * FROM health')],'prices':[dict(x) for x in d.execute('SELECT * FROM prices')],'charts':[dict(x) for x in d.execute('SELECT symbol,period,updated FROM market_cache')],'available':True}
            try:snap['calls']=[dict(x) for x in d.execute('SELECT c.id,c.status,c.updated,n.voice_key FROM calls c LEFT JOIN call_narrations n ON n.call_id=c.id ORDER BY c.created DESC LIMIT 1')]
            except sqlite3.Error:snap['calls']=[]
        except sqlite3.Error:pass
        finally:
            if d:d.close()
    try:
        raw=json.loads(Path(os.getenv('EM_PBX_STATUS_PATH','/var/lib/ethmonitor-v3/pbx-status.json')).read_text());snap['pbx']={k:raw.get(k) for k in ('probe_ok','online','updated','endpoint')}
    except (OSError,ValueError):pass
    return build_report(snap,c,control)

def render_report(r,mode='status'):
    title={'status':'实时运行状态','faults':'当前异常','voice':'电话状态','feishu':'飞书接入状态','alerts':'提醒开关状态'}.get(mode,'运行状态')
    lines=['【ETHMonitor · '+title+'】','核对时间：'+r['as_of_text']+'（北京时间）']
    if not r['available']:lines.append('运行状态库暂不可读，不能据此判断服务正常。')
    rows=r['anomalies'] if mode!='voice' else [x for x in r['components'] if x['category']=='voice']
    if mode in ('status','faults','voice'):
        if not rows:lines.append('当前未发现已记录的组件异常。')
        for x in rows[:12]:
            lines+= [('正常：' if x['state']=='ok' else '待检查：' if x['state']=='unknown' else '异常：')+x['label']]
            if x['state']!='ok':lines+=['原因：'+x['reason'],'建议：'+x['suggestion'],'对应电话告警：'+x.get('phone_alert_type','尚未分类')]
        if mode=='status':
            for x in r['data'][:6]:lines.append(x['label']+'：'+str(x['age_seconds'])+' 秒前更新')
    if mode in ('status','feishu','alerts','faults'):
        lines.append('飞书故障推送条件：'+('已具备' if r['feishu_alert_ready'] else '尚未全部具备'))
        lines.extend(r['notes'])
    lines.append('详细诊断：'+PANEL)
    from .phone_message import report_footer,fit_message
    return fit_message('\n'.join(lines)+report_footer(r))
