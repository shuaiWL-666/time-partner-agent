"""用量行为测试：SDK mock transport，无真实网络或付费请求。"""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import httpx
from openai import OpenAI
from streamlit.testing.v1 import AppTest

import storage
from core import AppError, GPTClient, ModelConfig
from usage import make_event, summarize


def response(model="gpt-6.2-astra", status="completed", with_usage=True):
    data = {"id": "resp_test", "object": "response", "created_at": 0, "status": status, "model": model,
            "output": [{"id": "msg_test", "type": "message", "role": "assistant", "status": "completed",
                        "content": [{"type": "output_text", "text": "用量测试回复", "annotations": []}]}]}
    if with_usage:
        data["usage"] = {"input_tokens": 1000, "output_tokens": 100, "total_tokens": 1100,
                         "input_tokens_details": {"cached_tokens": 200, "cache_write_tokens": 300,
                                                  "cache_write_tokens_details": {"ttl_30m_tokens": 100, "ttl_12h_tokens": 200}},
                         "output_tokens_details": {"reasoning_tokens": 40}}
    return data


def event(data=None, endpoint="https://api.openai.com/v1", **kwargs):
    return make_event(data or response(), model="gpt-6.2-astra", endpoint=endpoint, operation="responses", elapsed=.1, **kwargs)


def sdk(handler):
    return OpenAI(api_key="mock-secret", base_url="https://example.test/v1", max_retries=0,
                  http_client=httpx.Client(transport=httpx.MockTransport(handler)))


class UsageTests(unittest.TestCase):
    def test_cache_lifetimes_and_reasoning_not_double_counted(self):
        e = event()
        # 500 ordinary*8 + 200 cached*.4 + 100 write*10 + 200 write*20 + 100 out*40
        self.assertAlmostEqual(e["estimated_usd"], .01308)
        self.assertEqual(e["reasoning_tokens"], 40)
        self.assertEqual(e["total_tokens"], 1100)

    def test_long_context_rates_and_snapshot(self):
        d = response("gpt-6.2-sol-2026-11-01")
        d["usage"].update(input_tokens=300000, output_tokens=1000, input_tokens_details={"cached_tokens": 0}, total_tokens=301000)
        self.assertAlmostEqual(event(d)["estimated_usd"], 1.215)

    def test_unknowns_never_appear_as_free(self):
        for e in [event(response(with_usage=False)), event(endpoint="https://proxy.test/v1"), event(response("custom-model"))]:
            self.assertIsNone(e["estimated_usd"])
            self.assertEqual(summarize([e])["unknown_costs"], 1)
        d = response()
        del d["usage"]["input_tokens_details"]["cache_write_tokens_details"]
        self.assertIsNone(event(d)["estimated_usd"])

    def test_chat_completion_usage(self):
        payload = {"id": "chat_test", "object": "chat.completion", "created": 0, "model": "gpt-5.4-mini",
                   "choices": [{"index": 0, "message": {"role": "assistant", "content": "好"}, "finish_reason": "stop"}],
                   "usage": {"prompt_tokens": 1000, "completion_tokens": 100, "total_tokens": 1100,
                             "prompt_tokens_details": {"cached_tokens": 200}, "completion_tokens_details": {"reasoning_tokens": 30}}}
        records = []
        client = GPTClient(ModelConfig(key="mock", model="gpt-5.4-mini", api_style="chat"),
                           client=sdk(lambda req: httpx.Response(200, json=payload)), on_usage=records.append)
        self.assertEqual(client.complete([{"role": "user", "content": "你好"}], "回答"), "好")
        self.assertAlmostEqual(records[0]["estimated_usd"], .001065)

    def test_incomplete_and_network_failure_still_record(self):
        records = []
        client = GPTClient(ModelConfig(key="mock"), client=sdk(lambda req: httpx.Response(200, json=response(status="incomplete"))), on_usage=records.append)
        with self.assertRaises(AppError):
            client.complete([], "test")
        self.assertEqual(records[0]["status"], "incomplete")
        self.assertIsNotNone(records[0]["estimated_usd"])
        def fail(req):
            raise httpx.ConnectError("mock timeout")
        client = GPTClient(ModelConfig(key="mock"), client=sdk(fail), on_usage=records.append)
        with self.assertRaises(Exception):
            client.complete([], "test")
        self.assertEqual(len(records), 2)
        self.assertIsNone(records[-1]["input_tokens"])
        self.assertIsNone(records[-1]["estimated_usd"])

    def test_embedding_batches_survive_partial_failure(self):
        records, requests = [], []
        def handle(req):
            requests.append(json.loads(req.content))
            if len(requests) == 2:
                return httpx.Response(429, json={"error": {"message": "mock quota", "type": "rate_limit"}})
            return httpx.Response(200, json={"object": "list", "model": "text-embedding-3-small",
                "data": [{"object": "embedding", "index": i, "embedding": [0.1, 0.2]} for i in range(32)],
                "usage": {"prompt_tokens": 320, "total_tokens": 320}})
        client = GPTClient(ModelConfig(key="mock"), client=sdk(handle), on_usage=records.append)
        with self.assertRaises(Exception):
            client.embeddings(["a"] * 33, "text-embedding-3-small")
        self.assertEqual(len(records), 2)
        self.assertAlmostEqual(records[0]["estimated_usd"], .0000064)
        self.assertEqual(records[0]["output_tokens"], 0)
        self.assertIsNone(records[1]["estimated_usd"])

    def test_persistence_and_secret_exclusion(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(storage, "ROOT", Path(tmp)):
            e = event()
            e.update(chat_id="chat-a", action_id="action-a", purpose="test", api_key="secret-do-not-save", prompt="private-input")
            storage.save_usage(e)
            storage.save_usage(e)
            self.assertEqual(len(storage.list_usage("chat-a")), 1)
            self.assertFalse(storage.list_usage("other"))
            raw = (Path(tmp) / "chatbox.sqlite3").read_bytes()
            self.assertNotIn(b"secret-do-not-save", raw)
            self.assertNotIn(b"private-input", raw)


class UsageUITest(unittest.TestCase):
    def test_model_selection_chat_meter_and_persistent_history(self):
        requests = []
        def handle(req):
            data = json.loads(req.content)
            requests.append(data)
            return httpx.Response(200, json=response(data["model"]))
        def factory(config, on_usage=None):
            return GPTClient(config, client=sdk(handle), on_usage=on_usage)
        with tempfile.TemporaryDirectory() as tmp, patch.object(storage, "ROOT", Path(tmp)), patch("core.GPTClient", side_effect=factory):
            app = AppTest.from_file(str(Path(__file__).with_name("app.py")), default_timeout=30).run()
            self.assertEqual(len(app.selectbox(key="model_choice").options), 11)
            app.selectbox(key="model_choice").set_value("gpt-6.2-sol").run()
            app.text_input(key="key_OpenAI 官方").set_value("mock-secret").run()
            app.chat_input[0].set_value("测试本次用量").run()
            self.assertFalse(app.exception)
            self.assertEqual(requests[0]["model"], "gpt-6.2-sol")
            self.assertEqual(requests[0]["service_tier"], "default")
            self.assertEqual(len(storage.list_usage()), 1)
            self.assertEqual(len(app.session_state.chat["messages"][-1]["usage"]), 1)
            self.assertTrue(any("本次 1 次 API" in c.value for c in app.caption))
            app.radio(key="nav").set_value("用量与费用").run()
            self.assertFalse(app.exception)
            self.assertEqual(len(app.dataframe), 1)
            app.run()
            self.assertEqual(len(storage.list_usage()), 1)
            self.assertEqual(len(requests), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
