"""Behavior and tool-contract checks. Fake model outputs are not comprehension evidence."""
import json
import re
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch
import httpx
from openai import OpenAI
from time_partner.shared.core import GPTClient,ModelConfig
from time_partner.shared import time_store as db
from time_partner.agent import time_dialogue as dialogue
from time_partner.agent import time_agent as agent


class ScriptedAgent:
    def __init__(self,run):self.run=run
    def agent_reply(self,messages,system,tools,execute):return self.run(messages,system,tools,execute)


def mid(messages):return re.search(r'用户消息 (\w+)',messages[-1]['content'])[1]
def proof(messages,quote):return [{'message_id':mid(messages),'quote':quote}]
def activity(messages,text,**extra):
    return {'kind':'record','entry_id':'','goal_id':'user-goal-1','title':'短文填空',
            'day':db.now().date().isoformat(),'minutes':40,'outcome':'','note':'','evidence':proof(messages,text),**extra}


class ConversationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.p=patch.object(db,'ROOT',Path(self.tmp.name));self.p.start()
        self.cid=dialogue.current_conversation()
    def tearDown(self):self.p.stop();self.tmp.cleanup()
    def send(self,text,fn):return dialogue.handle(text,ScriptedAgent(fn),None,self.cid)

    def test_screenshot_context_correction_has_no_automatic_slot_writes(self):
        texts=['我今天主要投入在学校的作业上面，大约从下午三点一直到现在，可能晚上八点开始学英语。',
               '我说我们先计划一下','我是说我们一起聊一下我们的目标 来计划一下时间']
        with db.connect() as c:c.execute('UPDATE conversations SET state=? WHERE id=?',(json.dumps({'awaiting':'why','intent':'goal','draft':{'title':'错误旧状态'}}),self.cid))
        for text in texts:
            self.send(text,lambda m,s,t,e:'我们先一起聊目标，学校作业和英语分别看。')
        captured=[]
        answer=self.send('对，先聊目标',lambda m,s,t,e:captured.append((m,s)) or '今晚英语你最想推进什么？')
        self.assertEqual(answer['content'],'今晚英语你最想推进什么？')
        self.assertTrue(all(text in str(captured[0][0]) for text in texts))
        self.assertFalse(db.rows('conversation_facts'));self.assertFalse(db.rows('tasks'));self.assertFalse(db.rows('activity_entries'))
        self.assertNotIn('awaiting',dialogue.state_for(self.cid))

    def test_bad_goal_tool_rejected_then_model_receives_error(self):
        outcomes=[];text='我说我们先计划一下'
        def run(m,s,t,e):
            outcomes.append(e('propose_goal_updates',{'updates':[{'goal_id':'user-goal-1','field':'why','value':text,'evidence':proof(m,text)}]}))
            return '明白，是先一起讨论目标。'
        self.send(text,run)
        self.assertFalse(outcomes[0]['ok']);self.assertFalse(dialogue.state_for(self.cid).get('proposed_goals'))
        self.assertFalse(db.rows('conversation_facts'))

    def test_goal_proposal_is_not_confirmed_until_user_accepts(self):
        text='我希望短文填空正确率达到八成'
        def run(m,s,t,e):
            result=e('propose_goal_updates',{'updates':[{'goal_id':'user-goal-1','field':'goal_outcome','value':'短文填空正确率达到八成','evidence':proof(m,text)}]})
            self.assertEqual(result['status'],'proposal_only_not_confirmed')
            return '这个方向可以先作为目标草案，你看看是否准确。'
        self.send(text,run);self.assertFalse(db.rows('conversation_facts'))
        self.send('确认目标',lambda *args:self.fail('Confirmation must use the visible proposal'))
        self.assertEqual(json.loads(db.rows('conversation_facts')[0]['value']),'短文填空正确率达到八成')

    def test_actual_record_unknown_time_and_rejected_estimate(self):
        text='今天练了短文填空40分钟'
        def run(m,s,t,e):
            result=e('record_activity',activity(m,text));self.assertTrue(result['ok'])
            # Repeated same tool call in one round must not duplicate a record.
            self.assertEqual(e('record_activity',activity(m,text)),result)
            return '这次练习记录好了，最卡的地方是什么？'
        self.send(text,run);self.assertEqual(len(db.rows('activity_entries')),1)
        self.assertEqual(agent.statistics(db.now().date(),db.now().date())['actual_minutes'],40)
        text2='今天下午做了学校作业，到现在还没结束'
        def ongoing(m,s,t,e):
            row=activity(m,text2,goal_id='user-goal-4',title='学校作业',minutes=None)
            self.assertTrue(e('record_activity',row)['ok']);return '时长可以结束后再补。'
        self.send(text2,ongoing);self.assertIsNone(db.rows('activity_entries')[-1]['minutes'])
        def invented(m,s,t,e):
            self.assertFalse(e('record_activity',activity(m,text2,goal_id='user-goal-4',title='学校作业',minutes=180))['ok'])
            return '还不能把这段时间都算成学习用时。'
        self.send(text2,invented);self.assertEqual(len(db.rows('activity_entries')),2)

    def test_plan_draft_gate_and_tool_failure_after_write_receipt(self):
        day=(db.now().date()+timedelta(days=1)).isoformat();text=f'安排{day} 14:00-16:00 做短文填空'
        def run(m,s,t,e):
            result=e('draft_plan',{'day':day,'windows':'14:00-16:00','tasks':[{'goal_id':'user-goal-1','title':'做短文填空','outcome':'完成一组练习','estimate':30}],'evidence':proof(m,text)})
            self.assertTrue(result['ok']);return '这是一份建议的草案，请你核对。'
        self.send(text,run);self.assertFalse(db.rows('plans',"WHERE state='confirmed'"))
        self.send('确认计划',lambda *a:self.fail('No model needed to accept displayed plan'))
        self.assertEqual(len(db.rows('plans',"WHERE state='confirmed'")),1)
        actual='今天练了短文填空40分钟'
        def fail_after_save(m,s,t,e):
            self.assertTrue(e('record_activity',activity(m,actual))['ok']);raise ConnectionError('fixture')
        reply=self.send(actual,fail_after_save)
        self.assertEqual(json.loads(reply['body'])['kind'],'error')
        self.assertEqual(len(json.loads(reply['body'])['cards']),1)

    def test_lmi_orientation_and_tool_retrieval_reach_model(self):
        db.import_document('LMI方法_中文核查摘要.txt','公开纲要强调书面目标、时间投入、跟踪与反馈。'.encode())
        with patch('time_partner.knowledge.time_rag.retrieval_config',return_value={'mode':'text','top_k':4,'min_score':0.35}):
            def run(m,s,t,e):
                self.assertIn('公开纲要强调书面目标',s)
                result=e('search_lmi_knowledge',{'query':'目标 时间 跟踪 反馈'})
                self.assertTrue(result['ok']);self.assertTrue(result['sources'])
                self.assertIn('公开纲要',result['sources'][0]['text'])
                return '可以先明确这一阶段最值得推进的目标，再安排具体行动。[1]'
            reply=self.send('按 LMI 我们先聊目标',run)
        self.assertTrue(json.loads(reply['body'])['sources'])
        self.assertEqual(json.loads(reply['body'])['tool_trace'][0]['tool'],'search_lmi_knowledge')


class AgentLoopTests(unittest.TestCase):
    def test_responses_and_chat_return_tool_result_before_final_reply(self):
        for protocol in ['responses','chat']:
            requests=[];events=[];executed=[]
            def transport(request):
                payload=json.loads(request.content);requests.append(payload)
                if protocol=='responses':
                    output=[{'type':'function_call','id':'fc1','call_id':'call1','name':'read_value','arguments':'{}','status':'completed'}] if len(requests)==1 else [{'type':'message','id':'msg1','role':'assistant','status':'completed','content':[{'type':'output_text','text':'实际值为 42','annotations':[]}]}]
                    return httpx.Response(200,json={'id':'resp1','object':'response','created_at':0,'status':'completed','model':'gpt-6-luna','output':output,'usage':{'input_tokens':10,'output_tokens':5,'total_tokens':15}})
                message={'role':'assistant','content':None,'tool_calls':[{'id':'call1','type':'function','function':{'name':'read_value','arguments':'{}'}}]} if len(requests)==1 else {'role':'assistant','content':'实际值为 42'}
                return httpx.Response(200,json={'id':'chat1','object':'chat.completion','created':0,'model':'gpt-6-luna','choices':[{'index':0,'finish_reason':'tool_calls' if len(requests)==1 else 'stop','message':message}],'usage':{'prompt_tokens':10,'completion_tokens':5,'total_tokens':15}})
            sdk=OpenAI(api_key='fixture',base_url='https://example.test/v1',max_retries=0,http_client=httpx.Client(transport=httpx.MockTransport(transport)))
            client=GPTClient(ModelConfig(key='fixture',api_style=protocol),client=sdk,on_usage=events.append)
            result=client.agent_reply([{'role':'user','content':'读取实际值'}],'用工具核实',[{'name':'read_value','description':'读取实际值','parameters':{'type':'object','properties':{},'required':[],'additionalProperties':False}}],lambda n,a:executed.append(n) or {'value':42})
            self.assertEqual(result,'实际值为 42');self.assertEqual(executed,['read_value']);self.assertEqual(len(events),2)
            second=requests[1]['input' if protocol=='responses' else 'messages']
            self.assertTrue(any('42' in str(row) for row in second))


if __name__=='__main__':unittest.main(verbosity=2)
