"""Boundary/UI checks; actual model inference is separately recorded in evidence."""
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image
from streamlit.testing.v1 import AppTest

from core import AppError, retrieve
import hf_ocr
import storage
from usage import summarize


def fixture(status='success'):
    return {'id': 'test-run', 'name': '实验.png', 'task': '文字', 'model': hf_ocr.REPO,
            'revision': 'test-revision', 'file_sha256': 'a' * 64, 'status': status,
            'created': '2026-11-30T12:00:00+08:00', 'elapsed_seconds': 2.1,
            'pages': [{'page': 1, 'text': 'Hugging Face 接入实验。模型 GLM-OCR。', 'status': status,
                       'input_tokens': 100, 'output_tokens': 20, 'elapsed_seconds': 1.1}]}


class OCRTests(unittest.TestCase):
    def test_file_and_page_validation_before_loading_model(self):
        with self.assertRaises(AppError):
            hf_ocr.inspect_upload('bad.png', b'not an image')
        with self.assertRaises(AppError):
            hf_ocr.inspect_upload('bad.exe', b'123')
        image = io.BytesIO()
        Image.new('RGB', (100, 50), 'white').save(image, format='PNG')
        self.assertEqual(hf_ocr.inspect_upload('example.png', image.getvalue()), 1)
        with self.assertRaises(AppError):
            hf_ocr.recognize('example.png', image.getvalue(), [2])

    def test_incomplete_output_is_not_ingested(self):
        with self.assertRaises(AppError):
            hf_ocr.to_chunks(fixture('incomplete'), {})
        with self.assertRaises(AppError):
            hf_ocr.to_chunks(fixture(), {1: ' '})

    def test_local_usage_and_source_preservation(self):
        result = fixture()
        with tempfile.TemporaryDirectory() as tmp, patch.object(storage, 'ROOT', Path(tmp)):
            chunks = hf_ocr.to_chunks(result, {1: 'Hugging Face 本机模型实验 GLM-OCR'})
            storage.add_documents(chunks)
            storage.add_documents(chunks)
            self.assertEqual(len(storage.documents()), 1)
            hits = retrieve('GLM-OCR', storage.documents())
            self.assertEqual(hits[0]['source'], '实验.png')
            self.assertIn('第 1 页', hits[0]['location'])
            events = list(hf_ocr.usage_events(result, 'chat1'))
            storage.save_usage(events[0]); storage.save_usage(events[0])
            summary = summarize(storage.list_usage())
            self.assertEqual(summary['calls'], 1)
            self.assertEqual(summary['estimated_usd'], 0)
            self.assertEqual(summary['unknown_costs'], 0)
            self.assertEqual(summary['input_tokens'], 100)

    def test_ui_navigation_result_recovery_and_ingestion(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(storage, 'ROOT', Path(tmp)):
            app = AppTest.from_file(str(hf_ocr.ROOT / 'app.py'), default_timeout=30)
            app.query_params['page'] = 'ocr'
            app.run()
            self.assertFalse(app.exception)
            self.assertEqual(app.radio(key='nav').value, '文档识别')
            app.session_state.ocr_result = fixture()
            app.run()
            next(b for b in app.button if b.label == '将完整识别的页面加入资料库').click().run()
            self.assertFalse(app.exception)
            self.assertEqual(len(storage.documents()), 1)
            app.radio(key='nav').set_value('音乐共创').run()
            self.assertFalse(app.exception)
            self.assertEqual(app.radio(key='nav').value, '音乐共创')


if __name__ == '__main__':
    unittest.main(verbosity=2)
