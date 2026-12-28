"""Allowlisted prerecorded Chinese narration. No network TTS or arbitrary filenames."""
import json,re
from decimal import Decimal,InvalidOperation,ROUND_HALF_UP
from functools import lru_cache
from pathlib import Path
from .health_report import describe

BANK_PREFIX='custom/em-alerts-v1/'
SOUND_ROOT=Path('/var/lib/ethmonitor-asterisk/sounds/custom/em-alerts-v1')
MANIFEST=Path(__file__).resolve().parent.parent/'recordings/alerts-v1/manifest.json'
@lru_cache(maxsize=1)
def catalog():
    data=json.loads(MANIFEST.read_text());assert data['version']=='em-alerts-v1'
    clips=data['clips']
    if not isinstance(clips,dict) or not clips:raise ValueError('Invalid voice catalog')
    for key,row in clips.items():
        if not re.fullmatch(r'[a-z0-9_]{1,48}',key) or row['file']!=key+'.wav' or not 0<row['seconds']<120:raise ValueError('Invalid voice entry')
    return clips

def component_from_text(text):
    match=re.search(r'(?:组件标识：|ETHMonitor\s+)((?:freshness:)?(?:price:(?:ETHUSDT|BTCUSDT)|(?:ETHUSDT|BTCUSDT):(?:5m|30m)|worker:(?:sample|price|feishu|voip|watchdog)|sip:1001))',text)
    if match:return match.group(1)
    names=['sip:1001']+['worker:'+x for x in ('sample','price','feishu','voip','watchdog')]+['price:'+x for x in ('ETHUSDT','BTCUSDT')]+[x+':'+p for x in ('ETHUSDT','BTCUSDT') for p in ('5m','30m')]
    for name in names:
        if '\n项目：'+describe(name)['label']+'\n' in '\n'+text.replace('\r\n','\n')+'\n':
            stale=any(x in line for line in text.splitlines() if line.startswith('状态：') for x in ('未更新','没有更新','超过'))
            return ('freshness:' if stale else '')+name
    return None

def fault_voice_key(component,recovered=False):
    if not component:return 'system_recovered' if recovered else 'system_failed'
    stale=component.startswith('freshness:');base=component.removeprefix('freshness:')
    if base.startswith('sip:'):return 'sip_recovered' if recovered else 'sip_failed'
    if base.startswith('worker:'):
        role=base.split(':',1)[1]
        if role not in ('sample','price','feishu','voip','watchdog'):return 'system_recovered' if recovered else 'system_failed'
        return 'worker_'+role+('_recovered' if recovered else '_failed')
    if base.startswith('price:'):
        coin={'ETHUSDT':'eth','BTCUSDT':'btc'}.get(base.split(':',1)[1])
        if coin:return coin+'_price_'+('recovered' if recovered else 'stale' if stale else 'failed')
    if re.fullmatch(r'(ETHUSDT|BTCUSDT):(5m|30m)',base):
        sym,period=base.split(':');coin={'ETHUSDT':'eth','BTCUSDT':'btc'}[sym]
        return coin+'_'+period+'_market_'+('recovered' if recovered else 'stale' if stale else 'failed')
    return 'system_recovered' if recovered else 'system_failed'

def main_key(event):
    kind=str(event.get('kind',''));side=str(event.get('direction',''));coin={'ETHUSDT':'eth','BTCUSDT':'btc'}.get(event.get('symbol'));period=event.get('period')
    up=side in ('ABOVE','up');down=side in ('BELOW','down')
    if kind=='fault':return fault_voice_key(component_from_text(str(event.get('text',''))),side=='RECOVERED')
    if not coin or period not in ('5m','30m'):return 'generic_alert'
    prefix=coin+'_'+period+'_'
    if kind=='ema9' and (up or down):return prefix+('ema_above' if up else 'ema_below')
    if kind=='range_breakout' and (up or down):return prefix+('range_up' if up else 'range_down')
    if kind=='range_seed':return prefix+'range_seed'
    if kind.startswith('point:') and (up or down):return prefix+('point_up' if up else 'point_down')
    if kind.startswith('pattern:') and side in ('bullish_engulfing','bearish_engulfing'):return prefix+('pattern_bullish' if side=='bullish_engulfing' else 'pattern_bearish')
    return 'generic_alert'

def target_keys(text):
    # Read the event's persisted target, never a subsequently edited rule.
    found=re.search(r'^目标\s+([0-9][0-9eE+.\-]{0,40})(?:\s|$)',text,re.M)
    if not found:return []
    try:
        value=Decimal(found.group(1))
        if not value.is_finite() or value<=0 or value>Decimal('1000000000'):return []
        value=value.quantize(Decimal('.000001'),rounding=ROUND_HALF_UP)
        fixed=format(value,'f').rstrip('0').rstrip('.') if '.' in format(value,'f') else format(value,'f')
        if len(fixed)>20:return []
        return ['target_price']+['n_dot' if x=='.' else 'n_'+x for x in fixed]+['price_unit']
    except (InvalidOperation,ValueError):return []

def audio_for_keys(keys):
    if not keys or len(keys)>32 or any(k not in catalog() for k in keys):raise ValueError('Invalid voice sequence')
    return '&'.join(BANK_PREFIX+k for k in keys)

def validate_audio(audio):
    if audio=='custom/ethmonitor':return
    parts=audio.split('&')
    if not parts or len(parts)>32 or any(not p.startswith(BANK_PREFIX) or p[len(BANK_PREFIX):] not in catalog() for p in parts):raise ValueError('Unsafe voice path')

def plan(event,settings):
    clips=catalog();key=main_key(event)
    if key not in clips:key='generic_alert'
    keys=[key]
    if '_point_' in key:keys+=target_keys(str(event.get('text','')))+['point_tail']
    duration=lambda seq:sum(clips[k]['seconds'] for k in seq)
    budget=max(0,settings['max_call_seconds']-2);reason='event_type'
    if duration(keys)>budget:
        keys=[key]+(['point_tail'] if '_point_' in key else []);reason='numeric_price_omitted_for_duration'
    if duration(keys)>budget:key='short_alert';keys=[key];reason='call_duration_limit'
    return {'voice_key':key,'keys':keys,'audio':audio_for_keys(keys),'text':''.join(clips[k]['text'] for k in keys),'seconds':round(duration(keys),4),'reason':reason}

def ensure_files(narration):
    for key in narration['keys']:
        p=SOUND_ROOT/(key+'.wav')
        if p.is_symlink() or not p.is_file() or p.stat().st_size<44:raise ValueError('Voice asset unavailable')

def public_catalog():
    clips=catalog();return {'version':'em-alerts-v1','count':len(clips),'ready':all((SOUND_ROOT/(k+'.wav')).is_file() for k in clips),'clips':[{'key':k,'title':v['title'],'text':v['text'],'seconds':v['seconds']} for k,v in clips.items() if v.get('preview')],'real_call_started':False}

def audio_file(key):
    if key not in catalog():raise ValueError('Unknown voice')
    p=SOUND_ROOT/(key+'.wav')
    if p.is_symlink() or not p.is_file():raise ValueError('Voice unavailable')
    return p
