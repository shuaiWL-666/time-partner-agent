"""Conversation intent, real persistence, source guards, and the single-chat entry."""
from datetime import timedelta
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from streamlit.testing.v1 import AppTest
import time_store as db
import time_agent as agent
import time_dialogue as dialog
import storage
from core import ModelConfig

class Client:
    def __init__(self,intent='goal',facts=None):self.intent=intent;self.facts=facts or []
    def agent_reply(self,messages,system,tools,execute):
        import re
        content=messages[-1]['content'];mid=re.search(r'用户消息 (\w+)',content)[1]
        if self.intent=='record':
            execute('record_activity',{'kind':'record','entry_id':'','goal_id':'user-goal-1','title':'短文填空',
                'day':db.now().date().isoformat(),'minutes':40,'outcome':'','note':'',
                'evidence':[{'message_id':mid,'quote':'今天练了短文填空40分钟'}]})
        return '我们先一起想清楚你最想推进的方向。'

class DialogueTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.p=patch.object(db,'ROOT',Path(self.tmp.name)/'time');self.p.start()
        self.s=patch.object(storage,'ROOT',Path(self.tmp.name)/'chat');self.s.start()
        self.keyring={}
        def keychain(action,base,key=None):
            if action=='set':self.keyring[base]=key;return {'ok':True}
            if action=='delete':self.keyring.pop(base,None);return {'ok':True}
            return {'key':self.keyring.get(base,'')}
        self.k=patch('model_credentials.call',side_effect=keychain);self.k.start()
        self.cid=dialog.current_conversation()
    def tearDown(self):self.k.stop();self.p.stop();self.s.stop();self.tmp.cleanup()
    def send(self,text,intent='goal',facts=None):return dialog.handle(text,Client(intent,facts),None,self.cid)
    def test_frontend_chat_only_and_admin_roundtrip(self):
        app=AppTest.from_file(str(Path(__file__).with_name('app.py')),default_timeout=30)
        app.query_params['page']='time';app.run()
        self.assertFalse(app.exception);self.assertEqual(len(app.chat_input),1)
        self.assertEqual(len(app.radio),0)
        c=Client('record',[{'field':'task','quote':'短文填空'}])
        app.session_state['_time_connection']=ModelConfig(key='fixture-key')
        with patch('time_chat_page.GPTClient',return_value=c),patch.object(agent.LocalClient,'complete',side_effect=AssertionError('Must not use local chat')):
            app.chat_input(key='time_chat_input').set_value('今天练了短文填空40分钟').run()
        self.assertFalse(app.exception);self.assertFalse(app.error)
        self.assertEqual(db.rows('activity_entries')[0]['minutes'],40)
        app.button(key='ta_open_admin').click().run()
        self.assertFalse(app.exception);self.assertTrue(app.radio(key='ta_page'))
        app.button(key='ta_return_chat').click().run()
        self.assertFalse(app.exception);self.assertEqual(len(app.chat_input),1)
        self.assertEqual(app.session_state.nav,'时间管理')
        self.assertEqual(len(app.radio),0)
        self.assertIsNotNone(app.chat_input(key='time_chat_input'))
        # Another rerun must stay on this conversation after hidden-widget cleanup.
        app.run()
        self.assertIsNotNone(app.chat_input(key='time_chat_input'))
        app.button(key='ta_open_admin').click().run()
        self.assertEqual(app.radio(key='nav').value,'时间管理')
        app.button(key='ta_return_chat').click().run()
        self.assertIsNotNone(app.chat_input(key='time_chat_input'))
        self.assertEqual(len(db.rows('activity_entries')),1)

    def test_unified_model_survives_settings_and_workspace_changes(self):
        app=AppTest.from_file(str(Path(__file__).with_name('app.py')),default_timeout=30)
        app.query_params['page']='time';app.session_state['ta_surface']='admin';app.run()
        app.selectbox(key='model_choice').set_value('gpt-6.2-sol').run()
        app.text_input(key='key_OpenAI 官方').set_value('fixture-secret').run()
        app.button(key='ta_return_chat').click().run()
        db.meta('dialogue_model','local') # Obsolete DB preference cannot override the shared config.
        selected=[]
        def factory(config,on_usage=None):
            selected.append((config.model,config.key,config.base_url))
            return Client('goal',[{'field':'goal_outcome','quote':'托福短文填空更稳定'}])
        with patch('time_chat_page.GPTClient',side_effect=factory),patch.object(agent.LocalClient,'complete',side_effect=AssertionError('No local fallback')):
            app.chat_input(key='time_chat_input').set_value('我想让托福短文填空更稳定').run()
        self.assertFalse(app.exception);self.assertEqual(selected,[('gpt-6.2-sol','fixture-secret','https://api.openai.com/v1')])
        self.assertTrue(any('gpt-6.2-sol' in c.value for c in app.caption))
        app.button(key='time_model_settings').click().run()
        app.selectbox(key='model_choice').set_value('gpt-6.1-sol').run()
        app.button(key='time_close_settings').click().run()
        app.button(key='ta_open_admin').click().run()
        self.assertEqual(app.selectbox(key='model_choice').value,'gpt-6.1-sol')
        self.assertEqual(app.text_input(key='key_OpenAI 官方').value,'fixture-secret')
        app.selectbox(key='provider_choice').set_value('自定义兼容接口').run()
        app.text_input(key='base_自定义兼容接口').set_value('https://example.org/v1').run()
        self.assertEqual(app.text_input(key='key_自定义兼容接口').value,'')
        for path in Path(self.tmp.name).rglob('*.sqlite3'):
            self.assertNotIn(b'fixture-secret',path.read_bytes())

    def test_key_restores_in_fresh_session_and_deletion_persists(self):
        def new():
            a=AppTest.from_file(str(Path(__file__).with_name('app.py')),default_timeout=30)
            a.query_params['page']='time';a.run();return a
        app=new();app.button(key='time_model_settings').click().run()
        app.text_input(key='key_OpenAI 官方').set_value('fixture-secret').run()
        restored=new()
        self.assertEqual(restored.session_state['_time_connection'].key,'fixture-secret')
        restored.button(key='time_model_settings').click().run()
        restored.button(key='forget_model_key').click().run()
        self.assertEqual(new().session_state['_time_connection'].key,'')
        for path in Path(self.tmp.name).rglob('*'):
            if path.is_file():self.assertNotIn(b'fixture-secret',path.read_bytes())

    def test_keychain_failure_keeps_previous_key(self):
        from core import AppError
        app=AppTest.from_file(str(Path(__file__).with_name('app.py')),default_timeout=30)
        app.query_params['page']='time';app.run()
        app.button(key='time_model_settings').click().run()
        app.text_input(key='key_OpenAI 官方').set_value('fixture-secret').run()
        with patch('model_credentials.save',side_effect=AppError('钥匙串被锁定')):
            app.text_input(key='key_OpenAI 官方').set_value('fixture-new').run()
        self.assertEqual(app.session_state['_time_connection'].key,'fixture-secret')
        self.assertTrue(app.error)

    def test_missing_key_and_api_failure_never_fall_back_to_local(self):
        app=AppTest.from_file(str(Path(__file__).with_name('app.py')),default_timeout=30)
        app.query_params['page']='time';app.run()
        with patch.object(agent.LocalClient,'complete',side_effect=AssertionError('No local fallback')):
            app.chat_input(key='time_chat_input').set_value('我想先明确托福目标').run()
        self.assertFalse(app.exception)
        last=dialog.history(self.cid)[-1]
        self.assertEqual(json.loads(last['body'])['kind'],'error')
        self.assertIn('API Key',last['content'])
        self.assertEqual(dialog.history(self.cid)[-2]['role'],'user')
        app.session_state['_time_connection']=ModelConfig(key='fixture-key')
        with patch('time_chat_page.GPTClient',side_effect=ConnectionError('fixture API failure')),patch.object(agent.LocalClient,'complete',side_effect=AssertionError('No local fallback')):
            app.chat_input(key='time_chat_input').set_value('我想先明确托福目标').run()
        self.assertFalse(app.exception)
        self.assertEqual(json.loads(dialog.history(self.cid)[-1]['body'])['kind'],'error')
        self.assertFalse(db.rows('conversation_facts'))

    def test_empty_widget_mount_does_not_erase_key_but_explicit_clear_does(self):
        app=AppTest.from_file(str(Path(__file__).with_name('app.py')),default_timeout=30)
        app.query_params['page']='time';app.run()
        app.button(key='time_model_settings').click().run()
        app.text_input(key='key_OpenAI 官方').set_value('fixture-secret').run()
        app.button(key='time_close_settings').click().run()
        # A widget can return empty when remounted in a different UI container.
        app.session_state['key_OpenAI 官方']=''
        app.button(key='ta_open_admin').click().run()
        self.assertEqual(app.session_state['_time_connection'].key,'fixture-secret')
        self.assertEqual(app.text_input(key='key_OpenAI 官方').value,'fixture-secret')
        app.text_input(key='key_OpenAI 官方').set_value('').run()
        self.assertEqual(app.session_state['_time_connection'].key,'')
        self.assertFalse(app.exception)
        for path in Path(self.tmp.name).rglob('*.sqlite3'):
            self.assertNotIn(b'fixture-secret',path.read_bytes())

    def test_selected_model_reaches_sdk_and_reply_usage(self):
        import httpx
        from core import GPTClient
        from test_usage import sdk,response
        sent=[]
        def transport(request):
            payload=json.loads(request.content);sent.append(payload)
            output=response(payload['model'])
            output['output'][0]['content'][0]['text']='我们先聊你的目标，再一起安排。'
            return httpx.Response(200,json=output)
        def factory(config,on_usage=None):return GPTClient(config,client=sdk(transport),on_usage=on_usage)
        app=AppTest.from_file(str(Path(__file__).with_name('app.py')),default_timeout=30)
        app.query_params['page']='time'
        app.session_state['_time_connection']=ModelConfig(key='fixture-secret',model='gpt-6.2-sol',reasoning='medium')
        app.run()
        with patch('time_chat_page.GPTClient',side_effect=factory),patch.object(agent.LocalClient,'complete',side_effect=AssertionError('No local model')):
            app.chat_input(key='time_chat_input').set_value('我希望托福短文填空更稳定').run()
        self.assertFalse(app.exception);self.assertFalse(app.error)
        self.assertEqual(sent[0]['model'],'gpt-6.2-sol')
        self.assertEqual(sent[0]['reasoning'],{'effort':'medium'})
        body=json.loads(dialog.history(self.cid)[-1]['body'])
        self.assertEqual(body['usage'][0]['model'],'gpt-6.2-sol')
        self.assertTrue(any('本次实际调用：gpt-6.2-sol' in c.value for c in app.caption))
        self.assertEqual(storage.list_usage()[0]['model'],'gpt-6.2-sol')

if __name__=='__main__':unittest.main(verbosity=2)
