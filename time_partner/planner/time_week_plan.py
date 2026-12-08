"""Weekly proposals with explicitly suggested, editable clock times."""
from datetime import date,datetime,timedelta
import json
import streamlit as st
from time_partner.shared import time_store as db
from time_partner.shared.core import AppError

PERIODS=['上午','下午','晚上','白天','时间待定']

def draft(item,sources,goal_ids):
    anchor=max(datetime.fromisoformat(r['created']).astimezone(db.TZ).date() for r,q in sources)
    text=' '.join(q for r,q in sources)
    if item['week']=='下周' and '下周' not in text:raise AppError('下周需要明确的对话依据。')
    # A follow-up such as "应用到表格" need not repeat "本周". The anchor
    # and each item's date still constrain the draft to the current week.
    first=anchor-timedelta(days=anchor.weekday())+timedelta(days=7 if item['week']=='下周' else 0)
    last=first+timedelta(days=6)
    entries=item['items']
    if not 1<=len(entries)<=42:raise AppError('周计划需要 1–42 项安排。')
    for entry in entries:
        day=date.fromisoformat(entry['day'])
        if not max(first,db.now().date())<=day<=last:raise AppError(f'安排日期应在 {max(first,db.now().date())} 至 {last} 之间。')
        if entry['period'] not in PERIODS or entry['goal_id'] not in goal_ids or not entry['title'].strip():
            raise AppError('周计划的时段、方向或任务名称需要核对。')
    pid=db.uid();body={'items':entries,'constraints':[q for r,q in sources],'evidence':item['evidence']}
    with db.connect() as conn:
        conn.execute('INSERT INTO week_plans VALUES(?,?,?,?,?,?)',(pid,str(first),str(last),'draft',json.dumps(body,ensure_ascii=False),db.now().isoformat()))
    from time_partner.planner import time_calendar
    time_calendar.materialize_week(pid)
    return {'kind':'week_plan','plan_id':pid,'state':'draft','items':entries}

def get(pid):
    with db.connect() as conn:
        row=conn.execute('SELECT * FROM week_plans WHERE id=?',(pid,)).fetchone()
        return dict(row) if row else None

def confirm(pid):
    from time_partner.planner import time_calendar
    blocks=time_calendar.week_blocks(pid)
    with db.connect() as conn:
        row=conn.execute('SELECT * FROM week_plans WHERE id=?',(pid,)).fetchone()
        if not row or row['state']!='draft' or row['end_day']<str(db.now().date()):raise AppError('这份周草案已失效，请重新安排。')
        if not blocks:raise AppError('周计划没有可采用的时间块。')
        # Explicit adoption promotes these proposals; actual records remain independent.
        for plan_id in dict.fromkeys(b['plan_id'] for b in blocks):
            plan=conn.execute('SELECT * FROM plans WHERE id=?',(plan_id,)).fetchone()
            if plan['state']=='superseded':raise AppError('这份周草案含已被替代的日计划，请使用当前时间表；不会恢复旧安排。')
            conn.execute("UPDATE plans SET state='superseded' WHERE day=? AND state IN ('draft','confirmed') AND id<>?",(plan['day'],plan_id))
            conn.execute("UPDATE plans SET state='confirmed' WHERE id=?",(plan_id,))
        conn.execute("UPDATE week_plans SET state='superseded' WHERE start_day=? AND state='confirmed'",(row['start_day'],))
        conn.execute("UPDATE week_plans SET state='confirmed' WHERE id=?",(pid,))
        db.audit(conn,'confirm_week_calendar',{'week_plan_id':pid,'blocks':[b['id'] for b in blocks]})


def render_items(items):
    order={p:i for i,p in enumerate(PERIODS)}
    entries=sorted(items,key=lambda e:(e['day'],order.get(e['period'],9)))
    st.dataframe([{'日期':e['day'],'时段':e['period'],'安排':e['title'],'预期产出':e['outcome']} for e in entries],hide_index=True,width='stretch')
    st.caption('时段为讨论依据，具体钟点是可调整的预排建议。')

def render_saved(start,end,include_drafts):
    with db.connect() as conn:
        rows=[dict(r) for r in conn.execute("SELECT * FROM week_plans WHERE start_day<=? AND end_day>=? AND (state='confirmed' OR (? AND state='draft')) ORDER BY created DESC LIMIT 5",(str(end),str(start),include_drafts))]
    for row in rows:
        body=json.loads(row['body']);items=[e for e in body['items'] if str(start)<=e['day']<=str(end)]
        if items:
            st.markdown('**时段周计划 · '+('待确认' if row['state']=='draft' else '已采用')+'**')
            render_items(items)
    return bool(rows)
