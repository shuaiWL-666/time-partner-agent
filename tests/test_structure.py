"""Package-move regressions: stable data roots, command entry points and reruns."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from streamlit.testing.v1 import AppTest
from time_partner.paths import PROJECT_ROOT
from time_partner.shared import storage, time_store as db, model_credentials
from time_partner.journal import time_reflections
from time_partner.planner import time_reminders


class StructureTests(unittest.TestCase):
    def test_runtime_paths_stay_outside_source_packages(self):
        self.assertEqual(storage.ROOT, PROJECT_ROOT / '.local')
        self.assertEqual(db.ROOT, PROJECT_ROOT / '.local/time-agent')
        self.assertEqual(model_credentials.BINARY, PROJECT_ROOT / '.local/chatbox-credentials')
        self.assertTrue(time_reminders.BINARY.is_relative_to(PROJECT_ROOT / '.local'))
        for resource in ['assets/calendar/index.html', 'assets/floating-agent.js',
                         'prompts/time_partner_prompt.md',
                         'native/macos/credentials_bridge.swift', 'native/macos/reminders_bridge.swift']:
            self.assertTrue((PROJECT_ROOT / resource).is_file(), resource)

    def test_legacy_commands_work_outside_repository(self):
        with tempfile.TemporaryDirectory() as tmp:
            for entry in ['bootstrap.py', 'data_transfer.py', 'setup_macos.py']:
                result = subprocess.run([sys.executable, str(PROJECT_ROOT / entry), '--help'],
                                        cwd=tmp, capture_output=True, text=True, timeout=15)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('usage:', result.stdout)

    def test_calendar_float_and_reflection_survive_entry_reruns(self):
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(storage, 'ROOT', Path(tmp) / 'chat'), \
             patch.object(db, 'ROOT', Path(tmp) / 'time'), \
             patch.object(model_credentials, 'load', return_value=''):
            app = AppTest.from_file(str(PROJECT_ROOT / 'app.py'), default_timeout=45)
            app.query_params['page'] = 'time'
            app.run()
            self.assertFalse(app.exception)
            self.assertEqual(app.title[0].value, '我的计划表')
            app.button(key='open-agent').click().run()
            self.assertFalse(app.exception)
            self.assertTrue(app.chat_input)
            app.button(key='switch-reflections').click().run()
            self.assertFalse(app.exception)
            self.assertEqual(app.title[0].value, '心得卡')
            card = time_reflections.save_card({'day': '2026-12-08', 'title': '重构测试卡',
                                              'content': '隔离测试资料', 'category': '综合'})
            app.run()
            self.assertFalse(app.exception)
            self.assertIn('重构测试卡', '\n'.join(item.value for item in app.markdown))
            app.button(key='switch-calendar').click().run()
            self.assertEqual(app.title[0].value, '我的计划表')
            self.assertEqual(time_reflections.get(card['id'])['content'], '隔离测试资料')


if __name__ == '__main__':
    unittest.main()
