"""Explicit sync of confirmed blocks to an app-owned iCloud Reminders list."""
from time_partner.paths import PROJECT_ROOT
import json
from datetime import datetime
from pathlib import Path
import subprocess
import streamlit as st

from time_partner.shared.core import AppError
from time_partner.shared import time_store as db

BINARY=PROJECT_ROOT/'.local/TimeAgentReminders.app/Contents/MacOS/time-agent-reminders'


def call(action,**kwargs):
    if not BINARY.exists():raise AppError('本机提醒适配程序尚未编译。')
    try:
        result=subprocess.run([str(BINARY)],input=json.dumps({'action':action,**kwargs}),text=True,
                              capture_output=True,timeout=90 if action=='request' else 30)
        value=json.loads(result.stdout)
    except (subprocess.TimeoutExpired,ValueError,OSError):
        raise AppError('提醒事项未返回。首次授权请检查 macOS 权限窗口，然后重试。') from None
    if value.get('error'):raise AppError(value['error'])
    return value


def payload():
    with db.connect() as conn:
        blocks=[dict(r) for r in conn.execute("SELECT b.*,t.status FROM blocks b JOIN plans p ON p.id=b.plan_id JOIN tasks t ON t.id=b.task_id WHERE p.state='confirmed'")]
        obsolete=[r[0] for r in conn.execute("SELECT r.block_id FROM reminders r JOIN blocks b ON b.id=r.block_id JOIN plans p ON p.id=b.plan_id WHERE p.state='superseded' AND r.status<>'cancelled'")]
    return [{'id':b['id'],'title':b['title'],'start_at':b['start_at'],'outcome':b['outcome'],'completed':b['status']=='done'} for b in blocks],obsolete


def sync(source_id,lead):
    blocks,obsolete=payload()
    if not blocks and not obsolete:raise AppError('当前没有需要同步的已确认计划。')
    response=call('sync',source_id=source_id,blocks=blocks,obsolete=obsolete,lead_minutes=lead)
    expected={b['id'] for b in blocks}|set(obsolete)
    with db.connect() as conn:
        for item in response['items']:
            if item['block_id'] not in expected:continue
            if item['block_id'] not in obsolete:
                record_completion(conn,item)
            conn.execute('INSERT OR REPLACE INTO reminders VALUES(?,?,?,?)',(item['block_id'],item['remote_id'],
                'cancelled' if item['block_id'] in obsolete else ('completed' if item['completed'] else 'synced'),db.now().isoformat()))
        db.audit(conn,'sync_reminders',{'source_id':source_id,'blocks':[b['id'] for b in blocks],'obsolete':obsolete})
    return len(blocks)


def record_completion(conn,item):
    record=conn.execute('SELECT b.task_id,p.state,t.status FROM blocks b JOIN plans p ON p.id=b.plan_id JOIN tasks t ON t.id=b.task_id WHERE b.id=?',(item['block_id'],)).fetchone()
    if not record or record['state']!='confirmed' or record['status']=='done' or not item['completed']:
        return False
    stamp=item.get('completed_at')
    if not stamp:return False
    try:
        completed=datetime.fromisoformat(stamp.replace('Z','+00:00'))
        if completed.tzinfo is None:raise ValueError
    except (ValueError,TypeError):raise AppError('提醒事项的完成日期无效，未写入实际记录。') from None
    return db.save_log(record['task_id'],completed.astimezone(db.TZ).date(),None,'用户在苹果提醒事项中标记完成','已完成',
                       note='完成日期来自苹果提醒事项；实际分钟尚未提供',source='苹果提醒事项回读',import_key='reminder-'+item['block_id'])


def pull(source_id):
    response=call('fetch',source_id=source_id);count=0
    with db.connect() as conn:
        for item in response['items']:
            record=conn.execute('SELECT r.status,b.task_id,p.day,p.state FROM reminders r JOIN blocks b ON b.id=r.block_id JOIN plans p ON p.id=b.plan_id WHERE r.block_id=?',(item['block_id'],)).fetchone()
            if not record or record['status'] in {'cancelled','completed'} or record['state']!='confirmed' or not item['completed']:continue
            # Use the actual completion date, never the polling date or planned duration.
            if record_completion(conn,item):
                conn.execute("UPDATE reminders SET status='completed',updated=? WHERE block_id=?",(db.now().isoformat(),item['block_id']));count+=1
    return count


def render():
    st.write('把已确认计划同步到苹果提醒事项的专用清单「Chatbox · LMI计划」。请在 Mac 与 iPhone 登录同一 Apple 账户，并启用提醒事项的 iCloud 同步和通知。')
    st.caption('已同步的提醒由手机执行；关闭 Chatbox 后无需本网页保持运行。手机送达仍需你实际验证，未授权前不会写入提醒。')
    status=call('status')
    if not status['authorized']:
        st.info('首次需要 macOS 提醒事项权限。程序只管理它创建的专用清单。')
        if st.button('授权访问苹果提醒事项'):
            result=call('request')
            if result['authorized']:st.success('已授权。');st.rerun()
            else:st.warning('尚未授权；可在 macOS 系统设置的隐私与安全性中允许提醒事项访问。')
        return
    sources=call('sources')['sources']
    if not sources:st.warning('没有可同步账户。请先在系统设置中启用 iCloud 提醒事项。');return
    labels={s['id']:s['title'] for s in sources}
    options=list(labels);saved=db.meta('reminder_source')
    source=st.selectbox('用于 iPhone 同步的账户（请选择 iCloud）',options,index=options.index(saved) if saved in options else 0,format_func=labels.get)
    lead=st.number_input('提前提醒分钟',min_value=0,max_value=120,value=5)
    if st.button('启用此账户的自动提醒',key='learning_phone_enable'):
        db.meta('reminder_source',source)
        db.meta('learning_preferences',{**(db.meta('learning_preferences') or {}),'lead_minutes':int(lead)})
        from time_partner.learning.learning_worker import ensure_started
        ensure_started()
        st.success('已保存。后台将同步已确认计划，并更新完成状态；手机送达需完成下面的测试。')
    with st.expander('先验证手机通知'):
        st.caption('创建一条两分钟后的通知测试，不计入学习记录。手机收到后再确认；Mac 写入成功不等于手机已送达。')
        if st.button('创建两分钟后的测试提醒',key='ta_test_reminder'):
            receipt=call('test',source_id=source);db.meta('notification_test',receipt)
            st.success('测试提醒已写入，请检查 iPhone 提醒事项同步，并关闭 Chatbox 验证通知。')
        receipt=db.meta('notification_test')
        if receipt:
            due=datetime.fromisoformat(receipt['due'].replace('Z','+00:00')).astimezone(db.TZ)
            st.write('预计通知时间：'+due.strftime('%Y-%m-%d %H:%M:%S')+'（北京时间）')
            if st.button('我已在 iPhone 收到测试通知',key='ta_confirm_notification'):
                db.meta('notification_test',{**receipt,'delivery_confirmed_by_user':db.now().isoformat()});st.success('已保存你的手机送达确认。')
    blocks,obsolete=payload()
    st.dataframe([{'任务':b['title'],'时间':b['start_at'],'完成标准':b['outcome']} for b in blocks],hide_index=True,width='stretch')
    st.caption(f'本次将同步 {len(blocks)} 个计划块，停用 {len(obsolete)} 个旧计划提醒。重复同步会更新已有条目。')
    if st.button('同步以上计划到 iPhone 提醒',disabled=not (blocks or obsolete)):
        count=sync(source,lead);db.meta('reminder_source',source)
        st.success(f'已写入苹果提醒事项：{count} 个计划块。请在 iPhone 上检查清单与通知；这一步不等于已验证手机送达。')
    if st.button('读取手机勾选的完成状态'):
        count=pull(source);st.success(f'更新 {count} 项。未提供的实际用时仍保持未知，请到「今天」记录区补充。')
    st.dataframe(db.rows('reminders'),hide_index=True,width='stretch')
