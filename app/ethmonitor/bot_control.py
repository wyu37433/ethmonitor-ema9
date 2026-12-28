"""Feishu owner pairing and confirmed commands. No shell commands from messages."""
import copy,hashlib,hmac,json,os,re,secrets,sqlite3,time
from pathlib import Path
from contextlib import contextmanager
from .config import load,save,validate
from .config_lock import config_lock

ROUTES={'文字':'feishu','电话':'voip','两者':'both','关闭':'none','继承':'inherit'}
HELP='发送“菜单”打开卡片。\n命令：\n查看状态 / 查看异常 / 查看电话状态 / 查看飞书状态 / 查看提醒\n查看点位 / 查看免打扰 / 查看通知\n添加点位 ETHUSDT 5m 2500 向上 文字\n添加免打扰 ETHUSDT 5m 2400 2450\n删除点位 规则ID / 删除免打扰 规则ID\n通知方式 文字（或 电话 / 两者 / 关闭）\n异常提醒 两者\n消息连发 5 2\n启用点位/停用点位 规则ID；启用免打扰/停用免打扰 规则ID\n区间策略 3 收盘 扩展（或 影线 / 重建）；查看策略\n点位通知 规则ID 电话；通知方式 电话 全部点位\n取消 确认码\n所有修改先预览，再发送“确认 确认码”。不会开启服务器通知总门禁。'
def card_event_seconds(value):
    # CLI schema says milliseconds; actual Feishu callbacks also use microseconds.
    if not isinstance(value,str) or not re.fullmatch(r'[0-9]{13}|[0-9]{16}',value):raise ValueError('invalid_card_timestamp')
    return int(value)/(1000000 if len(value)==16 else 1000)

def revision(c):return hashlib.sha256(json.dumps(c,sort_keys=True).encode()).hexdigest()
def control_root_name():
    # One feishu-control process per bot. Name is validated so it always stays beside the config.
    name=os.getenv('EM_FEISHU_CONTROL_ROOT','').strip() or 'feishu-onboarding'
    if not re.fullmatch(r'feishu-onboarding(-[a-z0-9]{1,16})?',name):raise ValueError('invalid_control_root')
    return name
def root_for(config):return Path(config).resolve().parent/control_root_name()
def scoped_symbols(c):
    # EM_FEISHU_SYMBOLS limits which markets this bot may view or edit rules for; unset = all.
    raw=os.getenv('EM_FEISHU_SYMBOLS','').strip()
    if not raw:return list(c['symbols'])
    allowed=[s for s in c['symbols'] if s in raw.replace(',',' ').split()]
    if not allowed:raise ValueError('no_scoped_symbols')
    return allowed
def in_scope(c,rule):return rule.get('symbol') in scoped_symbols(c)

KNOWN_VERBS={'查看策略','取消','查看状态','查看异常','查看电话状态','查看飞书状态','查看提醒','查看通知','查看点位','查看免打扰','确认','添加点位','添加免打扰','删除点位','删除免打扰','通知方式','异常提醒','启用点位','停用点位','启用免打扰','停用免打扰','点位通知','区间策略','通知配置','消息连发','提醒区间','免打扰区间'}
RANGE_VIEWS={'提醒区间':'alert_range','免打扰区间':'mute_range'}
RANGE_PREFIX={'提醒区间':'ar_','免打扰区间':'mr_'}
def range_rules(c,kind,scope):
    """Rules owned by the 提醒区间/免打扰区间 cards for these symbols (one range per symbol, replaced on save)."""
    key='points' if kind=='提醒区间' else 'mute_ranges'
    return [r for r in c[key] if r['id'].startswith(RANGE_PREFIX[kind]) and r['symbol'] in scope]
def describe_range(c,kind,sym):
    rows=range_rules(c,kind,[sym])
    if not rows:return '未设置'
    lo=min(r['price'] if kind=='提醒区间' else r['lower'] for r in rows);hi=max(r['price'] if kind=='提醒区间' else r['upper'] for r in rows)
    return f'{lo:g} – {hi:g}'
SYM_RE=re.compile(r'(?<![A-Za-z])(ETH|BTC)(?:USDT)?(?![A-Za-z])',re.I)
PER_RE=re.compile(r'(?<![0-9.])(\d{1,3})\s*(?:m|分钟|分)(?![A-Za-z])',re.I)
NUM_RE=re.compile(r'(?<![0-9.])\d{1,9}(?:\.\d{1,8})?(?![0-9.])')
MUTE_WORDS=('免打扰','不提醒','不用提醒','别提醒','不要提醒','静音')
POINT_WORDS=('提醒','点位','通知我','叫我')
QUICK_HELP='最常用（直接发一句话）：\n· 到价提醒：提醒 2500\n· 区间不提醒：2400-2450 不提醒\n· 查看或删除：发“菜单”，点按钮操作\n每次设置后要点“确认保存”（或回复 确认+确认码）才生效。\n\n'
def shorthand(parts,c,scope):
    """Plain-language point / mute commands -> canonical parts, or a str reply asking for clarification."""
    text=' '.join(parts);mute=any(w in text for w in MUTE_WORDS);point=not mute and any(w in text for w in POINT_WORDS)
    if not (mute or point):return None
    syms={m.upper()+'USDT' for m in SYM_RE.findall(text)};per=PER_RE.search(text)
    nums=NUM_RE.findall(SYM_RE.sub(' ',PER_RE.sub(' ',text)))
    if len(syms)>1:return '一次只能设置一个币种，请分开发送。'
    sym=next(iter(syms)) if syms else (scope[0] if len(scope)==1 else None)
    if sym is None:return '请写上币种，例如：提醒 ETH 2500，或 ETH 2400-2450 不提醒。'
    if sym not in scope:return '这个机器人只管理 '+'、'.join(scope)+'；'+sym+' 请到对应的机器人里设置。'
    period=per.group(1)+'m' if per else None
    if period and period not in c['periods']:return '只支持 '+'、'.join(c['periods'])+' 周期。'
    if point:
        if len(nums)!=1:return '没看懂要提醒的价格。例如：提醒 2500'
        return ['添加点位',sym,period or '5m',nums[0],'双向','继承']
    if len(nums)!=2:return '没看懂免打扰的价格区间。例如：2400-2450 不提醒'
    lo,hi=sorted(nums,key=float)
    if float(lo)==float(hi):return '免打扰区间的两个价格不能相同。例如：2400-2450 不提醒'
    return ['添加免打扰',sym,period or '全部',lo,hi]
def cli_home(config):
    root=root_for(config)
    try:
        home=Path((root/'active-home').read_text().strip()).resolve()
        if home.parent!=root.resolve() or not home.name.startswith('attempt-') or not home.is_dir():return None
        return home
    except OSError:return None
def cli_env(home):
    return {'PATH':'/usr/bin:/bin','HOME':str(home),'XDG_CONFIG_HOME':str(home/'config'),'XDG_CACHE_HOME':str(home/'cache'),'LARKSUITE_CLI_NO_UPDATE_NOTIFIER':'1','LARKSUITE_CLI_NO_SKILLS_NOTIFIER':'1'}

class Control:
    def __init__(self,config_path):
        self.config=Path(config_path);self.root=root_for(config_path);self.root.mkdir(mode=0o700,exist_ok=True);self.root.chmod(0o700)
        self.path=self.root/'control.sqlite3'
        fd=os.open(self.path,os.O_CREAT|os.O_RDWR,0o600);os.close(fd);self.path.chmod(0o600)
        with self.db() as d:
            d.executescript('CREATE TABLE IF NOT EXISTS settings (id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER NOT NULL DEFAULT 0, chat_id TEXT NOT NULL DEFAULT "", pairing_hash TEXT NOT NULL DEFAULT "", pairing_until REAL NOT NULL DEFAULT 0); INSERT OR IGNORE INTO settings(id) VALUES(1); CREATE TABLE IF NOT EXISTS admins (sender TEXT PRIMARY KEY); CREATE TABLE IF NOT EXISTS messages (id TEXT PRIMARY KEY, chat TEXT NOT NULL, reply TEXT NOT NULL, sent INTEGER NOT NULL DEFAULT 0, created REAL NOT NULL); CREATE TABLE IF NOT EXISTS pending (code TEXT PRIMARY KEY, sender TEXT NOT NULL, chat TEXT NOT NULL, base TEXT NOT NULL, target TEXT NOT NULL, summary TEXT NOT NULL, expires REAL NOT NULL); CREATE TABLE IF NOT EXISTS worker (id INTEGER PRIMARY KEY CHECK(id=1), phase TEXT NOT NULL, stamp REAL NOT NULL);')
            d.executescript('CREATE TABLE IF NOT EXISTS card_actions (id TEXT PRIMARY KEY,sender TEXT NOT NULL,chat TEXT NOT NULL,base TEXT NOT NULL,kind TEXT NOT NULL,data TEXT NOT NULL,expires REAL NOT NULL,used INTEGER NOT NULL DEFAULT 0); CREATE TABLE IF NOT EXISTS card_outbox (id TEXT PRIMARY KEY,target TEXT NOT NULL,card TEXT NOT NULL); CREATE TABLE IF NOT EXISTS control_audit (id INTEGER PRIMARY KEY,stamp REAL NOT NULL,sender TEXT NOT NULL,chat TEXT NOT NULL,action TEXT NOT NULL,summary TEXT NOT NULL); CREATE TABLE IF NOT EXISTS listener_health (name TEXT PRIMARY KEY,phase TEXT NOT NULL,stamp REAL NOT NULL);')
    @contextmanager
    def db(self):
        d=sqlite3.connect(self.path,timeout=10);d.row_factory=sqlite3.Row
        try:
            with d:yield d
        finally:d.close()
    def status(self):
        with self.db() as d:
            s=dict(d.execute('SELECT enabled,chat_id,pairing_until FROM settings WHERE id=1').fetchone());s['enabled']=bool(s['enabled']);s['admins']=[r[0] for r in d.execute('SELECT sender FROM admins ORDER BY sender')];w=d.execute('SELECT phase,stamp FROM worker WHERE id=1').fetchone();s['worker']=dict(w) if w else None
        with self.db() as d:s['listeners']=[dict(r) for r in d.execute('SELECT name,phase,stamp FROM listener_health ORDER BY name')]
        s['app_configured']=cli_home(self.config) is not None;s['pairing_active']=s.pop('pairing_until')>time.time();s['master_gate']=os.getenv('EM_LIVE_NOTIFICATIONS','NO');return s
    def settings(self,enabled,chat_id):
        if type(enabled) is not bool or not isinstance(chat_id,str) or (chat_id and not re.fullmatch(r'oc_[A-Za-z0-9_-]{1,100}',chat_id)):raise ValueError('invalid_control_settings')
        if enabled and cli_home(self.config) is None:raise ValueError('create_app_first')
        with self.db() as d:d.execute('UPDATE settings SET enabled=?,chat_id=? WHERE id=1',(int(enabled),chat_id))
        return self.status()
    def pairing(self):
        if cli_home(self.config) is None:raise ValueError('create_app_first')
        code=secrets.token_hex(6).upper();until=time.time()+600
        with self.db() as d:
            d.execute('UPDATE settings SET pairing_hash=?,pairing_until=? WHERE id=1',(hashlib.sha256(code.encode()).hexdigest(),until))
        return {'pairing_code':code,'expires_at':until,'instruction':'在飞书私聊机器人发送：绑定 '+code}
    def heartbeat(self,phase):
        with self.db() as d:d.execute('INSERT OR REPLACE INTO worker VALUES(1,?,?)',(phase,time.time()))
    def listener_heartbeat(self,name,phase):
        with self.db() as d:d.execute('INSERT OR REPLACE INTO listener_health VALUES(?,?,?)',(name,phase,time.time()))
    def private_recipient_allowed(self,sender,chat,chat_type=None):
        required=self.root/'owner-scope-required'
        path=self.root/'owner-chat.json'
        if not required.exists() and not path.exists():return True
        try:
            scope=json.loads(path.read_text());home=cli_home(self.config)
            if home is None:return False
            receipt=json.loads((home/'creation-receipt.json').read_text())
            return (scope['app_id']==receipt['app_id'] and
                    scope['owner_open_id']==receipt['owner_open_id']==sender and
                    scope['chat_type']=='p2p' and scope['chat_id']==chat and
                    (chat_type is None or chat_type=='p2p'))
        except (OSError,ValueError,KeyError,TypeError):return False
    def handle(self,event):
        if not isinstance(event,dict):return None
        mid=event.get('message_id','');sender=event.get('sender_id','');chat=event.get('chat_id','')
        if not all(isinstance(x,str) for x in (mid,sender,chat)) or not re.fullmatch(r'om_[A-Za-z0-9_-]{1,120}',mid) or not re.fullmatch(r'ou_[A-Za-z0-9_-]{1,120}',sender) or not re.fullmatch(r'oc_[A-Za-z0-9_-]{1,120}',chat):return None
        if event.get('sender_type')!='user' or event.get('message_type')!='text':return None
        if not self.private_recipient_allowed(sender,chat,event.get('chat_type','')):return None
        try:
            stamp=float(event['create_time'])/1000
            if not 0<=time.time()-stamp<=300:return None
        except (ValueError,TypeError,KeyError):return None
        text=event.get('content','')
        if not isinstance(text,str) or len(text)>1000:return None
        # CLI emits human-readable content, not a raw event body.
        text=re.sub(r'@_user_\d+','',text).strip();parts=text.split()
        with config_lock(self.config),self.db() as d:
            d.execute('BEGIN IMMEDIATE');s=d.execute('SELECT * FROM settings WHERE id=1').fetchone()
            if not s['enabled']:return None
            old=d.execute('SELECT reply FROM messages WHERE id=?',(mid,)).fetchone()
            if old:return old['reply']
            admin=d.execute('SELECT 1 FROM admins WHERE sender=?',(sender,)).fetchone()
            if not admin:
                if len(parts)==2 and parts[0]=='绑定' and event.get('chat_type')=='p2p' and s['pairing_until']>time.time() and hmac.compare_digest(hashlib.sha256(parts[1].encode()).hexdigest(),s['pairing_hash']):
                    d.execute('INSERT INTO admins VALUES(?)',(sender,));d.execute('UPDATE settings SET pairing_hash="",pairing_until=0 WHERE id=1');reply='管理员绑定成功。发送“帮助”查看命令；正式告警仍受服务器总门禁控制。'
                else:return None
            elif s['chat_id'] and chat!=s['chat_id'] and event.get('chat_type')!='p2p':return None
            else:
                try:reply=self.command(d,sender,chat,parts,mid)
                except (ValueError,KeyError,TypeError,OverflowError):reply='命令参数无效，未修改配置。发送“帮助”查看格式。'
            from .phone_message import with_query_footer
            reply=with_query_footer(reply,self.config,self.status())
            d.execute('INSERT INTO messages VALUES(?,?,?,?,?)',(mid,chat,reply,0,time.time()))
            form_view=RANGE_VIEWS.get(parts[0]) if len(parts)==1 else None
            if admin and (parts in (['菜单'],['打开菜单']) or form_view or reply.startswith('待确认：')):
                self.queue_card(d,mid,mid,sender,chat,'' if form_view else reply,view='home' if parts in (['菜单'],['打开菜单']) else form_view or 'result')
            return reply
    def command(self,d,sender,chat,parts,mid):
        c=load(self.config);verb=parts[0] if parts else ''
        scope=scoped_symbols(c);help_text=QUICK_HELP+HELP
        if len(scope)<len(c['symbols']):help_text='本机器人只管理 '+'、'.join(scope)+' 的点位和免打扰；通知方式、连发和区间策略为全局设置，对所有币种生效。\n'+QUICK_HELP+HELP.replace('ETHUSDT',scope[0])
        if not parts or verb in ('帮助','菜单','打开菜单'):return help_text
        if verb not in KNOWN_VERBS:
            quick=shorthand(parts,c,scope)
            if isinstance(quick,str):return quick
            if quick:parts=quick;verb=parts[0]
        if parts==['查看策略']:return json.dumps(c['strategy'],ensure_ascii=False)+'\n只处理已收盘K线，严格越界；策略变更后重新累计区间。'
        if len(parts)==2 and verb=='取消':
            d.execute('DELETE FROM pending WHERE code=? AND sender=? AND chat=?',(parts[1],sender,chat));return '已取消该待确认操作。'
        health_commands={'查看状态':'status','查看异常':'faults','查看电话状态':'voice','查看飞书状态':'feishu','查看提醒':'alerts'}
        if len(parts)==1 and verb in health_commands:
            from .health_report import read_report,render_report
            try:return render_report(read_report(self.config,c,self.status()),health_commands[verb])
            except (OSError,sqlite3.Error,ValueError,TypeError,KeyError):return '暂时无法读取运行状态，请稍后点击“运行状态”重试。你的点位和提醒设置没有改变。'
        if parts==['查看通知']:return json.dumps({'notifications':c['notifications'],'alert_routes':c['alert_routes']},ensure_ascii=False)
        if parts in (['查看点位'],['查看免打扰']):
            rows=[r for r in c['points' if verb=='查看点位' else 'mute_ranges'] if in_scope(c,r)]
            if verb=='查看点位':
                from .phone_message import point_type_labels
                rows=[dict(row,电话告警类型=point_type_labels(row)) for row in rows]
            return json.dumps(rows,ensure_ascii=False) if rows else '尚未设置规则。'
        if len(parts)==2 and verb=='确认':
            row=d.execute('SELECT * FROM pending WHERE code=? AND sender=? AND chat=?',(parts[1],sender,chat)).fetchone()
            if not row or row['expires']<time.time():return '确认码不存在或已过期，请重新发送设置命令。'
            target=json.loads(row['target']);current=revision(c)
            if current not in (row['base'],revision(target)):return '配置已被 Web 面板或其他指令修改，本次未保存。请重新发送设置命令。'
            if current!=revision(target):save(self.config,target)
            d.execute('INSERT INTO control_audit(stamp,sender,chat,action,summary) VALUES(?,?,?,?,?)',(time.time(),sender,chat,'config_saved',row['summary']))
            d.execute('DELETE FROM pending WHERE code=?',(parts[1],));return '已保存并生效：'+row['summary']+'\n服务器通知总门禁未改变；门禁关闭时只记录、不发送正式告警。'
        updated=copy.deepcopy(c);rid='fs_'+hashlib.sha256(mid.encode()).hexdigest()[:16];summary=''
        if verb in RANGE_VIEWS:
            args=parts[1:]
            if len(args)==3:sym=args.pop(0).upper();sym=sym if sym.endswith('USDT') else sym+'USDT'
            elif len(scope)==1:sym=scope[0]
            else:return '请写上币种，例如：'+verb+' ETH 2400 2500'
            if sym not in scope:return '这个机器人只管理 '+'、'.join(scope)+'；'+sym+' 请到对应的机器人里设置。'
            if not args:return '请在卡片里填写下限和上限后提交。当前'+verb+'：'+describe_range(c,verb,sym)
            if len(args)!=2:return '格式：'+verb+' 下限 上限，例如：'+verb+' 2400 2500'
            lo,hi=float(args[0]),float(args[1])
            if not (lo>0 and hi>0):raise ValueError('price')
            if lo>=hi:return '下限必须小于上限，未修改配置。请重新填写。'
            old=range_rules(c,verb,[sym]);old_ids={r['id'] for r in old};base=rid.replace('fs_',RANGE_PREFIX[verb],1)
            if verb=='提醒区间':
                updated['points']=[r for r in updated['points'] if r['id'] not in old_ids]
                updated['points']+=[{'id':base+'_dn','symbol':sym,'period':'5m','enabled':True,'price':lo,'direction':'down','once':True,'cooldown_seconds':60,'notify':'inherit'},
                                    {'id':base+'_up','symbol':sym,'period':'5m','enabled':True,'price':hi,'direction':'up','once':True,'cooldown_seconds':60,'notify':'inherit'}]
                updated['point_policy']['mode']='realtime'
                summary=f"{sym} 提醒区间 {lo:g} – {hi:g}：涨破 {hi:g} 提醒一次，跌破 {lo:g} 提醒一次"
            else:
                updated['mute_ranges']=[r for r in updated['mute_ranges'] if r['id'] not in old_ids]
                updated['mute_ranges']+=[{'id':base+'_'+per,'symbol':sym,'period':per,'enabled':True,'lower':lo,'upper':hi} for per in c['periods']]
                summary=f"{sym} 免打扰区间 {lo:g} – {hi:g}：价格在区间内时 {'、'.join(c['periods'])} 都不提醒"
            summary+='；替换原来的 '+describe_range(c,verb,sym) if old else '（新设置）'
        elif verb=='添加免打扰' and len(parts)==5 and parts[2]=='全部':
            if parts[1] not in scope:raise ValueError('market')
            lo,hi=float(parts[3]),float(parts[4])
            for per in c['periods']:updated['mute_ranges'].append({'id':rid+'_'+per,'symbol':parts[1],'period':per,'enabled':True,'lower':lo,'upper':hi})
            summary=f"免打扰 {parts[1]} 所有周期（{'、'.join(c['periods'])}）[{parts[3]}, {parts[4]}]：价格在这个区间内不提醒（ID {rid}_*）"
        elif verb in ('添加点位','添加免打扰'):
            args=parts[1:]
            if len(args)>1 and args[1] not in ('5m','30m'):args.insert(1,'5m')
            if len(args)<2 or args[0] not in scope or args[1] not in c['periods']:raise ValueError('market')
            rule={'id':rid,'symbol':args[0],'period':args[1],'enabled':True}
            if verb=='添加点位' and len(args)==5:
                rule.update(price=float(args[2]),direction={'向上':'up','向下':'down','双向':'both'}[args[3]],once=True,cooldown_seconds=60,notify=ROUTES[args[4]]);updated['points'].append(rule);updated['point_policy']['mode']='realtime';summary=f"点位 {args[0]} {args[1]} {args[2]} {args[3]} / {args[4]} / 单次（ID {rid}）"
            elif verb=='添加免打扰' and len(args)==4:
                rule.update(lower=float(args[2]),upper=float(args[3]));updated['mute_ranges'].append(rule);summary=f"免打扰 {args[0]} {args[1]} [{args[2]}, {args[3]}]（ID {rid}）"
            else:raise ValueError('arguments')
        elif verb in ('删除点位','删除免打扰') and len(parts)==2:
            k='points' if verb=='删除点位' else 'mute_ranges'
            if not any(x['id']==parts[1] and in_scope(c,x) for x in c[k]):raise ValueError('missing_rule')
            updated[k]=[x for x in c[k] if x['id']!=parts[1]]
            if len(updated[k])==len(c[k]):raise ValueError('missing_rule')
            selected=next(x for x in c[k] if x['id']==parts[1])
            detail=str(selected['price'])+' USDT' if k=='points' else '['+str(selected['lower'])+', '+str(selected['upper'])+'] USDT'
            summary=verb+' '+selected['symbol']+' '+selected['period']+' '+detail+'（ID '+parts[1]+'）；仅删除此规则，历史事件保留'
        elif verb in ('通知方式','异常提醒') and len(parts) in (2,3):
            route=ROUTES[parts[1]]
            if route=='inherit' or (len(parts)==3 and (verb!='通知方式' or parts[2]!='全部点位')):raise ValueError('route')
            if len(parts)==3:
                for rule in updated['points']:
                    if in_scope(c,rule):rule['notify']=route
            if verb=='通知方式':
                for k in ('signal','point'):updated['alert_routes'][k]=route
            else:updated['alert_routes']['fault']=route
            # Explicit command prepares channel switches; process master gate remains separate.
            if route in ('feishu','both'):updated['notifications']['feishu_enabled']=True
            if route in ('voip','both'):updated['notifications']['voip_enabled']=True
            summary=verb+' '+parts[1]+('；覆盖全部已有点位通道' if len(parts)==3 else '；保留已有点位单独通道' if verb=='通知方式' else '')
        elif verb in ('启用点位','停用点位','启用免打扰','停用免打扰') and len(parts)==2:
            rows=updated['points' if verb.endswith('点位') else 'mute_ranges'];rule=next((r for r in rows if r['id']==parts[1] and in_scope(c,r)),None)
            if rule is None:raise ValueError('missing_rule')
            rule['enabled']=verb.startswith('启用');summary=verb+' '+parts[1]+'；启用不会主动重置已触发的单次点位，重新布防请删除后新建'
        elif verb=='点位通知' and len(parts)==3:
            rule=next((r for r in updated['points'] if r['id']==parts[1] and in_scope(c,r)),None)
            if rule is None:raise ValueError('missing_rule')
            rule['notify']=ROUTES[parts[2]];summary='点位 '+parts[1]+' 通道 '+parts[2]+'；通道总开关另由通知方式控制'
        elif verb=='区间策略' and len(parts)==4:
            updated['strategy']={'mode':'range','seed_signals':int(parts[1]),'breakout_basis':{'收盘':'close','影线':'wick'}[parts[2]],'reset_policy':{'扩展':'expand','重建':'restart'}[parts[3]]}
            summary='区间策略 '+parts[1]+' 次方向变化信号 / '+parts[2]+' / '+parts[3]+'；只处理已收盘K线、严格越界；参数变更将重新累计区间'
        elif verb=='通知配置' and len(parts)==6:
            route=ROUTES[parts[1]];fault=ROUTES[parts[3]]
            if parts[2] not in ('默认','全部点位') or 'inherit' in (route,fault):raise ValueError('route')
            updated['alert_routes'].update(signal=route,point=route,fault=fault)
            if parts[2]=='全部点位':
                for r in updated['points']:
                    if in_scope(c,r):r['notify']=route
            for name in ('feishu','voip'):
                if name in (route,fault) or 'both' in (route,fault):updated['notifications'][name+'_enabled']=True
            updated['notifications'].update(repeat=int(parts[4]),interval_seconds=float(parts[5]))
            summary='通知 '+parts[1]+' / '+parts[2]+'；故障 '+parts[3]+'；'+parts[4]+'条、最小间隔'+parts[5]+'秒；'+('覆盖全部点位通道' if parts[2]=='全部点位' else '保留已有点位单独通道')
        elif verb=='消息连发' and len(parts)==3:
            updated['notifications'].update(repeat=int(parts[1]),interval_seconds=float(parts[2]));summary='文字连发 '+parts[1]+' 条，最小间隔 '+parts[2]+' 秒'
        else:return HELP
        old_points={r['id']:r for r in c['points']}
        if any(r['id'] in old_points and r.get('notify','inherit')!=old_points[r['id']].get('notify','inherit') for r in updated['points']):summary+='；改变点位通道会使这些点位重新评估触发状态'
        validate(updated);code=secrets.token_hex(4).upper();d.execute('DELETE FROM pending WHERE expires<?',(time.time(),));d.execute('INSERT INTO pending VALUES(?,?,?,?,?,?,?)',(code,sender,chat,revision(c),json.dumps(updated,ensure_ascii=False),summary,time.time()+300))
        return '待确认：'+summary+'\n请在 5 分钟内发送：确认 '+code+'\n确认前不会修改配置。'
    def queue_card(self,d,key,target,sender,chat,text='',view='result',page=0):
        from .bot_cards import render
        match=re.search(r'请在 5 分钟内发送：确认 ([A-F0-9]{8})',text)
        result=render(self,d,sender,chat,view,page,text if view=='result' else '',match[1] if match else None)
        d.execute('INSERT INTO card_outbox VALUES(?,?,?)',(key,target,json.dumps(result,ensure_ascii=False)))
    def record_card_diagnostic(self,event):
        # Metadata only, never persist raw callbacks, update tokens, identifiers or forms.
        if not isinstance(event,dict):return
        sender=event.get('operator_id','');chat=event.get('chat_id','')
        if not (self.root/'owner-scope-required').exists() or not self.private_recipient_allowed(sender,chat):return
        try:
            diag={'at':time.time(),'owner_private_match':True,
                  'type_ok':event.get('type')=='card.action.trigger',
                  'host_ok':event.get('host')=='im_message',
                  'button_tag_ok':event.get('action_tag')=='button'}
            try:
                stamp=float(event['timestamp'])
                diag['timestamp_digits']=len(str(int(stamp)))
                diag['milliseconds_age']=round(time.time()-stamp/1000,3)
                diag['microseconds_age']=round(time.time()-stamp/1000000,3)
            except (ValueError,TypeError,KeyError,OverflowError):diag['invalid_timestamp']=True
            diag['event_id_valid']=bool(re.fullmatch(r'[A-Za-z0-9_-]{1,160}',str(event.get('event_id',''))))
            diag['message_id_valid']=bool(re.fullmatch(r'om_[A-Za-z0-9_-]{1,120}',str(event.get('message_id',''))))
            aid=None;name=event.get('action_name','')
            if isinstance(name,str) and re.fullmatch(r'a_[a-f0-9]{32}',name):aid=name[2:]
            else:
                try:
                    value=json.loads(event.get('action_value','{}'))
                    if isinstance(value,dict) and set(value)=={'action_id'}:aid=value['action_id']
                except (ValueError,TypeError):pass
            diag['action_id_valid']=isinstance(aid,str) and bool(re.fullmatch(r'[a-f0-9]{32}',aid))
            if diag['action_id_valid']:
                with self.db() as d:
                    row=d.execute('SELECT expires,used FROM card_actions WHERE id=? AND sender=? AND chat=?',(aid,sender,chat)).fetchone()
                diag['action_found']=row is not None
                if row:diag['action_expired']=row['expires']<time.time();diag['action_used']=bool(row['used'])
            import tempfile
            fd,path=tempfile.mkstemp(prefix='.card-diag-',dir=self.root)
            try:
                with os.fdopen(fd,'w') as out:json.dump(diag,out,allow_nan=False)
                os.replace(path,self.root/'card-validation.json')
            finally:
                if os.path.exists(path):os.unlink(path)
        except (OSError,ValueError,TypeError,KeyError):pass
    def handle_card(self,event):
        self.record_card_diagnostic(event)
        # Only invoked on the authenticated CLI's card.action.trigger stream. No HTTP entry point.
        if not isinstance(event,dict) or event.get('type')!='card.action.trigger' or event.get('host')!='im_message' or event.get('action_tag')!='button':return None
        try:
            if len(json.dumps(event))>200000:return None
            if not 0<=time.time()-card_event_seconds(event['timestamp'])<=300:return None
            sender=event['operator_id'];chat=event['chat_id'];mid=event['message_id'];eid=event['event_id']
            for value,pattern in ((sender,r'ou_[A-Za-z0-9_-]{1,120}'),(chat,r'oc_[A-Za-z0-9_-]{1,120}'),(mid,r'om_[A-Za-z0-9_-]{1,120}'),(eid,r'[A-Za-z0-9_-]{1,160}')):
                if not isinstance(value,str) or not re.fullmatch(pattern,value):return None
            name=event.get('action_name','')
            if isinstance(name,str) and re.fullmatch(r'a_[a-f0-9]{32}',name):aid=name[2:]
            else:
                value=json.loads(event.get('action_value','{}'))
                if not isinstance(value,dict) or set(value)!={'action_id'}:return None
                aid=value['action_id']
            if not isinstance(aid,str) or not re.fullmatch(r'[a-f0-9]{32}',aid):return None
        except (ValueError,TypeError,KeyError):return None
        if not self.private_recipient_allowed(sender,chat):return None
        key='card_'+hashlib.sha256(eid.encode()).hexdigest()
        with config_lock(self.config),self.db() as d:
            d.execute('BEGIN IMMEDIATE')
            if not d.execute('SELECT enabled FROM settings WHERE id=1').fetchone()[0]:return None
            if not d.execute('SELECT 1 FROM admins WHERE sender=?',(sender,)).fetchone():return None
            row=d.execute('SELECT * FROM card_actions WHERE id=? AND sender=? AND chat=?',(aid,sender,chat)).fetchone()
            if not row:return None
            old=d.execute('SELECT reply FROM messages WHERE id=? AND chat=?',(key,chat)).fetchone()
            if old:return old['reply']
            view='result';page=0
            action_data=json.loads(row['data']);read_only=row['kind']=='command' and action_data.get('parts') in (['查看状态'],['查看异常'],['查看电话状态'])
            if row['expires']<time.time() or (row['used'] and not read_only):reply='此按钮已使用或已过期，请打开最新菜单。未执行新的变更。'
            elif not read_only and row['kind']!='view' and row['base']!=revision(load(self.config)):
                reply='配置已变更，此卡片已过期；请打开最新菜单重新操作。'
            else:
                data=json.loads(row['data']);d.execute('UPDATE card_actions SET used=1 WHERE id=?',(aid,))
                try:
                    if row['kind']=='view':view=data['view'];page=data.get('page',0);reply='已打开最新菜单。'
                    else:
                        if row['kind']=='form':
                            from .bot_cards import form_command
                            parts=form_command(data['form'],json.loads(event.get('form_value','{}')))
                        else:parts=data['parts']
                        reply=self.command(d,sender,chat,parts,key)
                        if parts==['查看状态']:view='status'
                except (ValueError,KeyError,TypeError,OverflowError):reply='参数无效，未修改配置。请打开最新菜单重新填写。'
            from .phone_message import with_query_footer
            if view!='status':reply=with_query_footer(reply,self.config,self.status())
            d.execute('INSERT INTO messages VALUES(?,?,?,?,?)',(key,chat,reply,0,time.time()))
            self.queue_card(d,key,mid,sender,chat,reply,view,page)
            return reply
    def pending_replies(self):
        with self.db() as d:return [dict(r) for r in d.execute('SELECT m.id,m.reply,o.target,o.card FROM messages m LEFT JOIN card_outbox o ON o.id=m.id WHERE m.sent=0 AND m.created>? ORDER BY m.created LIMIT 10',(time.time()-300,))]
    def replied(self,mid):
        with self.db() as d:d.execute('UPDATE messages SET sent=1 WHERE id=?',(mid,))
