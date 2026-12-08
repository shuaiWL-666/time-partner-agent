"""Small chat status + private management UI for learning evidence and monitoring."""
from datetime import datetime,timedelta
import json
import pandas as pd
import altair as alt
import streamlit as st
from time_partner.shared.core import AppError
from time_partner.shared import time_store as db
from time_partner.learning import learning_monitor as monitor
from time_partner.learning import learning_worker as worker
from time_partner.learning.goomuse_sync import KINDS

STATUS={'ready':'已连接','connecting':'正在首次同步','auth_required':'请重新登录','error':'同步暂时失败','disconnected':'尚未连接'}
STATE={'pending':'等待新记录','partial':'部分完成','waiting_feedback':'已提交，待批改','completed':'已完成','unknown':'暂时无法确认'}
def open_learning():
    st.session_state.update(ta_surface='admin',ta_page='学习跟进',nav='时间管理',_workspace='时间管理')

@st.dialog('连接 Goomuse')
def connection_dialog():
    st.write('让时间伙伴读取你的写作、口语和模考记录。连接后每 10 分钟检查一次。')
    st.caption('密码不写入文件或数据库；登录会话只保留在本机后台内存。后台重启后需重新连接。')
    with st.form('goomuse_login',clear_on_submit=True):
        username=st.text_input('用户名',value=(monitor.source_status().get('account') or ''))
        password=st.text_input('密码',type='password')
        submitted=st.form_submit_button('连接并开始同步',type='primary')
    if submitted:
        try:
            worker.ensure_started()
            with st.spinner('正在核对账号……'):worker.rpc('connect',username=username,password=password)
            password=''
            st.success('登录成功，后台正在读取记录。')
            st.rerun()
        except AppError as e:st.error(str(e))
    with st.expander('使用已有的临时登录会话'):
        st.caption('仅用于将已登录的 Goomuse 会话交给本机后台；不写入磁盘，重启即失效。不要在聊天中发送会话内容。')
        with st.form('goomuse_session',clear_on_submit=True):
            session=st.text_input('临时会话',type='password')
            resume=st.form_submit_button('连接临时会话')
        if resume:
            try:
                payload=json.loads(session);session=''
                worker.ensure_started()
                with st.spinner('核对登录账号……'):worker.rpc('resume',session=payload)
                payload=None
                st.rerun()
            except ValueError:st.error('临时会话格式无效。')
            except AppError as e:st.error(str(e))

@st.fragment(run_every='15s')
def chat_status():
    state=worker.running();source=monitor.source_status()
    label=STATUS.get(source['status'],'状态待确认')
    if not state.get('running'):label='后台未运行'
    line='Goomuse · '+label
    if source.get('last_success'):line+=' · 最近同步 '+source['last_success'][5:16].replace('T',' ')
    st.caption(line)
    pending=monitor.notices(True)
    if pending:
        with st.container(border=True):
            for n in pending[:3]:
                st.write(n['message'])
                if st.button('知道了',key='notice-'+n['id']):
                    monitor.mark_read(n['id']);st.rerun(scope='fragment')
    if st.button('学习跟进与连接',key='learning_open'):
        open_learning();st.rerun(scope='app')

def show_learning_comparison(key='learning'):
    rows=monitor.events(limit=1000)
    if not rows:st.info('尚未同步真实练习记录。');return
    selected=st.selectbox('练习类型',list(KINDS),format_func=KINDS.get,key=key+'_chart_kind')
    subset=[r for r in rows if r['kind']==selected and r['occurred_at']]
    if not subset:st.caption('这个题型暂时没有同步到记录。');return
    frame=pd.DataFrame(subset)
    frame['日期']=pd.to_datetime(frame['occurred_at'],utc=True).dt.tz_convert('Asia/Shanghai')
    scored=frame[frame['score'].notna()].copy()
    if not scored.empty:
        # Preserve single-item vs section scales. Never mix them into a TOEFL total.
        st.altair_chart(alt.Chart(scored).mark_point(filled=True,size=65).encode(
            x=alt.X('日期:T',title=None,axis=alt.Axis(format='%m/%d')),
            y=alt.Y('score:Q',title='平台练习分',scale=alt.Scale(domain=[0,5 if selected=='listen_repeat' else 6])),
            color=alt.Color('question_id:N',legend=None),
            tooltip=['日期:T','title:N','score:Q','score_max:Q','version:Q']).properties(height=220),width='stretch')
    st.caption('按原记录显示平台分数；同题修改版单独保留，不将熟题重做当成独立的新题能力证明。口语每个点是一条录音。')
    labels={'draft':'草稿','submitted':'已提交','graded':'已批改','unknown':'待确认'}
    st.dataframe([{'日期':r['occurred_at'][:16].replace('T',' '),'练习':r['title'],'状态':labels.get(r['status'],r['status']),
                   '版本':r['version'],'得分':r['score'],'满分':r['score_max'],'实际分钟':round(r['minutes'],1) if r['minutes'] is not None else None,
                   '来源':r['source_url']} for r in subset],hide_index=True,width='stretch',
                 column_config={'来源':st.column_config.LinkColumn('原始记录',display_text='打开来源')})
    with st.expander('查看原文与反馈依据'):
        choice=st.selectbox('选择记录',subset,format_func=lambda r:(r['occurred_at'] or '')[:16]+' · '+r['title']+' · v'+str(r['version']),key=key+'_evidence')
        st.text(choice['content'] or '此接口只提供记录摘要，未返回完整原文。')
        detail=json.loads(choice['detail'])
        if detail.get('excerpt_only'):st.caption('这里是列表摘要；完整文章请打开来源。')
        st.link_button('打开原始记录',choice['source_url'])
        st.caption(str(detail.get('score_source','Goomuse 平台记录')))

def render():
    st.subheader('学习跟进')
    st.write('读取练习结果，核对计划完成情况。日常继续在对话里安排和复盘。')
    source=monitor.source_status();state=worker.running()
    a,b,c=st.columns(3)
    a.metric('后台','运行中' if state.get('running') else '未运行')
    b.metric('Goomuse',STATUS.get(source['status'],'待核对'))
    c.metric('同步记录',len(monitor.events(limit=1000)))
    if source.get('last_success'):st.caption('最近成功同步：'+source['last_success'].replace('T',' ')[:19]+' · 每 10 分钟检查')
    if source.get('error'):st.info(source['error'])
    coverage=db.meta('learning_coverage') or {}
    for note in coverage.get('notes',[]):st.caption(note)
    controls=st.columns(3)
    if controls[0].button('连接 Goomuse',key='learning_connect'):connection_dialog()
    if controls[1].button('立即同步',disabled=not state.get('connected'),key='learning_sync'):
        try:worker.rpc('sync');st.info('已请求后台同步，稍后刷新状态。')
        except AppError as e:st.error(str(e))
    if controls[2].button('刷新状态',key='learning_refresh'):st.rerun()
    with st.expander('后台与通知设置'):
        st.caption('关闭网页后后台继续运行；Mac 休眠、关机或后台退出时暂停。重启后需重新连接，不保存密码。')
        x,y,z=st.columns(3)
        if x.button('启动后台',disabled=state.get('running'),key='learning_start'):
            try:worker.ensure_started();st.rerun()
            except AppError as e:st.error(str(e))
        if y.button('断开 Goomuse',disabled=not state.get('connected'),key='learning_disconnect'):
            worker.rpc('disconnect');st.rerun()
        if z.button('停止后台',disabled=not state.get('running'),key='learning_stop'):
            worker.rpc('stop');st.rerun()
        pref=db.meta('learning_preferences') or {}
        quiet=st.slider('跟进通知的夜间静默时段',0,23,(int(pref.get('quiet_end',8)),int(pref.get('quiet_start',23))),
                        help='例如 8–23 表示只在 08:00–23:00 生成新的跟进通知。')
        if st.button('保存通知时段'):
            db.meta('learning_preferences',{**pref,'quiet_end':quiet[0],'quiet_start':quiet[1],'enabled':True});st.success('已保存。')
        st.write('iPhone 提醒')
        st.caption('需先授权苹果提醒事项并选择 iCloud。启用后，后台会同步已确认的计划，并在完成后更新提醒。')
        from time_partner.planner.time_reminders import render as reminders
        reminders()
    st.markdown('**正在跟进的计划**')
    rules=monitor.task_rules()
    active=[r for r in rules if r['plan_state']=='confirmed']
    if active:
        st.dataframe([{'任务':r['title'],'题型':KINDS[r['kind']],'完成标准':monitor.CRITERIA[r['criterion']],
                       '进度':f"{r['matched']}/{r['quantity']}",'状态':STATE.get(r['state'],r['state']),
                       '截止':r['end_at']} for r in active],hide_index=True,width='stretch')
    else:st.caption('还没有已确认的跟进计划。可以在聊天里说“今晚写一篇邮件，提交后帮我记录完成”。')
    with st.expander('为已有任务设置完成标准'):
        tasks=[t for t in db.rows('tasks') if t['status']!='done']
        if tasks:
            task=st.selectbox('任务',tasks,format_func=lambda t:t['title'],key='learning_task')
            kind=st.selectbox('对应题型',list(KINDS),format_func=KINDS.get,key='learning_kind')
            criterion=st.selectbox('完成标准',list(monitor.CRITERIA),format_func=monitor.CRITERIA.get,key='learning_criterion')
            st.caption('邮件/学术讨论按独立文章计数；听后复述按同一轮中的不同句子计数；模考按已交卷场次计数。')
            quantity=st.number_input('数量',1,100,1,key='learning_quantity')
            question=st.text_input('限定题目编号（可留空）',key='learning_question',help='例如 em-009、ad-006、L66_s1、mock-4')
            if st.button('保存跟进标准',key='learning_rule_save'):
                try:monitor.set_rule(task['id'],kind,criterion,int(quantity),question);st.success('已保存；任务进入已确认计划后开始核对新记录。')
                except AppError as e:st.error(str(e))
        else:st.caption('先在对话里生成并确认一份计划。')
    st.markdown('**练习记录与对比**')
    show_learning_comparison()

