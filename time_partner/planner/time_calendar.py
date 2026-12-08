"""Editable calendar: persisted proposals and independently reported actual intervals."""
from time_partner.paths import PROJECT_ROOT
from datetime import date, datetime, timedelta
from pathlib import Path
import json
import streamlit as st
import streamlit.components.v1 as components
from time_partner.shared import time_store as db
from time_partner.shared.core import AppError

CATEGORIES=['英语','作品集','学校','日常','其他事务']

calendar = components.declare_component('time_calendar', path=str(PROJECT_ROOT/'assets/calendar'))


def ensure_tables():
    with db.connect() as c:
        c.execute('''CREATE TABLE IF NOT EXISTS calendar_actuals(
          id TEXT PRIMARY KEY,block_id TEXT NOT NULL REFERENCES blocks(id),
          entry_id TEXT NOT NULL UNIQUE REFERENCES activity_entries(id),
          start_at TEXT NOT NULL,end_at TEXT NOT NULL,updated TEXT NOT NULL)''')
        c.execute('CREATE TABLE IF NOT EXISTS calendar_priorities(block_id TEXT PRIMARY KEY REFERENCES blocks(id),importance TEXT NOT NULL,rank INTEGER NOT NULL,rationale TEXT NOT NULL,source TEXT NOT NULL,updated TEXT NOT NULL)')
        c.execute('CREATE TABLE IF NOT EXISTS calendar_categories(block_id TEXT PRIMARY KEY REFERENCES blocks(id),category TEXT NOT NULL)')
        c.execute('CREATE TABLE IF NOT EXISTS calendar_events(id TEXT PRIMARY KEY,created TEXT NOT NULL)')


def with_categories(blocks):
    ensure_tables()
    with db.connect() as c:
        goals={r['id']:r['domain'] for r in c.execute('SELECT id,domain FROM goals')}
        saved={r['block_id']:r['category'] for r in c.execute('SELECT * FROM calendar_categories')}
        priorities={r['block_id']:dict(r) for r in c.execute('SELECT * FROM calendar_priorities')}
    mapping={'英语 / 托福':'英语','HCI 申请 / 作品集':'作品集','学校课业 / 智能制造':'学校','日常':'日常','其他事务':'其他事务'}
    return [{**b,'priority':priorities.get(b['id']),'category':saved.get(b['id'],mapping.get(goals.get(b['goal_id'],''),'其他事务'))} for b in blocks]


def update_details(block_id,values,source='时间表人工编辑'):
    ensure_tables()
    with db.connect() as c:
        row=c.execute("SELECT b.*,p.state FROM blocks b JOIN plans p ON p.id=b.plan_id WHERE b.id=?",(block_id,)).fetchone()
        if not row or row['state'] not in {'draft','confirmed'}:raise AppError('任务已更新，请重新选中。')
        if values.get('title') is not None:
            title=values['title'].strip()
            if not title or len(title)>300:raise AppError('任务名称需要 1–300 字。')
            c.execute('UPDATE blocks SET title=? WHERE id=?',(title,block_id))
            c.execute('UPDATE tasks SET title=? WHERE id=?',(title,row['task_id']))
        if values.get('goal_id') is not None:
            goal=values['goal_id']
            if not c.execute('SELECT 1 FROM goals WHERE id=?',(goal,)).fetchone():raise AppError('任务方向不存在。')
            c.execute('UPDATE blocks SET goal_id=? WHERE id=?',(goal,block_id))
            c.execute('UPDATE tasks SET goal_id=? WHERE id=?',(goal,row['task_id']))
        if values.get('category') is not None:
            if values['category'] not in CATEGORIES:raise AppError('事项分类无效。')
            c.execute('INSERT OR REPLACE INTO calendar_categories VALUES(?,?)',(block_id,values['category']))
        if values.get('importance') is not None or values.get('rank') is not None:
            importance=values.get('importance');rank=values.get('rank')
            if importance not in ['A','B','C'] or not isinstance(rank,int) or not 1<=rank<=999:raise AppError('重要性选 A/B/C，同级优先顺序填 1–999。')
            c.execute('INSERT OR REPLACE INTO calendar_priorities VALUES(?,?,?,?,?,?)',(block_id,importance,rank,str(values.get('rationale') or ''),source,db.now().isoformat()))
        db.audit(c,'calendar_details',{'block_id':block_id,'before':dict(row),'values':values,'source':source})


def select_context(cid,selection):
    if selection.get('block_id'):
        if not db.rows('blocks','WHERE id=?',(selection['block_id'],)):raise AppError('这项安排已不存在。')
    elif selection.get('day'):
        date.fromisoformat(selection['day'])
    else:selection={}
    db.meta('calendar_selection:'+cid,selection)


def selected_context(cid):
    selected=db.meta('calendar_selection:'+cid) or {}
    if not selected.get('block_id'):return selected
    rows=db.rows('blocks','WHERE id=?',(selected['block_id'],))
    if not rows:return {}
    block=with_categories(rows)[0]
    plan=db.rows('plans','WHERE id=?',(block['plan_id'],))[0]
    return {**selected,'block':block,'plan_state':plan['state'],'actuals':actuals([block['id']])}


def stamp(day,minute):
    return (datetime.combine(date.fromisoformat(day),datetime.min.time(),tzinfo=db.TZ)+timedelta(minutes=minute)).isoformat()


def interval(start,end):
    try:
        a=datetime.fromisoformat(start);b=datetime.fromisoformat(end)
        if a.tzinfo is None or b.tzinfo is None:raise ValueError
        a=a.astimezone(db.TZ);b=b.astimezone(db.TZ)
        if not a<b or (b-a).total_seconds()>86400 or a.date()!=(b-timedelta(seconds=1)).date():raise ValueError
    except (TypeError,ValueError):raise AppError('请把时间放在同一天内，结束须晚于开始。') from None
    return a,b


def materialize_week(pid):
    """Upgrade a saved weekly intention to native draft blocks, once, without actual logs."""
    with db.connect() as c:
        row=c.execute('SELECT * FROM week_plans WHERE id=?',(pid,)).fetchone()
        if not row:return []
        body=json.loads(row['body'])
        if body.get('block_ids'):return body['block_ids']
        if row['state']=='superseded':return []
        plans={};used={};ids=[]
        for e in body['items']:
            day=e['day'];period=e['period'];base={'上午':540,'下午':840,'白天':840,'晚上':1140,'时间待定':1140}[period]
            start=e.get('start','');end=e.get('end','')
            try:
                a,b=interval(day+'T'+start+':00+08:00',day+'T'+end+':00+08:00')
                minute=a.hour*60+a.minute;duration=int((b-a).total_seconds()/60)
            except AppError:
                minute=base;duration=60 if '英语' in e['title'] else 90
            minute=max(minute,used.get(day+'-'+period,0))
            if day==db.now().date().isoformat() and minute < db.now().hour*60+db.now().minute:
                minute=((db.now().hour*60+db.now().minute+14)//15)*15
            # Don't overlap another proposed activity even when periods use the same start.
            existing=[(x,y) for d,x,y in used.get('intervals',[]) if d==day]
            while any(minute<y and minute+duration>x for x,y in existing):
                minute=max(y for x,y in existing if minute<y and minute+duration>x)+15
            if minute+duration>1440:raise AppError('今天剩余时间放不下这份预排，请调整任务到明天或缩短建议时长。')
            used[day+'-'+period]=minute+duration+15;used.setdefault('intervals',[]).append((day,minute,minute+duration))
            if day not in plans:
                plan_id=db.uid();plans[day]=plan_id
                c.execute('INSERT INTO plans VALUES(?,?,?,?,?,?)',(plan_id,day,row['state'],'预排建议，可拖动调整',0,db.now().isoformat()))
            task_id=db.uid();bid=db.uid();ids.append(bid)
            c.execute('INSERT INTO tasks VALUES(?,?,?,?,?,?,?,?,?,?)',(task_id,e['goal_id'],e['title'],e['outcome'],duration,2,None,'todo','周计划预排建议',db.now().isoformat()))
            c.execute('INSERT INTO blocks VALUES(?,?,?,?,?,?,?,?)',(bid,plans[day],task_id,stamp(day,minute),stamp(day,minute+duration),e['title'],e['goal_id'],e['outcome']))
        for e,bid in zip(body['items'],ids):
            if e.get('importance') and e.get('rank'):update_details(bid,{k:e[k] for k in ['importance','rank','rationale'] if k in e},source='Agent 初次建议')
        body['block_ids']=ids;body['time_basis']='建议钟点，用户可拖动校对；不代表用户报告的可用时间'
        c.execute('UPDATE week_plans SET body=? WHERE id=?',(json.dumps(body,ensure_ascii=False),pid))
        db.audit(c,'preset_week_calendar',{'week_plan_id':pid,'block_ids':ids,'actual_records_created':0})
        return ids


def week_blocks(pid):
    ids=materialize_week(pid)
    if not ids:return []
    with db.connect() as c:
        return [dict(r) for r in c.execute('SELECT b.*,p.state AS plan_state FROM blocks b JOIN plans p ON p.id=b.plan_id WHERE b.id IN ('+','.join('?' for _ in ids)+') ORDER BY b.start_at',ids)]


def actuals(block_ids):
    ensure_tables()
    if not block_ids:return []
    with db.connect() as c:
        return [dict(r) for r in c.execute('SELECT a.*,e.title,e.outcome,e.note,e.result FROM calendar_actuals a JOIN activity_entries e ON e.id=a.entry_id WHERE a.block_id IN ('+','.join('?' for _ in block_ids)+')',block_ids)]


def comparison(blocks):
    actual=actuals([b['id'] for b in blocks]);rows=[]
    for b in blocks:
        a,z=interval(b['start_at'],b['end_at']);related=[r for r in actual if r['block_id']==b['id']]
        planned=round((z-a).total_seconds()/60)
        mins=sum((datetime.fromisoformat(r['end_at'])-datetime.fromisoformat(r['start_at'])).total_seconds()/60 for r in related) if related else None
        offset=round((min(datetime.fromisoformat(r['start_at']) for r in related)-a).total_seconds()/60) if related else None
        rows.append({'事项':b['title'],'计划日期':a.date().isoformat(),'计划分钟':planned,'实际分钟':mins,
                     '用时差（分）':None if mins is None else mins-planned,'开始偏移（分）':offset,
                     '实际产出':'；'.join(r['outcome'] for r in related) if related else '尚未记录',
                     '复盘备注':'；'.join(r['note'] for r in related)})
    return rows


def handle(event):
    ensure_tables()
    eid=event.get('event_id');action=event.get('action')
    if not isinstance(eid,str) or len(eid)>100:raise AppError('操作编号无效，请重试。')
    with db.connect() as c:
        if c.execute('SELECT 1 FROM calendar_events WHERE id=?',(eid,)).fetchone():return
        block=c.execute('SELECT b.*,p.state FROM blocks b JOIN plans p ON p.id=b.plan_id WHERE b.id=?',(event.get('block_id'),)).fetchone()
        if not block or block['state'] not in {'draft','confirmed'}:raise AppError('计划已更新，请刷新时间表。')
        if action=='update_details':
            update_details(block['id'],event.get('values',{}));c.execute('INSERT INTO calendar_events VALUES(?,?)',(eid,db.now().isoformat()));return
        a,b=interval(event.get('start_at'),event.get('end_at'));start=a.isoformat();end=b.isoformat();mins=(b-a).total_seconds()/60
        if action=='move_plan':
            if event.get('before_start')!=block['start_at'] or event.get('before_end')!=block['end_at']:raise AppError('这项安排刚刚被修改，请使用刷新后的时间表。')
            # Preserve the plan as a baseline once an actual interval exists.
            if c.execute('SELECT 1 FROM calendar_actuals WHERE block_id=?',(block['id'],)).fetchone():raise AppError('这项已经记录实际用时，保留原计划用于对比；请在复盘模式修改实际记录。')
            linked=next((json.loads(w['body']).get('block_ids',[]) for w in c.execute("SELECT body FROM week_plans WHERE state IN ('draft','confirmed')") if block['id'] in json.loads(w['body']).get('block_ids',[])),[])
            if linked:
                own=c.execute("SELECT start_day,end_day FROM week_plans WHERE body LIKE ? AND state IN ('draft','confirmed')",('%'+block['id']+'%',)).fetchone()
                if own and not own['start_day']<=str(a.date())<=own['end_day']:raise AppError('请在这一周内调整；跨周任务可以在聊天中另排。')
                for other in c.execute('SELECT * FROM blocks WHERE id IN ('+','.join('?' for _ in linked)+')',linked):
                    if other['id']!=block['id'] and other['start_at']<end and other['end_at']>start:raise AppError('和「'+other['title']+'」重叠了，请换个位置。')
            conflict=c.execute("SELECT b.title FROM blocks b JOIN plans p ON p.id=b.plan_id WHERE b.id<>? AND b.start_at<? AND b.end_at>? AND ((p.state='confirmed' AND ?='confirmed') OR p.id=?)",(block['id'],end,start,block['state'],block['plan_id'])).fetchone()
            if conflict:raise AppError('和「'+conflict['title']+'」重叠了，请换个位置。')
            oldday=block['start_at'][:10];target=block['plan_id']
            if str(a.date())!=oldday:
                # Keep moved draft blocks in their own proposal, not an unrelated draft.
                week=c.execute("SELECT id,body FROM week_plans WHERE state IN ('draft','confirmed')").fetchall()
                siblings=next((json.loads(w['body']).get('block_ids',[]) for w in week if block['id'] in json.loads(w['body']).get('block_ids',[])),[])
                if block['state']=='confirmed':
                    found=c.execute("SELECT id FROM plans WHERE day=? AND state='confirmed'",(str(a.date()),)).fetchone()
                elif siblings:
                    found=c.execute('SELECT p.id FROM plans p JOIN blocks b ON b.plan_id=p.id WHERE p.day=? AND p.state=? AND b.id IN ('+','.join('?' for _ in siblings)+') LIMIT 1',(str(a.date()),block['state'],*siblings)).fetchone()
                else:found=None
                target=found['id'] if found else db.uid()
                if not found:c.execute('INSERT INTO plans VALUES(?,?,?,?,?,?)',(target,str(a.date()),block['state'],'用户拖动时间表',0,db.now().isoformat()))
            c.execute('UPDATE blocks SET start_at=?,end_at=?,plan_id=? WHERE id=?',(start,end,target,block['id']))
            c.execute('UPDATE tasks SET estimate=?,updated=? WHERE id=?',(mins,db.now().isoformat(),block['task_id']))
            db.audit(c,'calendar_move_plan',{'before':dict(block),'after':{'start_at':start,'end_at':end}})
        elif action=='save_actual':
            if b>db.now():raise AppError('实际记录不能放在未来；未来安排请切回计划模式。')
            old=c.execute('SELECT * FROM calendar_actuals WHERE id=?',(event.get('actual_id',''),)).fetchone()
            if old and old['block_id']!=block['id']:raise AppError('实际记录与任务不一致。')
            if event.get('actual_id') and not old:raise AppError('这条实际记录已变化，请刷新。')
            if old and event.get('before_start') and (old['start_at']!=event['before_start'] or old['end_at']!=event['before_end']):raise AppError('实际记录刚刚被修改，请刷新。')
            collision=c.execute('SELECT 1 FROM calendar_actuals WHERE id<>? AND start_at<? AND end_at>?',(old['id'] if old else '',end,start)).fetchone()
            if collision:raise AppError('这段时间与已有实际记录重叠，请核对。')
            oldmins=(datetime.fromisoformat(old['end_at'])-datetime.fromisoformat(old['start_at'])).total_seconds()/60 if old and old['start_at'][:10]==str(a.date()) else 0
            if db.day_minutes(c,str(a.date()))-oldmins+mins>1440:raise AppError('当天记录超过 24 小时，请核对重复记录。')
            aid=old['id'] if old else db.uid();entry=old['entry_id'] if old else db.uid()
            outcome=str(event.get('outcome',''))[:3000];note=str(event.get('note',''))[:3000]
            result=event.get('result','进行中')
            if result not in {'进行中','已完成','受阻'}:raise AppError('请选择执行状态。')
            if old:
                c.execute('UPDATE activity_entries SET day=?,minutes=?,outcome=?,result=?,note=? WHERE id=?',(str(a.date()),mins,outcome,result,note,entry))
                c.execute('UPDATE calendar_actuals SET start_at=?,end_at=?,updated=? WHERE id=?',(start,end,db.now().isoformat(),aid))
            else:
                c.execute('INSERT INTO activity_entries VALUES(?,?,?,?,?,?,?,?,?,?,?)',(entry,block['goal_id'],str(a.date()),block['title'],mins,outcome,result,note,'时间表人工记录',db.now().isoformat(),'calendar-'+aid))
                c.execute('INSERT INTO calendar_actuals VALUES(?,?,?,?,?,?)',(aid,block['id'],entry,start,end,db.now().isoformat()))
            # Do not assume time spent implies task completion or overwrite platform evidence.
            c.execute('UPDATE days SET closed=0 WHERE day=?',(str(a.date()),))
            db.audit(c,'calendar_actual',{'actual_id':aid,'block_id':block['id'],'start_at':start,'end_at':end,'before':dict(old) if old else None})
        else:raise AppError('未知的时间表操作。')
        if action=='move_plan' and any(event.get(k) is not None for k in ['importance','title']):
            update_details(block['id'],{k:event.get(k) for k in ['importance','rank','rationale','title'] if k in event})
        if action=='move_plan' and 'category' in event:
            if event['category'] not in CATEGORIES:raise AppError('请选择时间表分类。')
            c.execute('INSERT OR REPLACE INTO calendar_categories VALUES(?,?)',(block['id'],event['category']))
        c.execute('INSERT INTO calendar_events VALUES(?,?)',(eid,db.now().isoformat()))


def render(blocks,first,last,key,mode=None,view="week",cid=None):
    blocks=with_categories(blocks)
    mode=mode or st.radio('编辑模式',['计划模式','复盘模式'],horizontal=True,key=key+'-mode')
    st.caption('点击任务或日期带入 Agent；周/日视图可以拖动调整时长和位置。' if view=='month' else '拖动色块换时间或日期，拖动上/下边缘缩短、加长；单击带入 Agent；「编辑选中任务」可改标题、钟点和优先级。修改自动保存。' if mode=='计划模式' else '浅色虚线为原计划，较深实色为实际，颜色对应事项分类。选中任务后点「编辑选中任务」填写实际时间，拖动实色块可更正。')
    selected=selected_context(cid) if cid else {}
    event=calendar(blocks=blocks,actuals=actuals([b['id'] for b in blocks]),first=str(first),last=str(last),mode=mode,view=view,
                   selected=selected.get('actual_id') or selected.get('block_id'),
                   selectable=bool(cid),today=str(db.now().date()),ack=st.session_state.get(key+'-ack',''),feedback=st.session_state.get(key+'-feedback',''),key=key,default=None)
    if event and event.get('event_id')!=st.session_state.get(key+'-ack'):
        try:
            if event.get('action')=='select' and cid:
                select_context(cid,{k:event[k] for k in ['block_id','actual_id','day'] if event.get(k)})
                st.session_state.ta_agent_open=True;st.session_state[key+'-feedback']='已带入 Agent 窗口'
            else:
                handle(event);st.session_state[key+'-feedback']='已保存'
        except (AppError,ValueError) as error:st.session_state[key+'-feedback']=str(error)
        st.session_state[key+'-ack']=event.get('event_id');st.rerun()
    if mode=='复盘模式':
        rows=comparison(blocks)
        st.dataframe(rows,hide_index=True,width='stretch')
        st.caption('未记录表示未知，不按 0 计算；正偏移表示晚开始，负偏移表示提前。用时长短不代表学习效果，结合实际产出复盘。')
        if st.button('带着这些记录一起复盘',key=key+'-discuss'):
            st.session_state.ta_agent_open=True
            st.session_state.ta_send=f'请结合 {first} 至 {last} 时间表中的计划与实际、实际产出和学习记录，和我一起复盘偏差及可能的高回报活动。';st.rerun()
