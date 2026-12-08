"""行为检查使用模拟接口，不消费真实模型额度。"""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from time_partner.shared.core import *
from time_partner.shared import storage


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
