"""Streamlit 实际脚本交互检查：离线模式，不请求真实模型。"""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from streamlit.testing.v1 import AppTest
import storage


class UIFlowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.patch = patch.object(storage, 'ROOT', Path(self.tmp.name))
        self.patch.start()
        self.app = AppTest.from_file(str(Path(__file__).with_name('app.py')), default_timeout=30).run()

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def button(self, label):
        return next(b for b in self.app.button if b.label == label)

    def test_classroom_workflow(self):
        self.assertFalse(self.app.exception)
        self.button('测试连接').click().run()
        self.assertTrue(self.app.error)
        self.app.radio(key='runtime').set_value('离线流程演示').run()
        self.app.radio(key='nav').set_value('示例 Agent').run()
        self.button('载入一组示例需求').click().run()
        self.assertEqual(self.app.session_state.chat['state']['stage'], 'review')
        self.button('确认需求并生成方案').click().run()
        self.assertFalse(self.app.exception)
        self.assertEqual(self.app.session_state.chat['state']['stage'], 'done')
        self.assertIn('固定模板', self.app.session_state.chat['messages'][-1]['content'])
        self.assertTrue(self.app.session_state.chat['messages'][-1]['sources'])
        self.app.chat_input[0].set_value('RAG 和状态机').run()
        self.assertFalse(self.app.exception)
        self.assertIn('未调用 GPT',self.app.session_state.chat['messages'][-1]['content'])
        self.button('新建对话').click().run()
        self.assertEqual(self.app.session_state.chat['state']['stage'], 'collect')
        self.assertFalse(self.app.session_state.chat['messages'])
        archived = storage.list_chats()[0][0]
        self.app.selectbox(key='archive').set_value(archived).run()
        self.assertEqual(self.app.session_state.chat['state']['stage'], 'done')

    def test_knowledge_settings_persist_between_views(self):
        self.app.radio(key='nav').set_value('资料库').run()
        self.app.checkbox(key='use_builtin').uncheck().run()
        self.assertFalse(self.app.session_state.kb_include)
        self.app.radio(key='nav').set_value('自由聊天').run()
        self.assertFalse(self.app.session_state.kb_include)
        self.app.radio(key='nav').set_value('资料库').run()
        self.assertFalse(self.app.checkbox(key='use_builtin').value)
        self.app.checkbox(key='use_builtin').check().run()
        self.assertTrue(self.app.session_state.kb_include)


if __name__ == '__main__':
    unittest.main(verbosity=2)
