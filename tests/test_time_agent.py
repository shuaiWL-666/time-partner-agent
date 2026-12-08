"""Isolated fixture databases only; never seed simulated activity into the user's DB."""
from time_partner.paths import PROJECT_ROOT
from datetime import timedelta
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from streamlit.testing.v1 import AppTest
from time_partner.shared.core import AppError
from time_partner.shared import time_store as db
from time_partner.agent import time_agent as agent
from time_partner.planner import time_reminders as reminders
from time_partner.shared import storage


class TimeAgentTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.patch=patch.object(db,'ROOT',Path(self.tmp.name)/'time');self.patch.start()
        self.chatpatch=patch.object(storage,'ROOT',Path(self.tmp.name)/'chat');self.chatpatch.start()
        db.initialize()

    def tearDown(self):
        self.patch.stop();self.chatpatch.stop();self.tmp.cleanup()

    def task(self,estimate=30,title='测试夹具任务'):
        return db.add_tasks([{'goal_id':'user-goal-1','title':title,'outcome':'仅测试用成果','estimate':estimate,'priority':1}])[0]

    def test_actual_seed_and_missing_data(self):
        self.assertEqual(len(db.rows('goals')),4);self.assertFalse(db.rows('logs'));self.assertFalse(db.rows('tasks'))
        day=db.now().date();s=agent.statistics(day,day)
        self.assertIsNone(s['actual_minutes']);self.assertIsNone(s['planned_minutes'])
        db.close_day(day,'用户明确核对零投入日')
        self.assertEqual(agent.statistics(day,day)['actual_minutes'],0)

    def test_plan_guard_capacity_versions_and_reminder_scope(self):
        day=db.now().date()+timedelta(days=1)
        a=self.task(40);b=self.task(30)
        pid,skipped=agent.draft_plan(day,'09:00-10:00',[a,b],10)
        blocks=db.rows('blocks','WHERE plan_id=?',(pid,));self.assertEqual(len(blocks),1)
        self.assertEqual(len(skipped),1);self.assertEqual(reminders.payload()[0],[])
        agent.confirm_plan(pid);self.assertEqual(len(reminders.payload()[0]),1)
        pid2,_=agent.draft_plan(day,'14:00-16:00',[a,b],10);agent.confirm_plan(pid2)
        self.assertEqual(len(db.rows('plans',"WHERE state='confirmed'")),1)
        self.assertEqual(agent.statistics(day,day)['planned_minutes'],70)
        with self.assertRaises(AppError):agent.parse_windows(day,'09:00-11:00,10:00-12:00')
        stale,_=agent.draft_plan(day,'17:00-19:00',[a],10)
        task=db.rows('tasks','WHERE id=?',(a,))[0]
        db.edit_task({**task,'estimate':45})
        with self.assertRaisesRegex(AppError,'已修改'):agent.confirm_plan(stale)

    def test_actual_arithmetic_unknown_duration_and_persistence(self):
        task=self.task();day=db.now().date()
        db.save_log(task,day,20,'部分成果','进行中')
        db.save_log(task,day,None,'完成','已完成')
        s=agent.statistics(day,day)
        self.assertEqual(s['actual_minutes'],20);self.assertEqual(s['unknown_duration'],1);self.assertEqual(s['done_tasks'],1)
        with self.assertRaises(AppError):db.close_day(day,'缺失时间不能视为完整')
        with sqlite3.connect(db.ROOT/'time-agent.sqlite3') as fresh:
            self.assertEqual(fresh.execute('SELECT COUNT(*) FROM logs').fetchone()[0],2)
        with self.assertRaises(AppError):db.save_log(task,day+timedelta(days=1),10)
        unknown=next(r for r in db.rows('logs') if r['minutes'] is None)
        db.edit_log(unknown['id'],15,'补齐实际用时','用户核对')
        db.close_day(day,'全部补齐')
        self.assertEqual(agent.statistics(day,day)['actual_minutes'],35)
        self.assertEqual(agent.statistics(day,day)['closed_days'],1)
        db.edit_log(unknown['id'],16,'修正用时','重新核对')
        self.assertEqual(agent.statistics(day,day)['closed_days'],0)
        with self.assertRaises(AppError):db.edit_log(unknown['id'],1440,'过量','')

    def test_csv_atomicity_dedup_and_raw_source(self):
        task=self.task();day=db.now().date().isoformat()
        invalid=f'task_id,day,minutes,outcome,result,note\n{task},{day},20,一,进行中,\nmissing,{day},10,二,进行中,\n'.encode()
        with self.assertRaises(AppError):db.import_csv('fixture.csv',invalid,'logs')
        self.assertEqual(len(db.rows('logs')),0)
        valid=f'task_id,day,minutes,outcome,result,note\n{task},{day},25,一,已完成,\n'.encode()
        self.assertEqual(db.import_csv('fixture.csv',valid,'logs'),1)
        self.assertEqual(db.import_csv('fixture.csv',valid,'logs'),0)
        self.assertEqual(Path(db.rows('files')[0]['path']).read_bytes(),valid)
        with sqlite3.connect(':memory:') as conn:
            conn.deserialize(db.export_database());self.assertEqual(conn.execute('SELECT COUNT(*) FROM logs').fetchone()[0],1)

    def test_real_upload_retrieval_and_invalid_citation(self):
        data='书面目标需要明确完成标准，并记录实际用时和反馈。'.encode()
        receipt=db.import_document('fixture.txt',data)
        self.assertFalse(receipt['duplicate']);self.assertTrue(db.import_document('fixture.txt',data)['duplicate'])
        hits=agent.search('书面目标');self.assertEqual(hits[0]['source'],'fixture.txt')
        class Fake:
            def complete(self,*a,**k):return json.dumps({'missing_information':[],'next_actions':['伪造引用 [99]'],'review_questions':[]})
        with self.assertRaises(AppError):agent.consult('问题',db.now().date(),db.now().date(),Fake(),hits)
        self.assertFalse(db.rows('reviews'))

    def test_review_preserves_db_facts_and_blocks_model_numbers(self):
        db.meta('toefl_profile',{'listening':5,'reading':4.5,'speaking':'不稳定','writing':'不稳定','focus':['短文填空']})
        class Fake:
            config=type('Config',(),{'model':'test-fixture'})()
            def complete(self,*a,**k):return json.dumps({'missing_information':[],'next_actions':['先记录真实练习，再检查用时。'],'review_questions':[]})
        client=Fake();day=db.now().date()
        answer=agent.consult('测试夹具',day,day,client,[])
        self.assertIn('听力 5；阅读 4.5',answer);self.assertIn('未知，尚无用时记录',answer)
        self.assertEqual(len(db.rows('reviews')),1)
        with patch.object(client,'complete',return_value=json.dumps({'missing_information':[],'next_actions':['你已经学习了 20 分钟。'],'review_questions':[]})):
            with self.assertRaises(AppError):agent.consult('测试',day,day,client,[])
        self.assertEqual(len(db.rows('reviews')),1)

    def test_reminder_completion_date_and_idempotence(self):
        task=self.task();tomorrow=db.now().date()+timedelta(days=1)
        plan,_=agent.draft_plan(tomorrow,'09:00-10:00',[task]);agent.confirm_plan(plan)
        block=db.rows('blocks')[0]
        completed=db.now()-timedelta(days=1)
        item={'block_id':block['id'],'remote_id':'test-fixture','completed':True,'completed_at':completed.isoformat()}
        with patch.object(reminders,'call',return_value={'items':[item]}):
            reminders.sync('test-account',5)
            self.assertEqual(reminders.pull('test-account'),0)
        logs=db.rows('logs');self.assertEqual(len(logs),1)
        self.assertEqual(logs[0]['day'],completed.date().isoformat());self.assertIsNone(logs[0]['minutes'])
        self.assertIn('苹果提醒事项',logs[0]['source'])

    def test_streamlit_real_crud_and_chart_specs(self):
        app=AppTest.from_file(str((PROJECT_ROOT / 'app.py')),default_timeout=30)
        app.query_params['page']='time';app.session_state['ta_surface']='admin';app.run()
        self.assertFalse(app.exception);self.assertFalse(app.error)
        app.radio(key='ta_page').set_value('目标与计划').run()
        app.text_input(key='ta_task_title').set_value('仅测试夹具：复盘一项练习')
        app.text_input(key='ta_task_outcome').set_value('测试记录')
        next(b for b in app.button if b.label=='保存任务').click().run()
        self.assertFalse(app.exception);self.assertFalse(app.error);self.assertEqual(len(db.rows('tasks')),1)
        app.radio(key='ta_page').set_value('今天').run()
        app.text_input(key='ta_log_minutes').set_value('18')
        app.text_area(key='ta_log_outcome').set_value('已完成测试夹具')
        app.selectbox(key='ta_log_result').set_value('已完成')
        next(b for b in app.button if b.label=='保存实际记录').click().run()
        self.assertFalse(app.exception);self.assertFalse(app.error)
        app.radio(key='ta_page').set_value('复盘与趋势').run()
        self.assertFalse(app.exception);self.assertFalse(app.error)
        self.assertGreaterEqual(len(app.get('vega_lite_chart')),2)
        self.assertEqual(agent.statistics(db.now().date(),db.now().date())['actual_minutes'],18)
        for page in ['目标与计划','复盘与趋势','资料库']:
            app.radio(key='ta_page').set_value(page).run();self.assertFalse(app.exception);self.assertFalse(app.error)


if __name__=='__main__':unittest.main(verbosity=2)
