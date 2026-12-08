"""Local calendar views of saved plans, with explicit draft and completion states."""
from datetime import date,datetime,timedelta
import math
import altair as alt
import pandas as pd
import streamlit as st
from time_partner.shared import time_store as db

VIEWS=['日时间表','周时间表','任务清单']
STATES={'draft':'待确认','confirmed':'已确认','superseded':'已替代'}
DAYS=['周一','周二','周三','周四','周五','周六','周日']

def span(day,view):
    day=date.fromisoformat(str(day))
    first=day if view=='日时间表' else day-timedelta(days=day.weekday())
    return first,first+timedelta(days=0 if view=='日时间表' else 6)

def records(start,end,include_drafts=False):
    with db.connect() as c:
        return [dict(r) for r in c.execute("""SELECT b.*,p.state AS plan_state,t.status AS task_status,g.domain
        FROM blocks b JOIN plans p ON p.id=b.plan_id JOIN tasks t ON t.id=b.task_id
        JOIN goals g ON g.id=b.goal_id WHERE p.day BETWEEN ? AND ? AND
        ((p.state='confirmed' AND (NOT ? OR NOT EXISTS(SELECT 1 FROM plans newer WHERE newer.day=p.day AND newer.state='draft' AND newer.created>p.created))) OR (? AND p.state='draft' AND p.id=(
        SELECT p2.id FROM plans p2 WHERE p2.day=p.day AND p2.state='draft' ORDER BY p2.created DESC,p2.id DESC LIMIT 1)
        AND NOT EXISTS(SELECT 1 FROM plans accepted WHERE accepted.day=p.day AND accepted.state='confirmed' AND accepted.created>=p.created)))
        ORDER BY b.start_at""",(str(start),str(end),include_drafts,include_drafts))]

def segments(blocks,start,end):
    output=[]
    for b in blocks:
        begin=datetime.fromisoformat(b['start_at']).astimezone(db.TZ)
        finish=datetime.fromisoformat(b['end_at']).astimezone(db.TZ)
        cursor=begin
        while cursor<finish:
            midnight=datetime.combine(cursor.date()+timedelta(days=1),datetime.min.time(),tzinfo=db.TZ)
            stop=min(midnight,finish)
            if start<=cursor.date()<=end:
                output.append({'日期':cursor.date().isoformat(),'日列':cursor.strftime('%m/%d')+' '+DAYS[cursor.weekday()],
                    '开始':cursor.hour*60+cursor.minute,'结束':1440 if stop==midnight else stop.hour*60+stop.minute,
                    '行动':b['title'],'完成标准':b.get('outcome',''),'方向':b.get('domain','任务'),
                    '状态':'已完成' if b.get('task_status')=='done' else STATES.get(b.get('plan_state','draft'),'待确认'),
                    '时间':begin.strftime('%m/%d %H:%M')+'–'+finish.strftime('%m/%d %H:%M'),
                    '图内标题':b['title'][:20]})
            cursor=stop
    return output

def calendar_chart(rows,start,end):
    days=[start+timedelta(days=i) for i in range((end-start).days+1)]
    labels=[d.strftime('%m/%d')+' '+DAYS[d.weekday()] for d in days]
    low=max(0,math.floor(min(r['开始'] for r in rows)/60)*60-60) if rows else 480
    high=min(1440,math.ceil(max(r['结束'] for r in rows)/60)*60+60) if rows else 1320
    x=alt.X('日列:N',sort=labels,title=None,axis=alt.Axis(orient='top',labelAngle=0,labelFontSize=12,labelOverlap=False))
    y=alt.Y('开始:Q',scale=alt.Scale(domain=[low,high],reverse=True),title=None,
        axis=alt.Axis(values=list(range(low,high+1,60)),labelExpr="format(floor(datum.value / 60), '02') + ':00'",grid=True))
    grid=pd.DataFrame([{'日列':label,'开始':low,'结束':high} for label in labels])
    chart=alt.Chart(grid).mark_rect(color='#f8fafc',stroke='#e2e8f0').encode(x=x,y=y,y2='结束:Q')
    rules=alt.Chart(pd.DataFrame({'开始':list(range(low,high+1,60))})).mark_rule(color='#e2e8f0').encode(y=y)
    chart=chart+rules
    if rows:
        frame=pd.DataFrame(rows);frame['中点']=(frame['开始']+frame['结束'])/2
        base=alt.Chart(frame).encode(x=x,y=y,y2='结束:Q',tooltip=['行动','日期','时间','状态','方向','完成标准'])
        bars=base.mark_rect(cornerRadius=5,stroke='white',strokeWidth=2).encode(color=alt.Color('状态:N',
            scale=alt.Scale(domain=['待确认','已确认','已完成','已替代'],range=['#ddd6fe','#c7d2fe','#a7f3d0','#e2e8f0']),legend=alt.Legend(title=None,orient='bottom')))
        labels_frame=frame[(frame['结束']-frame['开始'])*540/(high-low)>=16]
        text=alt.Chart(labels_frame).mark_text(baseline='middle',fontSize=12,color='#1e293b',limit=90 if len(days)>1 else 580).encode(x=x,y=alt.Y('中点:Q',scale=y.to_dict()['scale'],axis=y.to_dict()['axis'],title=None),text='图内标题:N')
        chart=chart+bars+text
    return chart.properties(height=540).configure_view(stroke=None)

def draw(blocks,day,view):
    first,last=span(day,view);rows=segments(blocks,first,last)
    st.caption(f'{first:%Y-%m-%d}'+(f' 至 {last:%m-%d}' if first!=last else '')+' · 北京时间')
    if view=='任务清单':
        if rows:st.dataframe([{k:r[k] for k in ['日期','时间','行动','状态','完成标准']} for r in rows],hide_index=True,width='stretch')
    else:
        st.altair_chart(calendar_chart(rows,first,last),width='stretch')
        if rows:st.caption('图表聚焦已排任务时段；将指针放在色块上查看时间和完成标准。')
    if not rows:st.info('这里还没有计划。可以在聊天里告诉我：“明天 19:00–21:00 有空，帮我安排邮件写作和口语练习。”')

def render_blocks(blocks,*,key):
    from time_partner.planner import time_calendar
    view=st.selectbox('时间表模式',VIEWS,index=1 if len({b['start_at'][:10] for b in blocks})>1 else 0,key=key+'-view')
    first,last=span(blocks[0]['start_at'][:10],view)
    if view=='任务清单':draw(blocks,first,view)
    else:time_calendar.render(blocks,first,last,key+'-editor')


def render(*,key='schedule',day=None,view=None):
    from time_partner.planner import time_calendar
    # Existing outline proposals become suggested clock blocks once; never actual records.
    with db.connect() as c:
        weekly=[r['id'] for r in c.execute("SELECT id FROM week_plans WHERE state IN ('draft','confirmed')")]
    for pid in weekly:time_calendar.materialize_week(pid)
    saved=db.meta('schedule_view') or '周时间表'
    default=view if view in VIEWS else saved if saved in VIEWS else '周时间表'
    left,right=st.columns([1,1])
    chosen=left.selectbox('时间表模式',VIEWS,index=VIEWS.index(default),key=key+'-view')
    db.meta('schedule_view',chosen)
    anchor=right.date_input('查看日期',date.fromisoformat(str(day)) if day else db.now().date(),key=key+'-day')
    include=st.checkbox('同时显示最新待确认草案',value=True,key=key+'-drafts')
    first,last=span(anchor,chosen);blocks=records(first,last,include)
    st.caption('北京时间 · 预排时间可直接调整；草案采用后，按已有提醒设置跟进。')
    if chosen=='任务清单':draw(blocks,anchor,chosen)
    else:time_calendar.render(blocks,first,last,key+'-editor')


def workspace(cid):
    import calendar as dates
    from time_partner.planner import time_calendar; from time_partner.planner import time_week_plan
    with db.connect() as c:
        weekly=[dict(r) for r in c.execute("SELECT * FROM week_plans WHERE state IN ('draft','confirmed')")]
    for row in weekly:time_calendar.materialize_week(row['id'])
    key='planner'
    st.session_state.setdefault(key+'-anchor',db.now().date())
    st.session_state.setdefault(key+'-view','周')
    def shift(amount):
        anchor=st.session_state[key+'-anchor'];view=st.session_state[key+'-view']
        if view=='月':
            n=anchor.year*12+anchor.month-1+amount;y,m=divmod(n,12)
            anchor=date(y,m+1,min(anchor.day,dates.monthrange(y,m+1)[1]))
        else:anchor+=timedelta(days=amount*(7 if view=='周' else 1))
        st.session_state[key+'-anchor']=anchor
    left,today,right,when,viewcol,modecol=st.columns([.45,.7,.45,2,1.7,2])
    left.button('‹',key=key+'-prev',on_click=shift,args=(-1,),help='上一页',width='stretch')
    today.button('今天',key=key+'-today',on_click=lambda:st.session_state.update({key+'-anchor':db.now().date()}),width='stretch')
    right.button('›',key=key+'-next',on_click=shift,args=(1,),help='下一页',width='stretch')
    anchor=when.date_input('日期',key=key+'-anchor',label_visibility='collapsed')
    view=viewcol.segmented_control('视图',['日','周','月'],key=key+'-view',label_visibility='collapsed',selection_mode='single') or '周'
    mode=modecol.segmented_control('工作模式',['计划模式','复盘模式'],default='计划模式',key=key+'-mode',label_visibility='collapsed') or '计划模式'
    if view=='月':first=anchor.replace(day=1);last=anchor.replace(day=dates.monthrange(anchor.year,anchor.month)[1])
    else:first,last=span(anchor,'日时间表' if view=='日' else '周时间表')
    st.markdown(f'**{first:%Y年%m月%d日} — {last:%m月%d日}**')
    include=st.checkbox('显示待确认草案',value=True,key=key+'-drafts')
    blocks=records(first,last,include)
    db.meta('calendar_range:'+cid,{'start':str(first),'end':str(last),'include_drafts':include})
    time_calendar.render(blocks,first,last,key+'-calendar',mode=mode,view='month' if view=='月' else 'week',cid=cid)
    with st.expander('按重要性与优先顺序查看'):
        ranked=time_calendar.with_categories(blocks)
        ranked.sort(key=lambda b:((b.get('priority') or {}).get('importance','Z'),(b.get('priority') or {}).get('rank',9999)))
        st.caption('A 重要 · B 一般 · C 较低；数字为同等级内的优先顺序，与钟点先后独立。待评表示尚未判断。')
        st.dataframe([{'优先级':str(b['priority']['importance'])+str(b['priority']['rank']) if b.get('priority') else '待评','事项':b['title'],'分类':b['category'],'依据':(b.get('priority') or {}).get('rationale','')} for b in ranked],hide_index=True,width='stretch')
    drafts=[row for row in weekly if row['state']=='draft' and row['start_day']<=str(last) and row['end_day']>=str(first)]
    if drafts:
        row=max(drafts,key=lambda r:r['created'])
        if st.button('采用这份周计划',key=key+'-accept',type='primary'):
            try:
                time_week_plan.confirm(row['id']);st.rerun()
            except Exception as error:st.error(str(error))
    with st.expander('后台记录 · 实际保存情况'):
        with db.connect() as c:
            counts={name:c.execute('SELECT count(*) FROM '+table).fetchone()[0] for name,table in [('计划时间块','blocks'),('实际时间段','calendar_actuals'),('实际投入记录','activity_entries'),('对话消息','conversation_messages')]}
            edits=c.execute("SELECT count(*) FROM audit WHERE action='calendar_move_plan'").fetchone()[0]
        st.write(' · '.join(f'{k}：{v}' for k,v in counts.items())+f' · 时间表修改记录：{edits}')
        st.caption('来自本机 SQLite 数据库。未填实际时间的任务保持未知；选中信息保存在当前会话中，不会自动发起模型调用。')
