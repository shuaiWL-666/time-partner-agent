"""Real data entry, planning and visual comparisons inside Chatbox."""
from datetime import date,datetime,timedelta
import json

import altair as alt
import pandas as pd
import streamlit as st

from time_partner.shared.core import AppError,public_error
from time_partner.shared import storage
from time_partner.agent import time_agent as agent
from time_partner.shared import time_store as db

PAGES=['今天','目标与计划','复盘与趋势','资料库','学习跟进']


def number(value):
    return '' if value is None else str(value)


def minutes(value):
    return '未记录' if value is None else f'{value:g} 分钟'


def show_sources(hits):
    for h in hits:
        with st.expander(f"[{h['citation']}] {h['source']} · {h['location']}"):
            st.write(h['text'])
            if h['url']:st.link_button('查看来源',h['url'])


def overview():
    today=db.now().date()
    left,right=st.columns(2)
    start=left.date_input('开始日期',today-timedelta(days=6),key='ta_start')
    end=right.date_input('结束日期',today,max_value=today,key='ta_end')
    stats=agent.statistics(start,end)
    days=(end-start).days+1
    previous=agent.statistics(start-timedelta(days=days),start-timedelta(days=1))
    a,b,c,d=st.columns(4)
    a.metric('已确认计划',minutes(stats['planned_minutes']))
    b.metric('已记录实际投入',minutes(stats['actual_minutes']))
    c.metric('明确报告完成的任务',str(stats['done_tasks']))
    d.metric('记录完整的日期',f"{stats['closed_days']} / {stats['days']}")
    st.caption('计划来自已确认的排程；实际来自对话、手工、计时或 CSV 记录。空白表示未知，未登记的日期不会补成 0。完成数只统计你明确报告完成的任务。')
    if not stats['records'] and not stats['blocks'] and not stats['closed_days']:
        st.info('还没有计划或实际用时数据。返回对话，直接告诉 Agent 做了什么、用了多久，就能留下记录并生成对比。')
    else:
        daily=pd.DataFrame(stats['daily']).melt(id_vars=['日期','记录完整'],value_vars=['计划分钟','已记录分钟'],var_name='类别',value_name='分钟')
        daily['日期']=pd.to_datetime(daily['日期'])
        st.markdown('**每天：计划与实际**')
        chart=alt.Chart(daily).mark_bar().encode(x=alt.X('日期:T',title='日期'),y=alt.Y('分钟:Q',title='分钟'),
            xOffset='类别:N',color=alt.Color('类别:N',scale=alt.Scale(range=['#b6bac5','#4f46e5'])),
            tooltip=['日期:T','类别:N','分钟:Q','记录完整:N']).properties(height=260)
        st.altair_chart(chart,width='stretch')
        st.markdown('**各方向的投入分配**')
        allocation=pd.DataFrame(stats['domains']).melt(id_vars=['方向'],value_vars=['计划分钟','已记录分钟'],var_name='类别',value_name='分钟')
        st.altair_chart(alt.Chart(allocation).mark_bar().encode(y=alt.Y('方向:N',title=None),x='分钟:Q',yOffset='类别:N',
            color=alt.Color('类别:N',scale=alt.Scale(range=['#b6bac5','#4f46e5'])),tooltip=['方向','类别','分钟']).properties(height=250),width='stretch')
    st.markdown('**与前一个等长周期比较**')
    st.dataframe([{'周期':f"{s['start']} 至 {s['end']}",'已记录分钟':s['actual_minutes'],'记录条数':s['records'],
                   '完整天数':s['closed_days'],'总天数':s['days'],'明确完成任务':s['done_tasks']} for s in [previous,stats]],hide_index=True,width='stretch')
    if previous['closed_days']!=previous['days'] or stats['closed_days']!=stats['days']:
        st.caption('两期记录尚不完整，只对比已记录数据，不据此判断效率提高或下降。')
    goals=db.rows('goals');labels={g['id']:g['title'] for g in goals}
    st.markdown('**目标指标的变化**')
    goal_id=st.selectbox('查看一个目标',list(labels),format_func=labels.get,key='ta_metric_goal')
    goal=next(g for g in goals if g['id']==goal_id)
    measures=db.rows('measures','WHERE goal_id=? ORDER BY day,created',(goal_id,))
    if measures:
        frame=pd.DataFrame(measures);frame['day']=pd.to_datetime(frame['day'])
        chart=alt.Chart(frame).mark_line(point=True).encode(x=alt.X('day:T',title='记录日期'),y=alt.Y('value:Q',title=goal['unit'] or '数值',scale=alt.Scale(zero=False)),tooltip=['day:T','value:Q','note:N'])
        if goal['target'] is not None:
            chart=chart+alt.Chart(pd.DataFrame({'目标':[goal['target']]})).mark_rule(color='#e08b36',strokeDash=[5,4]).encode(y='目标:Q')
        st.altair_chart(chart.properties(height=230).interactive(),width='stretch')
    else:st.caption('还没有带日期的实际指标记录。可在「记录」添加测验分数或同一口径的成果数量；不同指标不混在一条曲线上。')
    with st.expander('查看图表的原始记录'):
        st.dataframe(stats['logs'],hide_index=True,width='stretch')
        st.download_button('下载本次统计及原始记录',json.dumps(stats,ensure_ascii=False,indent=2),'time-statistics.json','application/json')


def goals_tasks(get_client):
    profile=db.meta('toefl_profile')
    if profile:
        a,b,c=st.columns(3)
        a.metric('托福听力 · 用户自报',profile['listening']);b.metric('托福阅读 · 用户自报',profile['reading'])
        c.write('口语：'+profile['speaking']+'\n\n写作：'+profile['writing'])
        st.write('重点练习：'+'、'.join(profile['focus']))
        st.caption('成绩量表、考试日期及目标分数尚未提供。以上为本次自报现状，不是测验历史曲线。')
    goals=db.rows('goals');lookup={g['id']:g for g in goals}
    with st.expander('编辑目标、期限与时间预算',expanded=False):
        gid=st.selectbox('目标',list(lookup),format_func=lambda k:lookup[k]['title'],key='ta_goal_edit')
        goal=lookup[gid]
        with st.form('ta_goal_form_'+gid):
            title=st.text_input('目标名称',goal['title'])
            domain=st.selectbox('方向',db.DOMAINS,index=db.DOMAINS.index(goal['domain']))
            deadline=st.text_input('截止日期（未知留空）',goal['deadline'] or '',placeholder='YYYY-MM-DD')
            budget=st.text_input('每周计划投入分钟（未知留空）',number(goal['weekly_minutes']))
            x,y,z=st.columns(3)
            baseline=x.text_input('指标起点（可选）',number(goal['baseline']))
            target=y.text_input('目标值（可选）',number(goal['target']))
            unit=z.text_input('指标名称与单位',goal['unit'],placeholder='例如：托福阅读分数')
            details=st.text_area('现状、要求和补充信息',goal['details'])
            if st.form_submit_button('保存目标'):
                db.save_goal({**goal,'title':title,'domain':domain,'deadline':deadline,'weekly_minutes':budget,
                              'baseline':baseline,'target':target,'unit':unit,'details':details,'source':'用户页面填写'})
                st.success('已写入真实数据库。')
    with st.expander('新增目标或独立指标'):
        with st.form('ta_new_goal',clear_on_submit=True):
            new_title=st.text_input('新目标名称')
            new_domain=st.selectbox('所属方向',db.DOMAINS)
            new_unit=st.text_input('指标名称与单位（可空）',placeholder='例如：托福听力分数')
            if st.form_submit_button('新增目标'):
                db.save_goal({'title':new_title,'domain':new_domain,'unit':new_unit,'source':'用户页面填写'});st.rerun()
    st.markdown('**建立下一步行动**')
    with st.form('ta_task_form',clear_on_submit=True):
        goal_id=st.selectbox('对应目标',list(lookup),format_func=lambda k:lookup[k]['title'],key='ta_task_goal')
        title=st.text_input('具体任务',key='ta_task_title',placeholder='写一个可以完成和检查的动作')
        outcome=st.text_input('完成标准',key='ta_task_outcome',placeholder='完成后应该留下什么结果？')
        a,b,c=st.columns(3)
        estimate=a.number_input('预计分钟（用于计划）',min_value=1,max_value=1440,value=30,key='ta_task_estimate')
        priority=b.selectbox('优先级',[1,2,3],index=1,format_func=lambda x:{1:'1 · 高',2:'2 · 中',3:'3 · 低'}[x],key='ta_task_priority')
        deadline=c.text_input('任务截止日期（可空）',placeholder='YYYY-MM-DD',key='ta_task_deadline')
        if st.form_submit_button('保存任务'):
            db.add_tasks([{'goal_id':goal_id,'title':title,'outcome':outcome,'estimate':estimate,'priority':priority,'deadline':deadline}])
            st.success('已保存。预计用时只进入计划，不计作实际学习时间。')
    with st.expander('让 Agent 帮我拆分任务'):
        request=st.text_area('描述你真实准备完成的工作',key='ta_task_request')
        if st.button('生成行动建议',disabled=not request):
            with st.spinner('模型正在拆分行动……'):
                st.session_state.ta_proposals=agent.propose_tasks(request,get_client('时间 Agent · 拆分任务'))
        if st.session_state.get('ta_proposals'):
            st.caption('下面的分钟和优先级是模型建议。编辑并确认后才写入任务；不代表已执行。')
            edited=st.data_editor(pd.DataFrame(st.session_state.ta_proposals),hide_index=True,width='stretch',
                column_config={'goal_id':st.column_config.SelectboxColumn('目标 ID',options=list(lookup))},key='ta_proposal_editor')
            if st.button('确认这些行动并保存'):
                db.add_tasks([{**r,'source':'用户确认的模型行动建议'} for r in edited.to_dict('records')])
                st.session_state.pop('ta_proposals',None);st.success('已保存到任务表。')
    tasks=db.rows('tasks','ORDER BY updated DESC')
    if tasks:
        st.dataframe([{'任务':t['title'],'目标':lookup[t['goal_id']]['title'],'完成标准':t['outcome'],'预计分钟':t['estimate'],
                       '优先级':t['priority'],'截止日期':t['deadline'],'状态':{'todo':'待安排','doing':'进行中','done':'已完成','blocked':'受阻'}[t['status']],'任务 ID':t['id']} for t in tasks],hide_index=True,width='stretch')
        with st.expander('调整任务状态'):
            chosen=st.selectbox('选择任务',[t['id'] for t in tasks],format_func=lambda k:next(t['title'] for t in tasks if t['id']==k))
            state=st.selectbox('新状态',['todo','doing','blocked'],format_func=lambda s:{'todo':'待安排','doing':'进行中','blocked':'受阻'}[s])
            st.caption('完成任务请到「今天」记录区留下实际结果；这里只调整执行状态。')
            if st.button('更新任务状态'):db.update_task(chosen,state);st.rerun()
        with st.expander('修改任务或重新估时'):
            chosen=st.selectbox('修改哪项任务',[t['id'] for t in tasks],format_func=lambda k:next(t['title'] for t in tasks if t['id']==k),key='ta_edit_task')
            original=next(t for t in tasks if t['id']==chosen)
            with st.form('ta_edit_form_'+chosen):
                title=st.text_input('任务名称',original['title'])
                outcome=st.text_input('完成标准',original['outcome'])
                estimate=st.number_input('重新估计分钟',min_value=1.0,max_value=1440.0,value=float(original['estimate']))
                priority=st.selectbox('任务优先级',[1,2,3],index=original['priority']-1)
                deadline=st.text_input('截止日期',original['deadline'] or '')
                if st.form_submit_button('保存任务修改'):
                    db.edit_task({**original,'title':title,'outcome':outcome,'estimate':estimate,'priority':priority,'deadline':deadline})
                    st.success('已保存。既有计划保留原快照，请重新排程并同步提醒来应用修改。')


def plans():
    tasks=[t for t in db.rows('tasks') if t['status'] in {'todo','doing'}]
    if not tasks:st.info('先到「目标与计划」添加真实任务，再排程。')
    labels={t['id']:t['title'] for t in tasks}
    day=st.date_input('安排哪一天',db.now().date()+timedelta(days=1),min_value=db.now().date(),key='ta_plan_day')
    windows=st.text_input('当天实际可用的时段',placeholder='例如 09:00-11:00,14:00-17:00；请排除上课、通勤和休息',key='ta_windows')
    selected=st.multiselect('这次考虑的任务',list(labels),format_func=labels.get,key='ta_plan_tasks')
    buffer=st.number_input('每个时段末尾保留的缓冲分钟',min_value=0,max_value=120,value=10)
    st.caption('按你设置的优先级、截止日期排序。只放入能完整容纳的任务，排不下的会列出来。这是程序排程，尚未确认前不会触发提醒。')
    if st.button('生成计划草案',disabled=not (windows and selected)):
        plan_id,skipped=agent.draft_plan(day,windows,selected,buffer)
        st.session_state.ta_plan=plan_id;st.session_state.ta_skipped=skipped
    candidates=db.rows('plans','WHERE day=? ORDER BY created DESC',(day.isoformat(),))
    if candidates:
        picked=st.selectbox('查看计划版本',[p['id'] for p in candidates],
            format_func=lambda k:next(p['created'][11:19]+' · '+{'draft':'草案','confirmed':'已确认','superseded':'已被新版本替代'}[p['state']] for p in candidates if p['id']==k))
        plan=next(p for p in candidates if p['id']==picked)
        blocks=db.rows('blocks','WHERE plan_id=? ORDER BY start_at',(picked,))
        if blocks:
            from time_partner.planner import time_schedule
            for block in blocks:block['plan_state']=plan['state']
            time_schedule.render_blocks(blocks,key='admin-plan-'+picked)
        if plan['state']=='draft' and st.button('确认这份计划',type='primary'):
            agent.confirm_plan(picked);st.success('已确认并写入数据库。到「目标与计划 → 手机提醒」同步；如替换过旧计划，也请再次同步以取消旧提醒。');st.rerun()
    for item in st.session_state.get('ta_skipped',[]):st.warning(item['title']+'：'+item['reason'])


def record_measure():
    with st.expander('记录分数或成果指标'):
        goals=db.rows('goals');gl={g['id']:g for g in goals}
        with st.form('ta_measure'):
            gid=st.selectbox('指标对应目标',list(gl),format_func=lambda k:gl[k]['title'])
            day=st.date_input('指标的实际日期',db.now().date(),max_value=db.now().date())
            value=st.text_input('实际数值');note=st.text_input('测量方式 / 证据')
            if st.form_submit_button('保存指标'):
                if not gl[gid]['unit']:raise AppError('先在目标设置中写清指标名称和单位，避免混合不同分项成绩。')
                db.add_measure(gid,day,value,note);st.success('已保存。')


def records():
    record_measure()
    tasks=db.rows('tasks');lookup={t['id']:t for t in tasks}
    if not tasks:
        st.info('记录需要对应一个真实任务。请先到「目标与计划」建立任务。')
        return
    st.markdown('**记录一次实际执行**')
    with st.form('ta_log_form',clear_on_submit=True):
        task_id=st.selectbox('执行的任务',list(lookup),format_func=lambda k:lookup[k]['title'],key='ta_log_task')
        day=st.date_input('实际日期',db.now().date(),max_value=db.now().date(),key='ta_log_day')
        duration=st.text_input('实际分钟（不知道就留空）',key='ta_log_minutes')
        outcome=st.text_area('实际完成了什么',key='ta_log_outcome')
        result=st.selectbox('执行结果',['进行中','已完成','受阻'],key='ta_log_result')
        note=st.text_input('打断、困难或偏差原因',key='ta_log_note')
        if st.form_submit_button('保存实际记录'):
            db.save_log(task_id,day,duration,outcome,result,note);st.success('实际记录已保存，图表会据此更新。')
    with st.expander('用计时器记录'):
        timer=db.meta('timer')
        if not timer:
            task=st.selectbox('计时任务',list(lookup),format_func=lambda k:lookup[k]['title'],key='ta_timer_task')
            st.caption('开始后写入数据库；关闭网页仍持续计时。结束时需要核对实际分钟。')
            if st.button('开始计时'):db.meta('timer',{'task_id':task,'start':db.now().isoformat()});st.rerun()
        else:
            began=datetime.fromisoformat(timer['start'])
            stopped=datetime.fromisoformat(timer['stopped_at']) if timer.get('stopped_at') else None
            elapsed=((stopped or db.now())-began).total_seconds()/60
            st.write(f"{lookup[timer['task_id']]['title']} · 开始于 {began.strftime('%m-%d %H:%M')}")
            st.metric('当前经过时间',f'{elapsed:.1f} 分钟')
            if not stopped:
                st.button('刷新计时')
                if st.button('停止计时并核对'):
                    db.meta('timer',{**timer,'stopped_at':db.now().isoformat()});st.rerun()
            if began.date()!=db.now().date():st.info('计时跨天，请停止后按实际日期手工分开记录。')
            value=st.number_input('核对本次实际分钟',min_value=0.0,max_value=1440.0,value=min(1440.0,round(elapsed,2)),key='ta_timer_duration_'+str(timer.get('stopped_at','running')),disabled=not stopped)
            output=st.text_input('本次结果',key='ta_timer_output')
            if st.button('结束并保存计时',disabled=not stopped or began.date()!=db.now().date()):
                db.save_log(timer['task_id'],began.date(),value,output,'进行中',start_at=timer['start'],source='计时后用户核对')
                db.meta('timer',False);st.rerun()
            if st.button('停止计时，不记入实际用时'):db.meta('timer',False);st.rerun()
    with st.form('ta_day_complete'):
        day=st.date_input('核对哪一天的记录',db.now().date(),max_value=db.now().date())
        note=st.text_input('当天补充说明')
        checked=st.checkbox('这一天所有实际投入时间都已登记（确实未投入的方向可记为 0）')
        if st.form_submit_button('标记当天记录完整',disabled=not checked):db.close_day(day,note);st.success('已标记。')
    logs=db.rows('logs','ORDER BY day DESC,created DESC LIMIT 100')
    st.dataframe(logs,hide_index=True,width='stretch')
    if logs:
        with st.expander('补充未知用时 / 修正记录'):
            selected=st.selectbox('选择记录',[l['id'] for l in logs],format_func=lambda k:next(l['day']+' · '+lookup[l['task_id']]['title']+' · '+minutes(l['minutes']) for l in logs if l['id']==k))
            original=next(l for l in logs if l['id']==selected)
            with st.form('ta_correct_log_'+selected):
                duration=st.text_input('修正后的实际分钟（可留空）',number(original['minutes']))
                output=st.text_area('实际成果',original['outcome'])
                note=st.text_input('补充说明 / 修正原因',original['note'])
                if st.form_submit_button('保存记录修正'):
                    db.edit_log(selected,duration,output,note);st.success('已修正；原值保存在审计记录中。');st.rerun()


def review(get_client,local):
    from time_partner.knowledge import time_rag as rag
    from time_partner.knowledge.time_library import trace_info,show_trace
    config=rag.retrieval_config();state=rag.index_status()
    st.markdown('### 和 Agent 一起复盘')
    st.caption('回答会结合检索片段、你的目标和实际记录。右侧来源区可以检查它看到了什么。')
    with st.expander('复盘日期与检索方式'):
        a,b=st.columns(2)
        start=a.date_input('复盘开始',db.now().date()-timedelta(days=6),key='ta_review_start')
        end=b.date_input('复盘结束',db.now().date(),max_value=db.now().date(),key='ta_review_end')
        st.caption(f"当前：{'语义向量检索' if config['mode']=='vector' else '文本检索'} · 最多 {config['top_k']} 块。到「资料库 → 检索实验」调整参数。")
    if config['mode']=='vector' and not state['ready']:
        st.warning('向量索引尚未更新。请到资料库完成建库，或明确切换为文本检索。')
    question=st.text_area('这次想讨论什么？',placeholder='根据 LMI 方法，我该怎样安排短文填空练习？或者：这周哪些任务的实际投入偏离计划？',key='ta_question',height=100)
    if st.button('检索资料并与 Agent 讨论',disabled=not question,type='primary'):
        with st.spinner('检索资料，读取实际记录，再生成建议……'):
            hits=agent.search(question,local,config['mode']=='vector',config['top_k'],config['min_score'])
            trace=trace_info(hits,config)
            answer=agent.consult(question,start,end,get_client('时间 Agent · 复盘与建议'),hits,trace)
        st.session_state.ta_answer=answer;st.session_state.ta_sources=hits;st.session_state.ta_trace=trace
    if st.session_state.get('ta_answer'):
        left,right=st.columns([1.5,1],gap='large')
        with left:
            with st.chat_message('assistant'):st.markdown(st.session_state.ta_answer)
        with right:
            st.markdown('**本次检索依据**')
            hits=st.session_state.get('ta_sources',[])
            trace=st.session_state.get('ta_trace')
            if trace:show_trace(trace,hits)
            else:show_sources(hits)
    with st.expander('过去的复盘'):
        reviews=db.rows('reviews','ORDER BY created DESC LIMIT 15')
        if not reviews:st.caption('开始一次讨论后，回答与来源会保存在这里。')
        for r in reviews:
            st.markdown(f"**{r['created'][:16]} · {r['question']}**")
            st.write(r['answer']);st.caption('实际调用模型：'+r['model'])
            saved=json.loads(r['stats']);hits=json.loads(r['sources'])
            if saved.get('rag_trace'):show_trace(saved['rag_trace'],hits)
            elif hits:show_sources(hits)


def go(page,sub=None):
    st.session_state.ta_page=page
    if sub:st.session_state.ta_plan_view=sub


def today():
    day=db.now().date();stats=agent.statistics(day,day)
    with st.container(key='time_today_metrics'):
        a,b,c=st.columns(3)
    a.metric('今天的计划',minutes(stats['planned_minutes']))
    b.metric('已记录投入',minutes(stats['actual_minutes']))
    c.metric('明确完成',f"{stats['done_tasks']} 项")
    st.markdown('### 今天要做什么')
    blocks=stats['blocks']
    if blocks:
        for block in sorted(blocks,key=lambda b:b['start_at']):
            with st.container(border=True):
                st.markdown(f"**{block['start_at'][11:16]}–{block['end_at'][11:16]} · {block['title']}**")
                st.caption(block['outcome'])
        st.button('调整计划',on_click=go,args=('目标与计划','排时间'))
    else:
        with st.container(border=True):
            st.markdown('**先安排一项你真正要完成的事。**')
            st.write('已有目标和托福现状。补一项具体行动和可用时间，就能生成计划。')
            st.button('去建立任务与计划',type='primary',on_click=go,args=('目标与计划','任务与目标'))
    with st.expander('记录一次练习 / 工作'):
        records()
    st.caption('实际用时来自你的记录；尚未记录的日期保持未知。趋势和周期对比在「复盘与趋势」。')


def render(chat,make_client,refresh_usage):
    from time_partner.knowledge import time_rag as rag
    from time_partner.knowledge.time_library import library
    db.initialize()
    old=st.session_state.get('ta_page')
    migrations={'总览与对比':'复盘与趋势','目标与任务':'目标与计划','计划':'目标与计划','记录':'今天','复盘对话':'复盘与趋势','资料与数据':'资料库','iPhone 提醒':'目标与计划'}
    if old in migrations:
        st.session_state.ta_page=migrations[old]
        if old in {'计划','iPhone 提醒'}:st.session_state.ta_plan_view='排时间' if old=='计划' else '手机提醒'
        if old=='复盘对话':st.session_state.ta_reflect_view='与 Agent 复盘'
    st.button('← 返回对话',key='ta_return_chat',on_click=lambda:st.session_state.update(ta_surface='chat',nav='时间管理',_workspace='时间管理'))
    st.markdown('<style>.st-key-time_navigation [role="radiogroup"]{gap:8px; margin:10px 0 24px}.st-key-time_navigation [data-testid="stRadio"] label{padding:9px 15px; border:1px solid #e1e3ea; border-radius:9px; margin:0!important}.st-key-time_navigation label:has(input:checked){background:#efefff; border-color:#bcb6ef}.rag-flow{display:flex;flex-wrap:wrap;align-items:center;gap:10px;font-size:13px;color:#616779;margin:10px 0 24px}.rag-flow span{padding:8px 11px;background:#f5f5fa;border-radius:6px}.rag-flow b{color:#aaa}div[data-testid="stMetric"]{padding:12px 0}div[data-testid="stMetricValue"]{font-size:1.7rem}</style>',unsafe_allow_html=True)
    st.markdown('<style>@media(max-width:640px){.st-key-time_navigation [role="radiogroup"]{display:grid!important;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px}.st-key-time_navigation label{width:100%!important;box-sizing:border-box}.st-key-time_today_metrics [data-testid="stHorizontalBlock"]{flex-wrap:nowrap!important;gap:12px}.st-key-time_today_metrics [data-testid="stColumn"]{min-width:0!important;width:calc(33.33% - 8px)!important;flex:1 1 0!important}.st-key-time_today_metrics [data-testid="stMetricValue"]{font-size:1.35rem!important}.st-key-time_today_metrics [data-testid="stMetricLabel"] p{font-size:.8rem}}</style>',unsafe_allow_html=True)
    st.markdown('<div class="eyebrow">LMI · PERSONAL PRODUCTIVITY</div>',unsafe_allow_html=True)
    st.title('时间 Agent · 后台')
    st.caption('这里管理资料、参数和数据；日常记录与目标沟通在前台对话完成。')
    def record(event):
        event.update(chat_id=chat['id'],action_id=event['id']);storage.save_usage(event);refresh_usage()
    local=agent.LocalClient(on_usage=record)
    def get_client(purpose):return make_client(purpose)
    with st.container(key='time_navigation'):
        page=st.radio('时间管理工作区',PAGES,horizontal=True,key='ta_page',label_visibility='collapsed')
    try:
        if page=='今天':today()
        elif page=='目标与计划':
            sub=st.radio('计划操作',['任务与目标','排时间','手机提醒'],horizontal=True,key='ta_plan_view',label_visibility='collapsed')
            if sub=='任务与目标':goals_tasks(get_client)
            elif sub=='排时间':plans()
            else:
                from time_partner.planner.time_reminders import render as reminders
                reminders()
        elif page=='复盘与趋势':
            sub=st.radio('复盘操作',['数据对比','与 Agent 复盘'],horizontal=True,key='ta_reflect_view',label_visibility='collapsed')
            if sub=='数据对比':overview()
            else:review(get_client,local)
        elif page=='资料库':library(local,get_client)
        elif page=='学习跟进':
            from time_partner.learning.learning_page import render as learning
            learning()
    except Exception as error:st.error(public_error(error))
