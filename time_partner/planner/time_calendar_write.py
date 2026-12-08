"""Append explicitly accepted tasks to the visible day, preserving its existing blocks."""
import json
from datetime import date
from time_partner.shared import time_store as db
from time_partner.planner import time_calendar as calendar
from time_partner.planner import time_schedule as schedule
from time_partner.shared.core import AppError


def save_tasks(day,items,request_id,base_plan_id=None,source='用户明确要求保存'):
    date.fromisoformat(day)
    if not items or len(items)>20:raise AppError('一次请安排 1–20 项任务。')
    calendar.ensure_tables()
    with db.connect() as conn:
        conn.execute('CREATE TABLE IF NOT EXISTS calendar_task_requests(id TEXT PRIMARY KEY,body TEXT NOT NULL,created TEXT NOT NULL)')
        previous=conn.execute('SELECT body FROM calendar_task_requests WHERE id=?',(request_id,)).fetchone()
        if previous:return json.loads(previous['body'])
        visible=schedule.records(day,day,True)
        pid=visible[0]['plan_id'] if visible else None
        if base_plan_id is not None and (pid or '')!=base_plan_id:
            raise AppError('当天计划已变化，请重新读取时间表后再保存。')
        goals={r[0] for r in conn.execute('SELECT id FROM goals')}
        prepared=[];duplicates=[];occupied=list(visible)
        for raw in items:
            item=dict(raw);title=str(item.get('title','')).strip()
            if not title or len(title)>300:raise AppError('任务名称需要 1–300 字。')
            if item.get('goal_id') not in goals:raise AppError('请使用已有目标方向。')
            a,b=calendar.interval(item.get('start_at'),item.get('end_at'))
            if a.date().isoformat()!=day:raise AppError('任务开始日期与指定日期不一致。')
            item.update(title=title,start_at=a.isoformat(),end_at=b.isoformat(),minutes=(b-a).total_seconds()/60)
            duplicate=next((r for r in occupied if r['title']==title and r['goal_id']==item['goal_id'] and r['start_at']==item['start_at'] and r['end_at']==item['end_at']),None)
            if duplicate:
                duplicates.append(duplicate);continue
            conflict=next((r for r in occupied if r['start_at']<item['end_at'] and r['end_at']>item['start_at']),None)
            if conflict:raise AppError(f"「{title}」与「{conflict['title']}」的 {conflict['start_at'][11:16]}–{conflict['end_at'][11:16]} 重叠，本批未保存；请调整冲突项，不需重新确认其他内容。")
            if item.get('category') not in calendar.CATEGORIES:raise AppError('事项分类无效。')
            if (item.get('importance') is not None or item.get('rank') is not None) and (item.get('importance') not in ['A','B','C'] or type(item.get('rank')) is not int or not 1<=item['rank']<=999):
                raise AppError('请提供 A/B/C 重要性和同级数字优先序。')
            prepared.append(item);occupied.append(item)
        if not prepared:
            return {'ok':True,'status':'already_present','day':day,'added':[],'existing_count':len(duplicates),'plan_id':pid}
        # Apply the user's accepted edits to the visible day. Keep IDs and baseline
        # times of existing blocks; older versions remain in the database.
        conn.execute("UPDATE plans SET state='superseded' WHERE day=? AND state IN ('draft','confirmed') AND id<>?",(day,pid or ''))
        if pid:
            conn.execute("UPDATE plans SET state='confirmed' WHERE id=?",(pid,))
        else:
            pid=db.uid()
            conn.execute('INSERT INTO plans VALUES(?,?,?,?,?,?)',(pid,day,'confirmed','用户已接受的具体钟点',0,db.now().isoformat()))
        added=[]
        for item in prepared:
            tid=db.uid();bid=db.uid();outcome=str(item.get('outcome') or '')[:3000]
            conn.execute('INSERT INTO tasks VALUES(?,?,?,?,?,?,?,?,?,?)',(tid,item['goal_id'],item['title'],outcome,item['minutes'],2,None,'todo',source,db.now().isoformat()))
            conn.execute('INSERT INTO blocks VALUES(?,?,?,?,?,?,?,?)',(bid,pid,tid,item['start_at'],item['end_at'],item['title'],item['goal_id'],outcome))
            calendar.update_details(bid,{k:item[k] for k in ['category','importance','rank','rationale'] if k in item},source=source)
            added.append({'block_id':bid,'task_id':tid,'title':item['title'],'start_at':item['start_at'],'end_at':item['end_at']})
        # A later adoption of this same weekly proposal must retain these additions.
        for row in conn.execute("SELECT id,body FROM week_plans WHERE state IN ('draft','confirmed')").fetchall():
            body=json.loads(row['body'])
            if set(body.get('block_ids',[])) & {r['id'] for r in visible}:
                body['block_ids']=list(dict.fromkeys(body['block_ids']+[r['block_id'] for r in added]))
                body.setdefault('accepted_additions',[]).extend(added)
                conn.execute('UPDATE week_plans SET body=? WHERE id=?',(json.dumps(body,ensure_ascii=False),row['id']))
        result={'ok':True,'status':'saved_confirmed','day':day,'plan_id':pid,'added':added,
                'preserved_block_ids':[r['id'] for r in visible],'confirmation_required':False,'reminder_status':'pending_background_sync'}
        db.audit(conn,'calendar_add_tasks',{'request_id':request_id,'source':source,'result':result})
        conn.execute('INSERT INTO calendar_task_requests VALUES(?,?,?)',(request_id,json.dumps(result,ensure_ascii=False),db.now().isoformat()))
        return result
