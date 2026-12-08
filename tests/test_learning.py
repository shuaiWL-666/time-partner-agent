"""Isolated fixtures only. These checks do not represent the user's learning."""
from datetime import datetime,timedelta
from pathlib import Path
import json
import tempfile
import time
import unittest
from unittest.mock import patch,Mock
import httpx
from streamlit.testing.v1 import AppTest
from time_partner.shared import time_store as db
from time_partner.learning import learning_monitor as m
from time_partner.learning import learning_worker as w
from time_partner.learning.goomuse_sync import writing_records,speaking_records,exam_records,GoomuseClient,AuthenticationRequired,SourceChanged

class LearningTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=patch.object(db,'ROOT',Path(self.temp.name));self.root.start()
        self.at=datetime(2026,12,1,15,0,tzinfo=db.TZ)
        self.clock=patch.object(db,'now',lambda:self.at);self.clock.start()
        db.initialize();m.set_source('ready','fixture-user')
    def tearDown(self):
        self.clock.stop();self.root.stop();self.temp.cleanup()
    def record(self,key='1',**kwargs):
        value=dict(external_id='writing:'+key,group_key='writing:'+key,kind='email',
            question_id='em-1',title='隔离夹具',status='submitted',occurred_at=self.at.isoformat(),
            updated_at=self.at.isoformat(),minutes=None,score=None,score_max=None,version=1,
            source_url='https://goomuse.com/toefl/writing/writing_lab.html#e='+key,
            content='fixture',detail={})
        return {**value,**kwargs}
    def task(self,kind='email',criterion='submitted',quantity=1,plan='confirmed',offset=0):
        tid=db.add_tasks([dict(goal_id='user-goal-1',title='隔离测试任务',outcome='提交',estimate=30,priority=1)])[0]
        with db.connect() as c:
            if not c.execute("SELECT 1 FROM plans WHERE id='fixture-plan'").fetchone():
                c.execute("INSERT INTO plans VALUES('fixture-plan',?,?,?,?,?)",(self.at.date().isoformat(),plan,'[]',0,self.at.isoformat()))
            start=self.at-timedelta(minutes=60-offset);end=start+timedelta(minutes=30)
            c.execute('INSERT INTO blocks VALUES(?,?,?,?,?,?,?,?)',(tid,'fixture-plan',tid,start.isoformat(),end.isoformat(),'隔离测试任务','user-goal-1','提交'))
        m.set_rule(tid,kind,criterion,quantity)
        return tid
    def count(self,table):
        with db.connect() as c:return c.execute('SELECT count(*) FROM '+table).fetchone()[0]
    def rule(self,tid):return m.task_rules(tid)[0]
    def test_idempotence_versions_and_account_isolation(self):
        record=self.record()
        self.assertEqual(m.ingest('fixture-user',[record])['new'],1)
        self.assertEqual(m.ingest('fixture-user',[record])['updated'],0)
        m.ingest('fixture-user',[{**record,'status':'graded','score':4}])
        self.assertEqual(self.count('learning_events'),1)
        self.assertEqual(self.count('learning_event_versions'),2)
        m.ingest('another-account',[record])
        self.assertEqual(self.count('learning_events'),2)
        self.assertEqual(len(m.events()),1)
        self.assertEqual(m.events()[0]['account'],'another-account')
    def test_history_draft_future_never_complete_new_task(self):
        tid=self.task()
        m.ingest('fixture-user',[
            self.record('old',occurred_at=(self.at-timedelta(days=1)).isoformat()),
            self.record('draft',status='draft'),
            self.record('future',occurred_at=(self.at+timedelta(hours=1)).isoformat())])
        self.assertEqual(m.reconcile(),[]);self.assertEqual(self.rule(tid)['matched'],0)
        self.assertFalse(db.rows('logs'))
    def test_complete_once_cancel_followup_unknown_minutes(self):
        tid=self.task();m.notice('due:'+tid,tid,'due','测试待办')
        m.ingest('fixture-user',[self.record()])
        self.assertEqual(m.reconcile(),[tid]);self.assertEqual(m.reconcile(),[])
        self.assertEqual(len(db.rows('logs')),1)
        self.assertIsNone(db.rows('logs')[0]['minutes'])
        self.assertEqual([n['kind'] for n in m.notices()],['completed'])
    def test_graded_waits_without_nagging_then_completes(self):
        tid=self.task(criterion='graded');m.ingest('fixture-user',[self.record()])
        m.reconcile();m.queue_reminders()
        self.assertEqual(self.rule(tid)['state'],'waiting_feedback');self.assertEqual(m.notices(),[])
        m.ingest('fixture-user',[self.record(status='graded',score=4)])
        self.assertEqual(m.reconcile(),[tid])
    def test_stale_or_login_error_is_unknown_and_no_overdue_push(self):
        tid=self.task();m.ingest('fixture-user',[self.record()])
        self.at+=timedelta(minutes=16);m.reconcile();m.queue_reminders()
        self.assertEqual(self.rule(tid)['state'],'unknown');self.assertEqual(m.notices(),[])
        m.set_source('auth_required','fixture-user');m.reconcile()
        self.assertFalse(db.rows('logs'))
    def test_versions_not_double_counted_but_later_revision_is_valid(self):
        first=self.task();m.ingest('fixture-user',[self.record('1')]);m.reconcile()
        self.assertEqual(self.rule(first)['state'],'completed')
        self.at+=timedelta(minutes=1)
        revised=self.task(criterion='revised')
        second=self.task()
        m.ingest('fixture-user',[self.record('2',group_key='writing:1',version=2)])
        self.assertEqual(m.reconcile(),[revised])
        self.assertEqual(self.rule(second)['matched'],0)
    def test_partial_speaking_counts_distinct_sentences_and_exclusive_tasks(self):
        tid=self.task(kind='listen_repeat',quantity=2);other=self.task(kind='listen_repeat')
        a=self.record('a',kind='listen_repeat',group_key='run-1',question_id='L66_s1')
        b=self.record('b',kind='listen_repeat',group_key='run-1',question_id='L66_s1',version=2)
        m.ingest('fixture-user',[a,b]);m.reconcile()
        self.assertEqual(self.rule(tid)['matched'],1)
        self.assertEqual(self.rule(other)['matched'],0)
        c=self.record('c',kind='listen_repeat',group_key='run-1',question_id='L66_s2')
        m.ingest('fixture-user',[c]);m.reconcile()
        self.assertEqual(self.rule(tid)['state'],'completed')
        self.assertEqual(len(m.matching_evidence(tid)),2)
    def test_superseded_plan_releases_partial_evidence_and_cancels_notices(self):
        tid=self.task(quantity=2);m.ingest('fixture-user',[self.record()]);m.reconcile()
        m.notice('due:'+tid,tid,'due','测试')
        with db.connect() as c:c.execute("UPDATE plans SET state='superseded'")
        m.reconcile()
        self.assertEqual(self.count('learning_matches'),0);self.assertEqual(m.notices(),[])
    def test_reminders_dedupe_quiet_and_account_boundary(self):
        tid=self.task();m.reconcile();m.queue_reminders();m.queue_reminders()
        self.assertEqual(len(m.notices()),1)
        m.set_source('ready','another-account')
        with db.connect() as c:c.execute('DELETE FROM learning_notices')
        m.queue_reminders();self.assertFalse(m.notices())
        m.set_source('ready','fixture-user')
        self.at=self.at.replace(hour=23)
        m.queue_reminders();self.assertFalse(m.notices())
    def test_write_and_speaking_normalization(self):
        raw={'essays':[dict(id=1,status='submitted',task_type='email',submitted_at=1796108400,
                           score_fine=0,preview='text',version=1),
                       dict(id=2,parent_id=1,status='draft',task_type='email',version=2)]}
        rows=writing_records(raw)
        self.assertEqual(rows[0]['score'],0);self.assertEqual(rows[0]['status'],'graded')
        self.assertEqual(rows[1]['group_key'],rows[0]['group_key'])
        self.assertIsNone(rows[1]['occurred_at'])
        oral=speaking_records({'recordings':[dict(id=3,module='lr',created_at=1794308876,
            chunk_meta='{"lri_run":1794308751360,"tries":1}',rubric={'score':0},
            item_id='L66_s7',audio_bytes=120000)]})[0]
        self.assertEqual(oral['score'],0);self.assertIsNone(oral['minutes'])
        with self.assertRaises(SourceChanged):writing_records({'unexpected':[]})
    def test_mock_utc_duration_and_multisection_no_double_time(self):
        report={'attemptId':'fixture-attempt','user':'fixture-user','testId':'mock-4',
                'startedAt':'2026-11-16 10:22:46','finishedAt':'2026-11-16 10:57:33',
                'scope':['listening'],'sections':[{'section':'listening','status':'done','raw':43,'max':47,'score':5.5}],
                'items':[]}
        args=({'id':'fixture-attempt'},{'report':{'report_json':json.dumps(report)}},'fixture-user')
        event=exam_records(*args)[0]
        self.assertEqual(event['occurred_at'],'2026-11-16T18:57:33+08:00')
        self.assertAlmostEqual(event['minutes'],34+47/60,places=3)
        report['scope']=['reading','listening']
        self.assertIsNone(exam_records(args[0],{'report':{'report_json':json.dumps(report)}},args[2])[0]['minutes'])
        with self.assertRaises(SourceChanged):exam_records(*args[:2],'wrong-account')
    def test_authentication_failure_is_explicit_and_sanitized(self):
        client=GoomuseClient(httpx.Client(transport=httpx.MockTransport(lambda r:httpx.Response(401,json={'error':'no'}))))
        with self.assertRaises(AuthenticationRequired) as result:client.login('fixture-user','fixture-secret')
        self.assertNotIn('fixture-secret',str(result.exception))
        with self.assertRaises(AuthenticationRequired):client.resume([{'name':'other','value':'fixture-secret','domain':'.evil.test'}])
        client.close()
    def test_real_endpoint_contract_full_writing_cache_and_legacy_type(self):
        calls=[]
        essay={'id':923,'username':'fixture-user','task_type':'','qid':'ad-006','status':'graded',
               'submitted_at':1789785064,'graded_at':1789785112,'score':6,'version':1,
               'content':'Full fixture essay','feedback':'Fixture feedback','annotations':[]}
        def response(request):
            path=request.url.path;calls.append(path)
            payload=({'username':'fixture-user'} if path.endswith('/api/me') else
                     {'essays':[essay]} if path.endswith('/essays/mine') else
                     {'essay':essay} if path.endswith('/essays/get') else
                     {'recordings':[]} if path.endswith('/my/recordings') else
                     {'attempts':[]})
            return httpx.Response(200,json=payload)
        client=GoomuseClient(httpx.Client(transport=httpx.MockTransport(response)))
        first=client.collect();second=client.collect()
        self.assertEqual(first,second)
        self.assertEqual(first[0]['kind'],'academic_discussion')
        self.assertIn('Full fixture essay',first[0]['content'])
        self.assertIn('Fixture feedback',first[0]['content'])
        self.assertFalse(first[0]['detail']['excerpt_only'])
        self.assertEqual(calls.count('/toefl/writing/api/essays/get'),1)
        client.close()
    def test_phone_manual_completion_cancels_pending_followup_before_push(self):
        from time_partner.planner import time_reminders as reminders
        tid=self.task();m.reconcile();m.queue_reminders()
        db.meta('reminder_source','fixture-source')
        def pull(_):db.save_log(tid,self.at.date(),None,'手动勾选','已完成',source='隔离测试')
        def bridge(action,**kwargs):
            return {'authorized':True} if action=='status' else {'items':[]}
        with patch.object(reminders,'pull',side_effect=pull),patch.object(reminders,'call',side_effect=bridge) as call:
            receipt=w.phone_cycle()
        self.assertEqual(receipt['followups'],0)
        self.assertFalse(m.notices())
        self.assertTrue(any(c.kwargs.get('obsolete') for c in call.call_args_list))
    def test_worker_login_loss_retains_evidence_and_never_logs_secret(self):
        tid=self.task();m.ingest('fixture-user',[self.record('old',occurred_at=(self.at-timedelta(days=1)).isoformat())])
        service=w.Service();service.client=Mock(account='fixture-user')
        service.client.collect.side_effect=AuthenticationRequired('登录已失效')
        with patch.object(w,'phone_cycle',return_value={'state':'not_configured'}):service.tick()
        self.assertIsNone(service.client)
        self.assertEqual(m.source_status()['status'],'auth_required')
        self.assertEqual(len(m.events()),1);self.assertFalse(db.rows('logs'))
        self.assertEqual(self.rule(tid)['state'],'unknown')
    def test_ui_multiple_progress_cards_and_admin(self):
        m.ingest('fixture-user',[self.record(score=4,score_max=6)])
        at=AppTest.from_string("from time_partner.learning import learning_page as p\np.show_learning_comparison('first')\np.show_learning_comparison('second')").run()
        self.assertFalse(at.exception)
        with patch('time_partner.planner.time_reminders.call',return_value={'authorized':False}),patch.object(w,'running',return_value={'running':False}):
            at=AppTest.from_string("from time_partner.learning import learning_page\nlearning_page.render()",default_timeout=15).run()
        self.assertFalse(at.exception)
    def test_conversation_tools_plan_confirmation_and_evidence(self):
        from time_partner.agent import time_dialogue as dialogue
        from tests.test_time_conversation import ScriptedAgent,proof
        cid=dialogue.current_conversation()
        text='明天14:00-16:00写一篇邮件，提交后帮我核对完成'
        def respond(messages,system,tools,execute):
            self.assertIn('learning_progress',system)
            plan=execute('draft_plan',{'day':'2026-12-02','windows':'14:00-16:00',
                 'tasks':[{'goal_id':'user-goal-1','title':'邮件写作','outcome':'提交一篇邮件','estimate':30}],
                 'evidence':proof(messages,text)})
            self.assertTrue(plan['ok'])
            tid=plan['plan']['blocks'][0]['task_id']
            rule=execute('track_learning_task',{'task_id':tid,'kind':'email','criterion':'submitted',
                 'quantity':1,'question_id':'','evidence':proof(messages,text)})
            self.assertTrue(rule['ok'])
            self.assertEqual(rule['status'],'waiting_for_confirmed_plan')
            self.assertTrue(execute('get_learning_progress',{})['ok'])
            return '计划草案已准备好。'
        reply=dialogue.handle(text,ScriptedAgent(respond),None,cid)
        self.assertNotEqual(json.loads(reply['body'])['kind'],'error')
        self.assertEqual(m.task_rules()[0]['plan_state'],'draft')
        dialogue.handle('确认计划',ScriptedAgent(lambda *a:self.fail('confirmation is local')),None,cid)
        self.assertEqual(m.task_rules()[0]['plan_state'],'confirmed')
        self.assertFalse(db.rows('logs'))
    def test_detached_worker_lifecycle_and_private_socket(self):
        # A separate fixture-root process exercises RPC independent from Streamlit.
        try:
            state=w.ensure_started();self.assertTrue(state['running'])
            self.assertEqual((w.socket_dir()/'control.sock').stat().st_mode & 0o777,0o600)
            self.assertEqual(w.rpc('status')['pid'],state['pid'])
            with self.assertRaisesRegex(Exception,'先连接'):w.rpc('sync')
        finally:
            if w.running().get('running'):w.rpc('stop')
            for _ in range(30):
                if not (w.socket_dir()/'control.sock').exists():break
                time.sleep(.1)

if __name__=='__main__':unittest.main()
