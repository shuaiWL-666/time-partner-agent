"""行为检查使用模拟接口，不消费真实模型额度。"""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from core import *
import storage


class FakeModel:
    def __init__(self, answer):
        self.answer = answer
        self.calls = []

    def complete(self, messages, system, schema=None):
        self.calls.append((messages, system, schema))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


class WorkflowTests(unittest.TestCase):
    def test_confirm_guard_and_edit_return(self):
        state = new_state()
        with self.assertRaises(AppError):
            generate_plan(state, builtins(), demo=True)
        review = update_profile(state, SAMPLE_PROFILE)
        done, answer, sources = generate_plan(review, builtins(), demo=True)
        self.assertEqual(done['stage'], 'done')
        self.assertEqual(review['stage'], 'review')
        self.assertIn('固定模板', answer)
        self.assertTrue(sources)
        edited = update_profile(done, {'materials': ''})
        self.assertEqual(edited['stage'], 'collect')

    def test_model_extraction_requires_evidence(self):
        text = '给设计课同学使用，帮助查阅笔记，资料是课程讲义。'
        model = FakeModel(json.dumps({'audience':'设计课同学','goal':'查阅笔记','materials':'课程讲义'},ensure_ascii=False))
        state, answer = understand_input(new_state(), text, model)
        self.assertEqual(state['stage'], 'review')
        model.answer = '{"audience":"医生","goal":null,"materials":null}'
        with self.assertRaises(AppError):
            understand_input(state, text, model)
        self.assertEqual(state['profile']['audience'], '设计课同学')

    def test_failure_does_not_advance(self):
        state = update_profile(new_state(), SAMPLE_PROFILE)
        before = copy.deepcopy(state)
        with self.assertRaises(AppError):
            generate_plan(state, builtins(), client=FakeModel(AppError('模拟接口失败')))
        self.assertEqual(state, before)
        with self.assertRaises(AppError):
            generate_plan(state, [], demo=True)

    def test_grounded_generation_supplies_sources(self):
        model = FakeModel('建议先搭建聊天界面，再进行资料检索。[1]')
        done, _, hits = generate_plan(update_profile(new_state(), SAMPLE_PROFILE), builtins(), client=model)
        self.assertEqual(done['stage'], 'done')
        self.assertIn(hits[0]['text'], model.calls[0][0][0]['content'])
        model.answer = '不存在的来源 [999]'
        with self.assertRaises(AppError):
            generate_plan(update_profile(new_state(), SAMPLE_PROFILE), builtins(), client=model)

    def test_retrieval_and_missing_results(self):
        hits = retrieve('RAG 状态机 如何配合', builtins())
        self.assertIn('状态机', hits[0]['source'])
        self.assertEqual(retrieve('zxqvzzultraunknown', builtins()), [])
        model = FakeModel('不应调用')
        answer, hits = answer_question('zxqvzzultraunknown', [], builtins(), model)
        self.assertFalse(model.calls)
        self.assertFalse(hits)

    def test_upload_and_duplicate_identity(self):
        a = load_upload('../../笔记.md', '测试 RAG 文本'.encode())
        b = load_upload('笔记.md', '测试 RAG 文本'.encode())
        self.assertEqual(a, b)
        self.assertEqual(a[0]['source'], '笔记.md')
        with self.assertRaises(AppError):
            load_upload('empty.txt', b'')
        with self.assertRaises(AppError):
            load_upload('bad.exe', b'bad')

    def test_semantic_index_guard(self):
        with self.assertRaises(AppError):
            retrieve('RAG', builtins(), semantic={'corpus':'wrong'}, client=FakeModel(''))

    def test_local_storage_does_not_save_credentials(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(storage, 'ROOT', Path(tmp)):
            chat = storage.new_chat('自由聊天')
            chat['api_key'] = 'test-secret-do-not-save'
            storage.save_chat(chat)
            self.assertNotIn('api_key', storage.get_chat(chat['id']))
            self.assertNotIn(b'test-secret-do-not-save', (Path(tmp)/'chatbox.sqlite3').read_bytes())
            storage.add_documents(load_upload('note.txt', b'RAG note'))
            storage.add_documents(load_upload('note.txt', b'RAG note'))
            self.assertEqual(len(storage.documents()), 1)

    def test_safe_connection_validation(self):
        with self.assertRaises(AppError):
            ModelConfig().validate()
        with self.assertRaises(AppError):
            ModelConfig(key='test', base_url='http://example.com/v1').validate()


class APIContractTests(unittest.TestCase):
    def test_responses_and_chat_requests_via_real_sdk(self):
        import httpx
        from openai import OpenAI
        requests = []
        def handle(request):
            payload = json.loads(request.content)
            requests.append(payload)
            if request.url.path.endswith('/responses'):
                data = {'id':'resp_mock','object':'response','created_at':0,'status':'completed','model':DEFAULT_MODEL,'output':[{'id':'msg_mock','type':'message','role':'assistant','status':'completed','content':[{'type':'output_text','text':'模拟协议返回','annotations':[]}]}]}
            else:
                data = {'id':'mock','object':'chat.completion','created':0,'model':DEFAULT_MODEL,'choices':[{'index':0,'message':{'role':'assistant','content':'模拟协议返回'},'finish_reason':'stop'}]}
            return httpx.Response(200, json=data)
        for style in ['responses', 'chat']:
            client = OpenAI(api_key='mock-key',base_url='https://example.test/v1', http_client=httpx.Client(transport=httpx.MockTransport(handle)))
            answer = GPTClient(ModelConfig(key='mock-key',api_style=style),client=client).complete([{'role':'user','content':'你好'}],'中文回复')
            self.assertEqual(answer,'模拟协议返回')
        self.assertFalse(requests[0]['store'])
        self.assertEqual(requests[0]['model'], DEFAULT_MODEL)
        self.assertEqual(requests[0]['reasoning']['effort'],'low')
        self.assertNotIn('temperature',requests[0])
        self.assertNotIn('temperature',requests[1])


if __name__ == '__main__':
    unittest.main(verbosity=2)
