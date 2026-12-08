"""真实本地 MIDI MCP 与 WAV 验证；GPT 使用模拟接口。"""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import wave

import mido
import numpy as np
from streamlit.testing.v1 import AppTest

from core import AppError
from music_core import *
import storage


class MusicTests(unittest.TestCase):
    def test_confirmation_and_parameters(self):
        state = new_music_state()
        with self.assertRaises(AppError):
            compose(state, confirmed=True)
        state = update_music(state, SAMPLE)
        with self.assertRaises(AppError):
            compose(state, confirmed=False)
        before = copy.deepcopy(state)
        with self.assertRaises(AppError):
            update_music(state, {"bpm": 0})
        self.assertEqual(before, state)
        self.assertEqual(update_music(state, {"emotion": ""})["stage"], "collect")

    def test_real_mcp_midi_wav_and_archive(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(storage, "ROOT", Path(tmp)):
            state = update_music(new_music_state(), {**SAMPLE, "bars": 2, "bpm": 120, "style": "house"})
            done, artifact = compose(state, confirmed=True)
            self.assertEqual(done["stage"], "done")
            self.assertEqual(state["stage"], "review")
            midi = mido.MidiFile(artifact_file(artifact["midi"]))
            self.assertAlmostEqual(midi.length, 4.0, places=2)
            self.assertTrue(any(m.type == "note_on" and m.channel == 9 for m in midi))
            with wave.open(str(artifact_file(artifact["wav"]))) as wav:
                self.assertEqual(wav.getframerate(), 22050)
                self.assertAlmostEqual(wav.getnframes() / wav.getframerate(), 4.5, places=2)
                samples = np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2")
                self.assertGreater(np.max(np.abs(samples)), 1000)
            chat = storage.new_chat("音乐共创", True)
            chat["state"] = done
            storage.save_chat(chat)
            self.assertEqual(storage.get_chat(chat["id"])["state"]["artifacts"][0]["id"], artifact["id"])
            answer, sources = explain(artifact)
            self.assertIn("未调用 GPT", answer)
            self.assertTrue(sources)
            self.assertEqual(update_music(done, {"bpm": 100})["stage"], "review")
            with self.assertRaises(AppError):
                artifact_file("../README.md")

    def test_model_update_does_not_authorize_generation(self):
        class Fake:
            def complete(self, *args, **kwargs):
                return json.dumps({"reply": "我们先试试这个方向。", "updates": SAMPLE}, ensure_ascii=False)
        state, reply = discuss(new_music_state(), "载入例子", [], Fake())
        self.assertEqual(state["stage"], "review")
        self.assertFalse(state["confirmed"])


class MusicUI(unittest.TestCase):
    def test_actual_local_demo(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(storage, "ROOT", Path(tmp)):
            app = AppTest.from_file(str(Path(__file__).with_name("app.py")), default_timeout=45).run()
            self.assertEqual(app.selectbox(key="model_choice").value, "gpt-6-luna")
            app.radio(key="runtime").set_value("离线流程演示").run()
            app.radio(key="nav").set_value("音乐共创").run()
            button = lambda label: next(b for b in app.button if b.label == label)
            self.assertTrue(button("确认草案并生成音乐").disabled)
            button("载入「江南听雨」示例").click().run()
            self.assertEqual(app.session_state.chat["state"]["stage"], "review")
            button("确认草案并生成音乐").click().run()
            self.assertFalse(app.exception)
            self.assertEqual(app.session_state.chat["state"]["stage"], "done")
            self.assertTrue(app.session_state.chat["state"]["artifacts"])
            button("查看资料与解读").click().run()
            self.assertFalse(app.exception)
            self.assertTrue(app.session_state.chat["state"]["artifacts"][0]["sources"])
            self.assertFalse(storage.list_usage())


if __name__ == "__main__":
    unittest.main(verbosity=2)
