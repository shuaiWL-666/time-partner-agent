"""One conversation as the daily interface; management controls live behind one button."""
from datetime import timedelta
import json
import altair as alt
import pandas as pd
import streamlit as st

from time_partner.shared.core import GPTClient,public_error
from time_partner.ui.model_settings import render_fields,provider_label
from time_partner.shared import storage
from time_partner.shared.usage import summarize,money
from time_partner.agent import time_agent as agent
from time_partner.shared import time_store as db
from time_partner.agent import time_dialogue as dialogue


def open_admin():st.session_state.update(ta_surface='admin',nav='时间管理',_workspace='时间管理')
def open_reminders():
    open_admin();st.session_state.update(ta_page='目标与计划',ta_plan_view='手机提醒')
def queue(text):st.session_state.ta_send=text


def switch_workspace(view):
    st.session_state['time-workspace-view']=view
    st.session_state.ta_agent_open=False
    st.query_params['view']='reflections' if view=='心得卡' else 'calendar'


def pending_plan_controls(cid):
    """Adopt the exact visible proposal through the same transactional tools, no LLM."""
    state=dialogue.state_for(cid)
    key='pending_week_plan' if state.get('pending_week_plan') else 'pending_plan'
    pid=state.get(key)
    if not pid:return
    from time_partner.planner import time_calendar; from time_partner.planner import time_week_plan
    if key=='pending_week_plan':
        plan=time_week_plan.get(pid)
        blocks=time_calendar.week_blocks(pid)
    else:
        plans=db.rows('plans','WHERE id=?',(pid,));plan=plans[0] if plans else None
        blocks=db.rows('blocks','WHERE plan_id=? ORDER BY start_at',(pid,))
    if not plan or plan['state']!='draft':return
    with st.container(key='agent-plan-actions'):
        preview,accept=st.columns([3,2])
        with preview.expander(f'待确认草案 · {len(blocks)} 项'):
            st.caption('创建于 '+plan['created'][:16].replace('T',' '))
            for b in sorted(blocks,key=lambda b:b['start_at']):
                st.write(f"{b['start_at'][5:16].replace('T',' ')}–{b['end_at'][11:16]} · {b['title']}")
        if accept.button('确认应用到时间表',key='float-accept-'+pid,type='primary',width='stretch'):
            try:
                with db.connect() as conn:
                    latest=dialogue.state_for(cid)
                    if latest.get('inflight'):raise __import__('time_partner.shared.core', fromlist=['*']).AppError('当前消息正在处理，请等回复结束后再确认。')
                    if latest.get(key)!=pid:raise __import__('time_partner.shared.core', fromlist=['*']).AppError('草案已经更新，请查看最新版本再确认。')
                    if key=='pending_week_plan':time_week_plan.confirm(pid)
                    else:agent.confirm_plan(pid)
                    latest.pop(key,None)
                    conn.execute('UPDATE conversations SET state=?,updated=? WHERE id=?',(json.dumps(latest,ensure_ascii=False),db.now().isoformat(),cid))
                    dialogue.message(conn,cid,'assistant',f'已确认应用这份草案，共 {len(blocks)} 项安排。时间表已更新。',{'kind':'plan_applied','reply_source':'system','plan_id':pid})
                st.rerun()
            except Exception as error:st.error(public_error(error))


class SharedChatClient:
    """Validate lazily so even a missing key leaves the user's message in history."""
    def __init__(self,config,on_usage):
        self.config=config;self.on_usage=on_usage;self.client=None
    def complete(self,*args,**kwargs):
        if self.client is None:self.client=GPTClient(self.config,on_usage=self.on_usage)
        return self.client.complete(*args,**kwargs)
    def agent_reply(self,*args,**kwargs):
        if self.client is None:self.client=GPTClient(self.config,on_usage=self.on_usage)
        return self.client.agent_reply(*args,**kwargs)


def close_settings():st.session_state.time_settings_open=False


@st.dialog('统一模型设置',on_dismiss=close_settings)
def connection_dialog():
    config=render_fields()
    st.caption('密钥自动保存到 Mac 钥匙串。关闭设置、刷新页面或重启后继续使用，直到你主动修改或清除。')
    if st.button('检查密钥与模型',key='time_check_connection'):
        try:
            access=GPTClient(config).check_access()
            if access['selected_model_listed']:st.success('密钥验证通过，所选模型在可见列表中。尚未测试生成。')
            else:st.warning('密钥验证通过，但所选模型未出现在列表中，请核对模型权限。')
        except Exception as error:st.error(public_error(error))
    if st.button('返回对话',key='time_close_settings',type='primary'):
        close_settings();st.rerun()


def charts(start,end):
    stats=agent.statistics(start,end)
    if not stats['records'] and not stats['blocks'] and not stats['closed_days']:
        st.caption('这段时间还没有实际记录。你可以直接告诉我做了什么、用了多久。');return
    frame=pd.DataFrame(stats['daily']).melt(id_vars=['日期','记录完整'],value_vars=['计划分钟','已记录分钟'],var_name='类别',value_name='分钟')
    frame['日期']=pd.to_datetime(frame['日期'])
    st.altair_chart(alt.Chart(frame).mark_bar().encode(x=alt.X('日期:T',title=None),y=alt.Y('分钟:Q',title='分钟'),
        xOffset='类别:N',color=alt.Color('类别:N',scale=alt.Scale(range=['#bbbfd0','#6558d3'])),tooltip=['日期:T','类别','分钟','记录完整']).properties(height=210),width='stretch')
    allocation=pd.DataFrame(stats['domains']).melt(id_vars=['方向'],value_vars=['计划分钟','已记录分钟'],var_name='类别',value_name='分钟')
    st.altair_chart(alt.Chart(allocation).mark_bar().encode(y=alt.Y('方向:N',title=None),x='分钟:Q',yOffset='类别:N',color=alt.Color('类别:N',scale=alt.Scale(range=['#bbbfd0','#6558d3'])),tooltip=['方向','类别','分钟']).properties(height=180),width='stretch')
    st.caption('空白表示未知；实际用时只取自你报告的记录。')
    from datetime import date
    first=date.fromisoformat(str(start));last=date.fromisoformat(str(end));days=(last-first).days+1
    previous=agent.statistics(first-timedelta(days=days),first-timedelta(days=1))
    st.markdown('**与前一个等长周期比较**')
    st.dataframe([{'日期':s['start']+' — '+s['end'],'已记录分钟':s['actual_minutes'],'记录条数':s['records'],
        '未知用时条数':s['unknown_duration'],'完整记录天数':s['closed_days']} for s in [previous,stats]],hide_index=True,width='stretch')
    st.caption('这里只比较已记录数据，记录不完整时不能据此判断效率变化。')
    with st.expander('实际产出与目标进展'):
        st.dataframe([{'日期':r['day'],'事项':r['title'],'产出':r['outcome'],'备注':r['note']} for r in stats['logs']],hide_index=True,width='stretch')
        for goal in db.rows('goals'):
            measures=db.rows('measures','WHERE goal_id=? ORDER BY day,created',(goal['id'],))
            if measures:
                frame=pd.DataFrame(measures);frame['day']=pd.to_datetime(frame['day'])
                st.caption(goal['title']+' · '+(goal['unit'] or '已登记指标'))
                st.altair_chart(alt.Chart(frame).mark_line(point=True).encode(x='day:T',y=alt.Y('value:Q',scale=alt.Scale(zero=False)),tooltip=['day:T','value:Q','note:N']).properties(height=160),width='stretch')


def render_body(body,cid,mid):
    if body.get('withdrawn'):
        st.caption('这条旧回复的理解有误，已撤回其目标提取，不再作为后续依据。')
        return
    kind=body.get('kind')
    if kind=='reflection_saved':st.success('心得卡已保存，可以在上方「心得卡」中查看。')
    if kind=='calendar_saved':
        receipt=body['receipt']
        if receipt.get('status')=='already_present':st.caption('这些安排已在时间表中，没有重复添加。')
        else:
            st.success('已保存到时间表，无需再次确认。')
            for item in receipt.get('added',[]):st.write(item['start_at'][11:16]+'–'+item['end_at'][11:16]+' · '+item['title'])
    for i,card in enumerate(body.get('cards',[])):render_body(card,cid,f'{mid}-{i}')
    for error in body.get('tool_errors',[]):st.caption('记录核对：'+error)
    if body.get('retrieval_error'):st.caption(body['retrieval_error'])
    if kind=='goal_proposal':
        with st.container(border=True):
            st.markdown('**整理出的目标 · 待你核对**')
            labels={'goal_outcome':'希望达到','deadline':'时间要求','why':'原因'}
            goals={g['id']:g['title'] for g in db.rows('goals')}
            for p in body['proposals']:st.write(f"{goals.get(p['goal_id'],'')} / {labels[p['field']]}：{p['value']}")
            if dialogue.state_for(cid).get('proposed_goals')==body['proposals']:
                st.button('记住这个目标',key='remember-'+mid,on_click=queue,args=('确认目标',))
    if kind=='goal' and body.get('facts'):
        with st.expander('已记住的目标'):
            labels={'goal_outcome':'希望达到','deadline':'时间要求','why':'对你的意义'}
            for k,v in body['facts'].items():st.write(f"**{labels.get(k,k)}**：{v if v is not None else '暂时未定'}")
    if kind=='plan':
        from time_partner.planner import time_schedule
        plans=db.rows('plans','WHERE id=?',(body['plan_id'],))
        blocks=db.rows('blocks','WHERE plan_id=? ORDER BY start_at',(body['plan_id'],))
        for block in blocks:block['plan_state']=plans[0]['state'] if plans else body.get('state','draft')
        if blocks:time_schedule.render_blocks(blocks,key='plan-'+mid)
        state=dialogue.state_for(cid)
        if state.get('pending_plan')==body['plan_id']:
            st.button('采用这份计划',key='accept-'+mid,on_click=queue,args=('确认计划',))
        st.caption('确认后后台会跟进；手机提醒须先在设置中启用。')
        if body.get('suggested_estimates'):st.caption('行动和预计时长为草案建议，确认后才计入正式计划。')
    if kind=='chart':charts(body['chart_start'],body['chart_end'])
    if kind=='week_plan':
        from time_partner.planner import time_week_plan
        plan=time_week_plan.get(body['plan_id'])
        if plan:
            st.markdown('**可调整周计划 · '+{'draft':'待确认','confirmed':'已采用','superseded':'已替代'}.get(plan['state'],plan['state'])+'**')
            st.caption('已补为可直接拖动的建议钟点；不合适可以移动或拉伸，采用后生效。')
            from time_partner.planner import time_calendar; from time_partner.planner import time_schedule
            blocks=time_calendar.week_blocks(body['plan_id'])
            if blocks:time_schedule.render_blocks(blocks,key='week-calendar-'+mid)
            if plan['state']=='draft' and dialogue.state_for(cid).get('pending_week_plan')==body['plan_id']:
                st.button('采用这份时段周计划',key='week-'+mid,on_click=queue,args=('采用这份时段周计划',))
    if kind=='productivity_insight':
        insight=body['insight']
        with st.container(border=True):
            st.markdown('**可能值得保留的高回报活动 · 一起核对**')
            st.write(insight['activity']);st.write('为什么值得尝试：'+insight['rationale'])
            st.write('下次怎么观察：'+insight['next_observation'])
            st.caption('这是待讨论的做法；少量记录不能证明它一定更有效。')
            if dialogue.state_for(cid).get('proposed_insight',{}).get('id')==insight['id']:
                st.button('保留这条复盘做法',key='insight-'+mid,on_click=queue,args=('保留这条复盘做法',))
    if kind=='schedule':
        from time_partner.planner import time_schedule
        with st.expander('查看时间表',expanded=True):time_schedule.render(key='schedule-'+mid,day=body['day'],view=body['view'])
    if kind=='learning_progress':
        from time_partner.learning.learning_page import show_learning_comparison
        with st.expander('查看练习记录与对比',expanded=True):show_learning_comparison('progress-'+mid)
    if kind=='learning_rule':
        from time_partner.learning.goomuse_sync import KINDS
        from time_partner.learning import learning_monitor
        r=body['rule']
        st.caption('完成标准：'+KINDS[r['kind']]+' · '+learning_monitor.CRITERIA[r['criterion']]+f" · {r['quantity']} 条；计划确认后核对新记录。")
    if kind=='reminders':
        st.caption('计划采用后，可同步到 iPhone 提醒事项。首次需要系统权限和 iCloud；同步后仍需核对手机送达。')
        st.button('设置手机提醒',key='reminders-'+mid,on_click=open_reminders)
    if kind=='record':
        record=body.get('receipt')
        if record:
            value='用时待补' if record['minutes'] is None else f"{record['minutes']:g} 分钟"
            st.caption(f"记录回执：{record['day']} · {record['title']} · {value}")
        st.button('看看这周的投入对比',key='chart-'+mid,on_click=queue,args=('看看这周的投入对比',))
    if body.get('sources'):
        with st.expander('参考了哪些资料'):
            for h in body['sources']:
                st.markdown(f"**[{h['citation']}] {h['source']} · {h['location']}**")
                st.text(h['text'])
                if h.get('source_kind'):st.caption(h['source_kind']+' · 版本 '+h.get('version',''))
                if h.get('url'):st.link_button('查看原始出处',h['url'],key=f"source-{mid}-{h['citation']}")
    if body.get('tool_trace') or body.get('method_sources'):
        with st.expander('本次参考与操作'):
            if body.get('method_sources'):st.caption('方法概览：LMI 公开纲要的中文摘要，完整教材尚未提供。')
            labels={'save_reflection_card':'保存心得卡','save_calendar_tasks':'保存已接受的日程任务','search_lmi_knowledge':'检索 LMI 资料','search_knowledge':'检索参考资料','get_source_excerpt':'查看原文上下文',
                'propose_goal_updates':'整理待核对目标','record_activity':'保存或更正实际记录','draft_plan':'生成计划草案',
                'show_comparison':'查询真实数据并生成对比','open_reminder_setup':'展示手机提醒入口',
                'get_learning_progress':'核对同步记录与完成情况','find_learning_feedback':'查找练习反馈','track_learning_task':'设置完成证据'}
            for step in body.get('tool_trace',[]):
                st.caption(('✓ ' if step['ok'] else '未完成 · ')+labels.get(step['tool'],step['tool']))
    events=body.get('usage',[])
    models=list(dict.fromkeys(e.get('model','未知') for e in events if 'embed' not in e.get('operation','')))
    if models:st.caption('本次实际调用：'+' · '.join(models))
    elif body.get('reply_source')=='system':st.caption('系统操作回执')
    if events:
        total=summarize(events)
        st.caption(f"本次调用 {len(events)} 次 · 已知输入 {total['input_tokens']:,} / 输出 {total['output_tokens']:,} token · {'费用待核对' if total['unknown_costs'] else 'API 费用估算 '+money(total['estimated_usd'])}")
        if total['unknown_usage']:st.caption(f"其中 {total['unknown_usage']} 次未返回完整用量。")


def render(config):
    from time_partner.planner import time_calendar; from time_partner.planner import time_schedule
    cid=dialogue.current_conversation()
    st.markdown("""<style>
    .block-container{max-width:1600px!important;padding:1.2rem 2rem 2rem!important}
    h1{font-size:1.6rem!important}
    .st-key-agent-float{position:fixed!important;right:24px;bottom:20px;width:640px!important;height:520px;max-width:calc(100vw - 32px);z-index:1000;background:white;border:1px solid #d9dfeb;border-radius:18px;padding:16px;box-shadow:0 12px 50px #202c4930;gap:10px!important;overflow:hidden}
    .st-key-agent-float > div{flex-shrink:0!important}
    .st-key-agent-float > div:has(> .st-key-agent-history){flex:1 1 0!important;height:0!important;min-height:80px!important;overflow:hidden!important}
    .st-key-agent-history{height:100%!important;min-height:0!important;overflow:auto!important;overscroll-behavior:contain}
    .st-key-agent-selection{background:#eff5ff;border-radius:9px;padding:8px 12px;font-size:13px;overflow-wrap:anywhere}
    .st-key-agent-history [data-testid="stChatMessage"]{padding:.5rem!important;background:transparent}
    .st-key-agent-history p{font-size:14px}
    .st-key-agent-launch{position:fixed;right:25px;bottom:20px;z-index:999;width:auto!important;min-width:0!important}
    </style>""",unsafe_allow_html=True)
    st.session_state.setdefault('time-workspace-view','心得卡' if st.query_params.get('view')=='reflections' else '计划表')
    view=st.session_state['time-workspace-view']
    title,settings,admin=st.columns([5,1.5,1.5])
    title.title('我的计划表' if view=='计划表' else '心得卡')
    db.meta('workspace_view:'+cid,view)
    if settings.button('模型设置',key='time_model_settings'):st.session_state.time_settings_open=True
    admin.button('后台管理',key='ta_open_admin',on_click=open_admin)
    with st.container(key='workspace-switch'):
        calendar_tab,cards_tab,_=st.columns([1.4,1.4,7])
        calendar_tab.button('计划表',key='switch-calendar',type='primary' if view=='计划表' else 'secondary',width='stretch',on_click=switch_workspace,args=('计划表',))
        cards_tab.button('心得卡',key='switch-reflections',type='primary' if view=='心得卡' else 'secondary',width='stretch',on_click=switch_workspace,args=('心得卡',))
    if st.session_state.get('time_settings_open'):connection_dialog()
    if view=='心得卡':
        from time_partner.journal import time_reflections
        time_reflections.render(cid)
    else:time_schedule.workspace(cid)
    if not st.session_state.get('ta_agent_open') and not st.session_state.get('ta_send'):
        with st.container(key='agent-launch'):
            if st.button('✦ 打开 Agent',type='primary',key='open-agent'):
                st.session_state.ta_agent_open=True;st.rerun()
        return
    with st.container(key='agent-float'):
        heading,close=st.columns([5,1])
        heading.markdown('<div data-float-drag><strong>时间伙伴</strong><div style="font-size:11px;color:#8490a5;margin-top:3px">拖动标题栏 · 右下角缩放</div></div>',unsafe_allow_html=True)
        if close.button('✕',key='close-agent',help='收起对话窗口'):
            st.session_state.ta_agent_open=False;st.rerun()
        selected=time_calendar.selected_context(cid) if view=='计划表' else {}
        if view=='心得卡':
            from time_partner.journal import time_reflections
            reflection=time_reflections.get(db.meta('reflection_selection:'+cid))
            if reflection:st.caption('正在聊这张心得 · '+reflection['day']+' · '+reflection['title'])
        if selected:
            block=selected.get('block')
            if block:
                display=next((a for a in selected.get('actuals',[]) if a['id']==selected.get('actual_id')),block)
                from html import escape
                label=('实际记录 · ' if selected.get('actual_id') else '已选中 · ')+block['title']+' · '+display['start_at'][:16].replace('T',' ')+' — '+display['end_at'][11:16]+(' · '+block['priority']['importance']+str(block['priority']['rank']) if block.get('priority') else '')
                st.markdown('<div class="st-key-agent-selection">'+escape(label)+'</div>',unsafe_allow_html=True)
            else:st.caption('已选日期：'+selected.get('day',''))
            if st.button('取消选中',key='clear-calendar-selection'):
                time_calendar.select_context(cid,{});st.rerun()
        st.caption(f'{config.model} · 选中内容随你的下一条消息发给 Agent')
        chat_history=st.container(height=230,key='agent-history')
        with chat_history:
            messages=dialogue.history(cid)
            for item in messages[-30:]:
                body=json.loads(item['body'])
                if body.get('withdrawn'):continue
                with st.chat_message(item['role']):
                    st.markdown(item['content'])
                    # Keep the floating discussion compact; all calendars remain on the main canvas.
                    if item['role']=='assistant':
                        compact={k:v for k,v in body.items() if k not in {'cards'}}
                        if compact.get('kind') in {'plan','week_plan','schedule','chart','learning_progress'}:compact['kind']='compact'
                        render_body(compact,cid,item['id'])
                        for i,card in enumerate(body.get('cards',[])):
                            if card.get('kind') not in {'plan','week_plan','schedule','chart','learning_progress'}:render_body(card,cid,item['id']+'-'+str(i))
        if view=='计划表':pending_plan_controls(cid)
        prompt=st.chat_input('聊聊今天的发现，或一起总结学到的东西…' if view=='心得卡' else '调整选中任务，或聊聊新的安排…',key='time_chat_input')
        prompt=prompt or st.session_state.pop('ta_send',None)
    from time_partner.ui.floating_agent import mount
    mount()
    if prompt:
        with chat_history:
            with st.chat_message('user'):st.markdown(prompt)
            progress=st.empty()
            progress.caption('正在处理你的消息…')
        events=[];turn_id=db.uid()
        def record(event):
            event.setdefault('purpose','时间伙伴 · 对话')
            event.update(chat_id=cid,action_id=turn_id);storage.save_usage(event);events.append(event)
        local=agent.LocalClient(on_usage=record)
        try:
            client=SharedChatClient(config,on_usage=record)
            reply=dialogue.handle(prompt,client,local,cid,turn_id)
            body=json.loads(reply['body']);body['usage']=events
            body['selected_model']=config.model
            body['selected_service']=provider_label(config)
            with db.connect() as conn:conn.execute('UPDATE conversation_messages SET body=? WHERE id=?',(json.dumps(body,ensure_ascii=False),reply['id']))
            st.rerun()
        except Exception as e:progress.error(public_error(e))
