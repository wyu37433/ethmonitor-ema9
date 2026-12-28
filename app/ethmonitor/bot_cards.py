"""Card 2.0 views. Opaque, owner/chat-bound actions are persisted by Control."""
import json,secrets,time
from .config import load
from .bot_control import revision,scoped_symbols,in_scope

def plain(text):return {'tag':'plain_text','content':str(text)}
def note(text):return {'tag':'div','text':plain(text)}
def card(title,elements):
    return {'schema':'2.0','config':{'update_multi':True,'enable_forward':False},'header':{'title':plain(title),'template':'blue'},'body':{'elements':elements}}

def action(d,sender,chat,c,kind,data):
    key=secrets.token_hex(16)
    d.execute('INSERT INTO card_actions VALUES(?,?,?,?,?,?,?,0)',(key,sender,chat,revision(c),kind,json.dumps(data,ensure_ascii=False),time.time()+600))
    return key

def button(d,sender,chat,c,label,kind,data,primary=False):
    key=action(d,sender,chat,c,kind,data)
    return {'tag':'button','text':plain(label),'type':'primary_filled' if primary else 'default','behaviors':[{'type':'callback','value':{'action_id':key}}]}

def field(name,label,options=None,default=None):
    out={'tag':'select_static' if options else 'input','name':name,'required':True}
    if options:
        out.update(placeholder=plain(label),options=[{'text':plain({'5m':'5分钟','30m':'30分钟','ETHUSDT':'以太坊（ETH）','BTCUSDT':'比特币（BTC）','收盘':'等这一根K线结束后再判断','影线':'按这一根K线的最高价和最低价判断','扩展':'突破后扩大原来的区间','重建':'突破后重新建立区间','inherit':'沿用默认设置'}.get(x,x)),'value':x} for x in options])
        if default is not None:out['initial_option']=str(default)
    else:
        out.update(label=plain(label),max_length=64)
        if default is not None:out['default_value']=str(default)
    return out

def render(control,d,sender,chat,view='home',page=0,text='',confirm=None):
    c=load(control.config);els=[]
    def b(label,kind,data,primary=False):return button(d,sender,chat,c,label,kind,data,primary)
    def nav(label,target):return b(label,'view',{'view':target})
    def form(kind,fields):
        key=action(d,sender,chat,c,'form',{'form':kind})
        submit={'tag':'button','name':'a_'+key,'text':plain('下一步：核对设置'),'type':'primary_filled','form_action_type':'submit'}
        return {'tag':'form','name':'settings_form','elements':fields+[submit]}
    if text:els.append(note(text[:6500]))
    if confirm:
        els += [b('确认保存','command',{'parts':['确认',confirm]},True),b('取消变更','command',{'parts':['取消',confirm]})]
    elif view=='home':
        st=c['strategy'];basis='收盘价严格越界' if st['breakout_basis']=='close' else '已收盘K线高低价严格越界'
        els.append(note(f"策略：{'区间' if st['mode']=='range' else '均线'} / {st['seed_signals']} 次方向信号 / {basis}。不是盘中触边提醒。\n正式提醒：{'已开启' if control.status()['master_gate']=='YES' else '已暂停'}。查看和修改设置不会开启正式提醒。\n请点击下方按钮操作，无需输入命令。按钮10分钟内有效；保存或删除前会请你确认。\n也可以直接发一句话：“提醒 2500”设置到价提醒；“2400-2450 不提醒”设置免打扰区间。"))
        for label,parts in [('运行状态',['查看状态']),('故障与恢复',['查看异常']),('电话状态',['查看电话状态'])]:els.append(b(label,'command',{'parts':parts}))
        for label,target in [('提醒区间','alert_range'),('免打扰区间','mute_range'),('新增点位','add_point'),('删除点位','delete_points'),('查看已有点位','points'),('查看免打扰','mute_ranges'),('通知与连发','notifications'),('设置价格区间规则','strategy')]:els.append(nav(label,target))
    elif view=='delete_points':
        rows=[r for r in c['points'] if in_scope(c,r)];page=max(0,min(int(page),max(0,(len(rows)-1)//5)))
        els.append(note('请选择要删除的点位；选择后还需确认，不会立即删除。' if rows else '当前没有可删除的点位，可以先新增点位。'))
        if rows:els.append(note(f'共 {len(rows)} 个点位；第 {page+1} 页。'))
        for r in rows[page*5:page*5+5]:
            direction={'up':'向上','down':'向下','both':'双向'}[r['direction']]
            els.append(note(f"{r['symbol']} / {r['period']} / {r['price']} USDT / {direction} / {'启用' if r['enabled'] else '停用'}\nID：{r['id']}"))
            els.append(b('选择删除 '+r['symbol']+' '+str(r['price']),'command',{'parts':['删除点位',r['id']]}))
        if page:els.append(b('上一页','view',{'view':view,'page':page-1}))
        if (page+1)*5<len(rows):els.append(b('下一页','view',{'view':view,'page':page+1}))
        els.append(nav('新增点位','add_point'))
    elif view in ('points','mute_ranges'):
        rows=[r for r in c[view] if in_scope(c,r)];page=max(0,min(int(page),max(0,(len(rows)-1)//5)));els.append(note(f"共 {len(rows)} 条；第 {page+1} 页。点位默认为单次触达，通知方式按每条规则显示。"))
        els.append(nav('新增点位' if view=='points' else '新增免打扰', 'add_point' if view=='points' else 'add_mute'))
        noun='点位' if view=='points' else '免打扰'
        for r in rows[page*5:page*5+5]:
            desc=(f"目标 {r['price']} / { {'up':'上涨到目标价','down':'下跌到目标价','both':'上涨或下跌到目标价'}[r['direction']]} / 提醒方式 { {'inherit':'沿用默认设置','feishu':'飞书消息','voip':'电话','both':'消息和电话','none':'不提醒'}.get(r.get('notify','inherit'),'沿用默认设置')}" if view=='points' else f"[{r['lower']}, {r['upper']}]")
            els.append(note(f"{r['id']}\n{r['symbol']} {r['period']} / {'启用' if r['enabled'] else '停用'} / {desc}"))
            els.append(b('停用' if r['enabled'] else '启用','command',{'parts':[('停用' if r['enabled'] else '启用')+noun,r['id']]}))
            els.append(b('删除'+noun,'command',{'parts':['删除'+noun,r['id']]}))
            if view=='points':
                for route in ('文字','电话','两者','继承','关闭'):els.append(b('此点位：'+route,'command',{'parts':['点位通知',r['id'],route]}))
        if page:els.append(b('上一页','view',{'view':view,'page':page-1}))
        if (page+1)*5<len(rows):els.append(b('下一页','view',{'view':view,'page':page+1}))
    elif view in ('alert_range','mute_range'):
        from .bot_control import describe_range
        kind='提醒区间' if view=='alert_range' else '免打扰区间';scope=scoped_symbols(c)
        current='\n'.join(f"{s.replace('USDT','')} 当前{kind}：{describe_range(c,kind,s)}" for s in scope)
        rule=('价格涨破上限提醒一次，跌破下限提醒一次。' if view=='alert_range' else '价格在下限和上限之间时，5分钟和30分钟周期都不提醒。')
        els.append(note(current+'\n'+rule+'\n重新设置会替换原来的'+kind+'；提交后还需要点“确认保存”。'))
        fields=([field('symbol','币种',scope)] if len(scope)>1 else [])+[field('lower','下限价格'),field('upper','上限价格')]
        els.append(form(view,fields))
    elif view in ('add_point','add_mute'):
        fields=[field('symbol','币种',scoped_symbols(c)),field('period','周期',c['periods'])]
        if view=='add_point':fields += [field('price','目标价格'),field('direction','触达方向',['向上','向下','双向']),field('notify','提醒方式',['文字','电话','两者','关闭','继承'])]
        else:fields += [field('lower','区间下限'),field('upper','区间上限')]
        els.append(form(view,fields))
    elif view=='notifications':
        n=c['notifications'];els.append(note(f"当前：飞书消息{'开启' if n['feishu_enabled'] else '关闭'} / 电话{'开启' if n['voip_enabled'] else '关闭'} / {n['repeat']}条，最小间隔{n['interval_seconds']}秒。\n默认通知方式不覆盖已有点位的单独通道；选择“全部点位”才会统一覆盖。故障提醒不受价格静默区间抑制。"))
        els.append(form('notifications',[field('route','行情及点位提醒',['文字','电话','两者','关闭']),field('scope','影响范围',['默认','全部点位']),field('fault','故障提醒',['文字','电话','两者','关闭']),field('repeat','消息条数',default=n['repeat']),field('interval','最小间隔秒',default=n['interval_seconds'])]))
    elif view=='strategy':
        st=c['strategy'];basis='等K线结束后，用收盘价判断' if st['breakout_basis']=='close' else '等K线结束后，用最高价和最低价判断';reset='突破后扩大原区间' if st['reset_policy']=='expand' else '突破后重新建立区间';els.append(note(f"当前设置：累计 {st['seed_signals']} 次涨跌方向变化后建立价格区间。\n判断方式：{basis}。\n突破以后：{reset}。\n价格必须超过区间边界才算突破，刚好等于边界不提醒。修改后将重新累计，正式提醒不会自动开启。"))
        els.append(form('strategy',[field('seeds','涨跌方向变化几次后建立区间',default=st['seed_signals']),field('basis','什么时候判断价格突破',['收盘','影线'],'收盘' if st['breakout_basis']=='close' else '影线'),field('reset','突破以后怎么处理',['扩展','重建'],'扩展' if st['reset_policy']=='expand' else '重建')]))
    if view=='status':els.append(b('刷新运行状态','command',{'parts':['查看状态']}))
    if view=='result' and not confirm:
        els += [nav('查看已有点位','points'),nav('新增点位','add_point'),nav('删除点位','delete_points')]
    els.append(nav('返回最新菜单','home'))
    d.execute('DELETE FROM card_actions WHERE expires<?',(time.time()-86400,))
    scope=scoped_symbols(c);prefix=('/'.join(s.replace('USDT','') for s in scope) if len(scope)<len(c['symbols']) else '')
    return card(prefix+'行情监控 · '+{'home':'菜单','alert_range':'提醒区间','mute_range':'免打扰区间','points':'已有点位','delete_points':'选择删除点位','add_point':'新增点位','mute_ranges':'免打扰','notifications':'通知设置','strategy':'设置价格区间规则','status':'运行状态 · 查询结果'}.get(view,'操作'),els)

def form_command(kind,values):
    if kind in ('alert_range','mute_range'):
        verb='提醒区间' if kind=='alert_range' else '免打扰区间';keys=['symbol','lower','upper'] if isinstance(values,dict) and 'symbol' in values else ['lower','upper']
        if not isinstance(values,dict) or set(values)!=set(keys):raise ValueError('form_fields')
        if any(not isinstance(values[k],str) or not values[k] or len(values[k])>64 or any(x.isspace() for x in values[k]) for k in keys):raise ValueError('form_values')
        return [verb]+[values[k] for k in keys]
    specs={'add_point':('添加点位',['symbol','period','price','direction','notify']), 'add_mute':('添加免打扰',['symbol','period','lower','upper']), 'strategy':('区间策略',['seeds','basis','reset']), 'notifications':('通知配置',['route','scope','fault','repeat','interval'])}
    verb,keys=specs[kind]
    if not isinstance(values,dict) or set(values)!=set(keys):raise ValueError('form_fields')
    if any(not isinstance(values[k],str) or not values[k] or len(values[k])>64 or any(x.isspace() for x in values[k]) for k in keys):raise ValueError('form_values')
    return [verb]+[values[k] for k in keys]
