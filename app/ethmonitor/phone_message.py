"""Phone classification on Feishu reports; classification is never a call receipt."""
import os,sqlite3,time
from pathlib import Path
from .config import load
from .narration import catalog,main_key,plan
from .health_report import clock
from .phone_policy import phone_event_allowed

MARKER='\n\n【电话告警信息】\n'
CALL_STATES={'reserved':'已预留通话，尚未确认提交','submitted':'已提交电话服务，尚未确认接听','answered':'已接听，播报完成待回执','completed':'已收到播报完成回执','failed_playback':'未确认完整播报','failed_no_answer_or_error':'未接听或呼叫失败','unknown':'通话结果未确认，不自动重拨'}
def fit_message(text,limit=3500):
    if len(text)<=limit:return text
    note='\n内容较长，完整内容请查看监控面板。'
    if MARKER in text:
        body,footer=text.split(MARKER,1);budget=limit-len(MARKER)-len(footer)-len(note)
        return body[:max(0,budget)]+note+MARKER+footer
    return text[:limit-len(note)]+note

def report_footer(report):
    types=report.get('phone_alert_types',[])
    title='；'.join(types) if types else '无当前故障电话类型（查询或配置回复）'
    gate=report.get('master_gate','NO')
    status='发送总门禁关闭' if gate!='YES' else ('电话通道已启用，是否拨号仍取决于事件路由和规则' if report.get('voip_enabled') else '电话通道关闭')
    lines=['电话告警类型：'+title,'本条性质：查询或配置回复，不新增电话任务','电话发送状态：'+status]
    last=report.get('last_phone_call')
    if last:
        lines.append('最近电话回执：'+CALL_STATES.get(last['status'],'通话状态待核对'))
        key=last.get('voice_key')
        if key in catalog():lines.append('最近通话播报类型：'+catalog()[key]['title'])
        lines.append('最近回执更新时间：'+clock(last['updated'])+'（北京时间）')
    else:lines.append('最近电话回执：暂无自动通话记录')
    lines.append('状态核对时间：'+report.get('as_of_text',clock(time.time()))+'（北京时间）')
    return MARKER+'\n'.join(lines)

def with_query_footer(text,config_path,control=None):
    if MARKER in text:return fit_message(text)
    try:
        from .health_report import read_report
        report=read_report(config_path,load(config_path),control)
        return fit_message(text+report_footer(report))
    except Exception:
        return fit_message(text+MARKER+'电话告警类型：状态暂未读取到，未据此新增告警\n电话状态：本条仅为查询或配置回复，不代表已拨号')

def _call_status(call,delivery,event,config):
    if call:
        return CALL_STATES.get(call['status'],'通话状态待核对')
    if event.get('muted'):return '免打扰区间抑制，未拨号'
    if not phone_event_allowed(event,config):return '该周期仅发消息，不电话提醒（'+str(event.get('period'))+'），未拨号'
    if os.getenv('EM_LIVE_NOTIFICATIONS','NO')!='YES':return '发送总门禁关闭，未拨号'
    if not config['notifications']['voip_enabled']:return '电话通道关闭，未拨号'
    status=delivery['status'] if delivery else None
    return {'suppressed':'该事件电话投递已抑制，未拨号','pending':'排队等待，尚未提交电话服务','inflight':'处理中，尚未确认提交','expired':'电话任务已过期，未拨号','failed':'电话投递失败，通话未确认','unknown':'电话结果未确认，不自动重拨','submitted':'投递标记已提交，缺少接听回执','sent':'投递标记已完成，缺少完整通话回执'}.get(status,'尚未读取到该事件的电话任务，不代表已拨号')

def event_message(text,delivery_id,config_path,db_path=None):
    """Read the actual persisted event and phone receipt; does not send or enqueue."""
    d=None
    try:
        config=load(config_path);path=Path(db_path or os.getenv('EM_DB','/var/lib/ethmonitor-v3/state.sqlite3')).resolve()
        d=sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=5);d.row_factory=sqlite3.Row;d.execute('BEGIN')
        row=d.execute('SELECT e.* FROM events e JOIN deliveries x ON x.event_id=e.id WHERE x.id=?',(delivery_id,)).fetchone()
        if row is None:raise ValueError('Event unavailable')
        event=dict(row);voices=catalog();kind=main_key(event);typ=voices.get(kind,voices['generic_alert'])['title'];selected=plan(event,config['voip'])
        call=d.execute('SELECT c.status,c.updated,n.voice_key FROM calls c JOIN deliveries x ON x.id=c.delivery_id LEFT JOIN call_narrations n ON n.call_id=c.id WHERE x.event_id=? ORDER BY c.created DESC LIMIT 1',(event['id'],)).fetchone()
        telephone=d.execute("SELECT status FROM deliveries WHERE event_id=? AND channel='voip' ORDER BY ordinal LIMIT 1",(event['id'],)).fetchone()
        if call:
            playback=voices[call['voice_key']]['title'] if call['voice_key'] in voices else '旧版通话，未记录语音类型'
            scheme='已记录播报方案：'+playback
        else:scheme='匹配播报方案：'+voices[selected['voice_key']]['title']+'（不代表已拨号）'
        footer=MARKER+'\n'.join(['电话告警类型：'+typ,scheme,'电话拨打状态：'+_call_status(call,telephone,event,config),'电话状态核对：'+clock(time.time())+'（北京时间）'])
        return fit_message(text.split(MARKER,1)[0]+footer)
    except Exception:
        return fit_message(text.split(MARKER,1)[0]+MARKER+'电话告警类型：关联事件或语音类型暂未读取到\n电话拨打状态：尚未确认，不代表已拨号')
    finally:
        if d:d.close()

def point_type_labels(rule):
    try:
        coin={'ETHUSDT':'eth','BTCUSDT':'btc'}[rule['symbol']];prefix=coin+'_'+rule['period']+'_point_';directions=['up','down'] if rule['direction']=='both' else [rule['direction']]
        return [catalog()[prefix+direction]['title'] for direction in directions]
    except (ValueError,KeyError,OSError):return ['电话类型暂未读取到']
