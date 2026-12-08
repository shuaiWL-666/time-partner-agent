"""课堂 MIDI MCP 接入与本机试听渲染。工具代码来源见 vendor/SOURCES.md。"""
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import wave

import mido
import numpy as np

from core import AppError

ROOT = Path(__file__).resolve().parent
SERVER = ROOT / "vendor/daw-midi-generator-mcp/midi_generator_server.py"
ALLOWED_TOOLS = {"generate_melody", "generate_chord_progression", "generate_bass_line", "generate_drum_pattern", "create_full_arrangement"}


class MusicMCP:
    def __init__(self, output):
        output.mkdir(parents=True, exist_ok=True)
        env = {k: os.environ[k] for k in ("PATH", "LANG", "SYSTEMROOT") if k in os.environ}
        env["CHATBOX_MIDI_OUTPUT"] = str(output.resolve())
        self.process = subprocess.Popen([sys.executable, str(SERVER)], cwd=output, env=env,
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                        text=True, encoding="utf-8", bufsize=1)
        self.messages = queue.Queue()
        self.counter = 0
        def reader():
            for line in self.process.stdout:
                try:
                    self.messages.put(json.loads(line))
                except ValueError:
                    pass  # Upstream prints startup notices to stdout.
            self.messages.put(None)
        self.reader = threading.Thread(target=reader, daemon=True)
        self.reader.start()
        try:
            self.request("initialize", {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "chatbox-music", "version": "1.0"}})
            self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        except Exception:
            self.close()
            raise

    def send(self, payload):
        self.process.stdin.write(json.dumps(payload) + "\n")
        self.process.stdin.flush()

    def request(self, method, params):
        self.counter += 1
        request_id = self.counter
        self.send({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
        for _ in range(40):
            try:
                message = self.messages.get(timeout=25)
            except queue.Empty:
                raise AppError("本地作曲工具响应超时，请重试。") from None
            if message is None:
                raise AppError("本地作曲工具已退出，请检查项目中的 mcp / mido 依赖。")
            if message.get("id") == request_id:
                if "error" in message:
                    raise AppError("本地作曲工具拒绝了本次参数。请检查速度、调式和小节数。")
                return message.get("result", {})
        raise AppError("本地作曲工具未返回有效结果。")

    def tools(self):
        return self.request("tools/list", {}).get("tools", [])

    def call(self, name, arguments):
        if name not in ALLOWED_TOOLS:
            raise AppError("未开放这个作曲工具。")
        result = self.request("tools/call", {"name": name, "arguments": arguments})
        text = "\n".join(c.get("text", "") for c in result.get("content", []))
        if result.get("isError") or text.startswith("Error:"):
            raise AppError("本地作曲工具执行失败，请检查参数后重试。")
        return text

    def close(self):
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=3)
        for stream in (self.process.stdin, self.process.stdout):
            if stream:
                stream.close()
        self.reader.join(timeout=1)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


def merge_midi(paths, destination):
    combined = mido.MidiFile(ticks_per_beat=480)
    for i, path in enumerate(paths):
        original = mido.MidiFile(path)
        if original.ticks_per_beat != 480:
            raise AppError("MIDI 时间单位与课堂工具不一致。")
        drum = "drum" in path.name
        channel = 9 if drum else i % 9
        for track in original.tracks:
            copied = mido.MidiTrack()
            copied.append(mido.MetaMessage("track_name", name=path.stem, time=0))
            if not drum:
                copied.append(mido.Message("program_change", program=32 if "bass" in path.name else 0, channel=channel, time=0))
            for msg in track:
                copied.append(msg.copy(channel=channel) if hasattr(msg, "channel") else msg.copy())
            combined.tracks.append(copied)
    combined.save(destination)
    return destination


def render_wav(midi_path, destination):
    """Simple synthesized preview, not a sampled instrument or finished recording."""
    notes, active, current = [], {}, 0.0
    for msg in mido.MidiFile(midi_path):
        current += msg.time
        if msg.type not in {"note_on", "note_off"}:
            continue
        k = (msg.channel, msg.note)
        if msg.type == "note_on" and msg.velocity > 0:
            if k in active:
                start, velocity = active.pop(k)
                notes.append((start, current, msg.note, velocity, msg.channel))
            active[k] = (current, msg.velocity)
        elif k in active:
            start, velocity = active.pop(k)
            notes.append((start, current, msg.note, velocity, msg.channel))
    if not notes:
        raise AppError("生成的 MIDI 中没有可试听的音符。")
    duration = max(n[1] for n in notes) + .5
    if duration > 110:
        raise AppError("小样超过 110 秒，请减少小节数。")
    sr = 22050
    buffer = np.zeros(int(duration * sr), dtype=np.float32)
    rng = np.random.default_rng(42)
    for start, end, note, velocity, channel in notes:
        i = int(start * sr)
        length = max(1, int((end - start) * sr))
        if channel == 9:
            length = max(length, int(.12 * sr))
        length = min(length, len(buffer) - i)
        t = np.arange(length) / sr
        frequency = 440 * 2 ** ((note - 69) / 12)
        if channel == 9:
            signal = np.sin(2 * np.pi * 55 * t) if note == 36 else rng.uniform(-1, 1, length)
            signal *= np.exp(-25 * t)
        else:
            signal = (np.sin(2 * np.pi * frequency * t) + .25 * np.sin(4 * np.pi * frequency * t)) * np.exp(-2.8 * t)
            signal *= np.minimum(t / .006, 1) * np.minimum(np.maximum((length / sr - t) / .02, 0), 1)
        buffer[i:i + length] += signal * (velocity / 127) * .22
    peak = float(np.max(np.abs(buffer)))
    if not peak:
        raise AppError("试听音频为空，请重新生成。")
    pcm = np.clip(buffer / peak * .85, -1, 1)
    with wave.open(str(destination), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sr)
        wav.writeframes((pcm * 32767).astype("<i2").tobytes())
    return round(duration, 2)
