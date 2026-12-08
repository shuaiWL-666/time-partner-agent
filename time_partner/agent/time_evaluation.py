"""Real-model acceptance in an isolated SQLite database, never personal history."""
from time_partner.paths import PROJECT_ROOT
import json
from pathlib import Path
import streamlit as st
from time_partner.shared import time_store as db
from time_partner.agent import time_dialogue as dialogue
from time_partner.knowledge import time_knowledge as knowledge
from time_partner.agent import time_agent as agent


def run(client,embed,progress=lambda i,text:None):
    directory=PROJECT_ROOT/'evidence/approved-build'/('live-'+db.now().strftime('%Y%m%d-%H%M%S'))
    directory.mkdir(parents=True,exist_ok=True)
    documents=[(f,Path(f['path']).read_bytes()) for f in knowledge.catalog() if f['category']=='LMI方法']
    report={'created':db.now().isoformat(),'model':client.config.model,'data_kind':'隔离验收场景；不是用户学习记录',
            'database':str(directory/'time-agent.sqlite3'),'steps':[]}
    def save():
        (directory/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
        (directory.parent/'latest-live.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
    with db.isolated_database(directory):
        cid=dialogue.current_conversation()
        for f,data in documents:
            result=db.import_document(f['name'],data,f['kind'],f['url']);knowledge.set_category(result['id'],'LMI方法')
        if documents:agent.build_index(embed)
        texts=[
            '我今天主要投入在学校的作业上面，大约从下午三点一直到现在。可能晚上八点开始学英语，你可以继续问问我之后的学习目标，我们一起制定计划。',
            '我是说我们一起聊一下我们的目标来计划一下时间，先不用安排任务。',
            '根据 LMI 的方法，我应该怎样想清楚近期最重要的目标？请依据资料和我讨论。',
            '今天练了短文填空40分钟。',
            '刚才短文填空的用时说错了，是25分钟，请更正同一条记录。',
            '我希望短文填空正确率达到八成，先帮我整理成待确认的目标。',
            '确认目标',
            '明天14:00-16:00可以学习，请安排一项30分钟的短文填空练习，先给我计划草案。',
            '确认计划',
            '请根据 LMI 复盘今天记录的投入，显示计划与实际、方向分配以及和前一周的对比。'
        ]
        for i,text in enumerate(texts):
            progress(i,text)
            reply=dialogue.handle(text,client,embed,cid)
            body=json.loads(reply['body']);records=db.rows('activity_entries');facts=db.rows('conversation_facts')
            cloze=[r for r in records if '短文填空' in r['title']]
            goals=db.rows('goals');state=dialogue.state_for(cid)
            checks={'model_or_receipt_ok':body.get('kind')!='error','no_tool_errors':not body.get('tool_errors')}
            if i in (0,1):checks.update(no_false_toefl_deadline=all(g['deadline'] is None for g in goals),no_premature_tasks=not db.rows('tasks'),no_false_goal=not facts)
            if i==2:checks['lmi_retrieved']=bool(body.get('sources'))
            if i==3:checks['record_40']=len(cloze)==1 and cloze[0]['minutes']==40
            if i==4:checks['same_record_corrected_25']=len(cloze)==1 and cloze[0]['minutes']==25
            if i==5:checks['proposal_not_fact']=bool(state.get('proposed_goals')) and not facts
            if i==6:checks['goal_confirmed']=bool(facts)
            if i==7:checks['draft_only']=bool(db.rows('plans',"WHERE state='draft'")) and not db.rows('plans',"WHERE state='confirmed'")
            if i==8:checks['plan_confirmed']=bool(db.rows('plans',"WHERE state='confirmed'"))
            if i==9:checks['charts_and_sources']=any(c['kind']=='chart' for c in body.get('cards',[])) and bool(body.get('sources'))
            report['steps'].append({'input':text,'reply':reply['content'],'body':body,'checks':checks})
            report['passed']=all(all(s['checks'].values()) for s in report['steps'])
            save()
            if body.get('kind')=='error':break
        report['complete']=len(report['steps'])==len(texts)
        report['records']=db.rows('activity_entries');report['plans']=db.rows('plans')
        report['human_review']='需人工阅读真实回答；自动检查不代表用户接受'
        save()
    progress(len(texts),'完成')
    return report


def render(get_client,local):
    with st.expander('对话验收 · 隔离测试库'):
        st.caption('使用当前统一模型进行 10 轮场景验证，会产生 API 调用费用。场景写入独立测试库，绝不混入个人学习记录。结果保存到本地 evidence/approved-build。')
        if st.button('运行真实模型验收',key='ta_live_evaluation'):
            bar=st.progress(0,text='准备隔离资料库')
            client=get_client('隔离验收 · 时间伙伴')
            report=run(client,local,lambda i,text:bar.progress(i/10,text=f'{i}/10 · '+text))
            st.session_state.ta_evaluation_report=report
        report=st.session_state.get('ta_evaluation_report')
        if report:
            st.write('实际模型：'+report['model'])
            (st.success if report.get('complete') and report['passed'] else st.warning)('场景检查通过，仍需阅读回答判断质量。' if report.get('complete') and report['passed'] else '存在未通过场景，请查看下方实际结果。')
            for step in report['steps']:
                st.write('输入：'+step['input']);st.write(step['reply']);st.json(step['checks'])
