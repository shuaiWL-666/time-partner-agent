"""
意境作曲与音乐溯源助手（Prompt + GitHub 本地 MIDI MCP + 本地音乐库 RAG + Streamlit 实时状态）

前置准备：
    1. 下载 https://github.com/s2d01/daw-midi-generator-mcp 并执行 pip install mcp mido
    2. 在本目录运行：streamlit run music_composer_agent.py
    3. 左边栏填入 CloseAI Key 与 midi_generator_server.py 路径，点“连接本地 MIDI MCP”即可演示
"""

import json
import math
import os
import re
import struct
import subprocess
import sys
import time
import wave

import streamlit as st
from openai import OpenAI
from pypdf import PdfReader

TITLE = "🎼 意境作曲与音乐溯源助手"
BASE_URL = "https://api.openai-proxy.org/v1"
APP_DIR = os.path.dirname(os.path.abspath(__file__))
LOCAL_INDEX_FILE = os.path.join(APP_DIR, "music_rag_index.json")
GTZAN_AUDIO_DIR = os.path.join(APP_DIR, "datasets", "gtzan_audio")
MUSIC_BOOK_FILE = os.path.join(APP_DIR, "datasets", "a_complete_history_of_music.txt")
GTZAN_CLAP_INDEX_FILE = os.path.join(APP_DIR, "gtzan_clap_audio_index.json")
CLAP_MODEL_ID = "laion/clap-htsat-unfused"

DEFAULT_BRIEF = {
    "theory_level": None,
    "emotion": None,
    "imagery": None,
    "environment": None,
    "bpm": None,
    "scale": None,
    "style": None,
    "bars": None,
    "confirmed": False,
}

SYSTEM_PROMPT = """你是一位耐心、懂作曲也懂音乐史的 AI 音乐共创搭档，聊天风格像坐在咖啡馆里一起写歌的朋友。

【对话风格硬规则（非常重要！）】
- 严禁使用数字编号（1. 2. 3.）或项目符号（- / •）列问卷式问题清单，始终用自然流畅的对话段落交流。
- **严禁脑补乱填，不确定的必须追问**：只有用户**明确提到或明确点头同意**的维度才能调用 `update_composition_brief` 写入；凡是用户没说过或不确定的项（比如乐理水平、情绪倾向、是否同意某个 BPM/调式方案），绝对不能擅自猜测填进去，必须留空并通过自然对话确认。
- **按主题自然推进，不要一个字段一个字段挤牙膏**：
  - 用户原话里明确说出的信息（如“江南梅雨，独坐古镇听雨”里的画面与环境）可以一次性保存，避免重复追问；
  - 围绕当前还没聊清的 1 个主题（例如先聊“乐理熟悉度 + 情绪感受”，下一轮再给出“速度/调式/风格/小节数”打包建议请用户确认），用 3–4 句自然口语推进。
- 示范语气（学习这种聊天感，不要照抄）：
  “江南梅雨、独坐古镇听雨这画面太有味道了！你平时接触过乐理吗，还是纯凭感觉听歌？顺便聊聊这阵雨给你的是安静治愈感，还是带一点淡淡的孤单呀？”

【阶段一：合作共创与结构化收集（必填维度收齐前不要调用作曲工具！）】
1. 先摸底乐理熟悉度（theory_level：零基础 / 懂一点 / 熟悉乐理），并严格按对方水平切换提问方式：
   - **如果用户是“零基础”或“懂一点”**：**严禁直接考专业术语**（不要直接问“你要多少 BPM / 什么调式 / 几个小节”）。先聊用户能轻松回答的感受与场景（核心情绪 emotion、脑海画面 imagery、所处环境 environment）；聊完感受后，**由你主动把这些感受翻译成具体的音乐参数建议**（bpm、scale、style、bars），用生活比喻顺手科普并让用户凭直觉二选一或点头确认（例如：“这种雨夜发呆的感觉，我建议节奏定在 72 BPM——差不多是安静坐着的心跳速度；音阶用听起来温润留白的五声音阶，先写个 8 小节大约二十来秒的小样。你觉得这个方向对味吗，还是想更轻快或更偏爵士一点？”）。用户只要用大白话同意或微调，你就自己在后台把对应的数字和英文参数写入 `update_composition_brief`。
   - **如果用户是“熟悉乐理”**：可以直接高效讨论 BPM、调式色彩（major / minor / pentatonic）、风格织体与小节数。
2. 每当用户自然提到或同意某一项（emotion / imagery / environment / bpm / scale / style / bars），立刻在后台调用 `update_composition_brief` 默默保存，不需要在聊天里提“字段”或“档案”。
3. 信息都聊得差不多时，用一段自然的话总结你的作曲草案（不要列枯燥表单），等用户明确同意后再把 `confirmed` 设为 True。

【阶段二：生成 MIDI、RAG 检索相似片段与科普解读】
4. 调用本地 MIDI MCP 生成真实 .mid 文件后，如果开启了本地 RAG，再调用 `search_music_knowledge` 检索相近流派、历史人物或真实音乐片段。
5. 输出解读时结合用户的乐理熟悉度，用自然段落聊清楚：① 这首自创 MIDI 的乐理亮点；② 检索到的相似真实音乐片段有什么曲风/配器特点、和我们的曲子哪里像；③ 顺口问问用户下一轮想怎么微调。"""




class LocalMCPClient:
    def __init__(self, command, args):
        self.process = subprocess.Popen(
            [command, *args],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            bufsize=1,
        )
        self._id = 0
        self._request(
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "music-composer-agent", "version": "1.0"},
            },
        )
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def _send(self, payload):
        self.process.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
        self.process.stdin.flush()

    def _request(self, method, params=None):
        self._id += 1
        req_id = self._id
        self._send(
            {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}}
        )
        while True:
            line = self.process.stdout.readline()
            if not line:
                err = self.process.stderr.read() if self.process.stderr else ""
                raise RuntimeError(f"本地 MCP 已退出：{err.strip() or '无输出'}")
            try:
                msg = json.loads(line.strip())
            except json.JSONDecodeError:
                continue
            if msg.get("id") == req_id:
                if "error" in msg:
                    raise RuntimeError(f"MCP 错误：{msg['error']}")
                return msg.get("result", {})

    def list_tools(self):
        return self._request("tools/list").get("tools", [])

    def call_tool(self, name, arguments):
        result = self._request("tools/call", {"name": name, "arguments": arguments})
        blocks = result.get("content", [])
        return (
            "\n".join(b.get("text", json.dumps(b, ensure_ascii=False)) for b in blocks)
            if blocks
            else json.dumps(result, ensure_ascii=False)
        )

    def close(self):
        if self.process and self.process.poll() is None:
            self.process.terminate()


def mcp_tools_to_openai_tools(mcp_tools):
    return [
        {
            "type": "function",
            "name": t["name"],
            "description": t.get("description") or t["name"],
            "parameters": t.get("inputSchema") or {"type": "object", "properties": {}},
        }
        for t in mcp_tools
    ]


def cosine_similarity(a, b):
    dot = sum(x * y for x, y in zip(a, b))
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def chunk_text(text, chunk_size=1000, overlap=150):
    chunks, start = [], 0
    while start < len(text):
        part = text[start : start + chunk_size].strip()
        if part:
            chunks.append(part)
        start += max(1, chunk_size - overlap)
    return chunks


def read_local_text_sources(data_path):
    """读取本地单个 .txt/.md/.pdf 文件，或递归读取整个文件夹内的文本文档。"""
    data_path = (data_path or "").strip().strip("'\"")
    if not data_path or not os.path.exists(data_path):
        return []
    files = []
    if os.path.isfile(data_path):
        files.append(data_path)
    else:
        for root, _, names in os.walk(data_path):
            for n in sorted(names):
                if n.lower().endswith((".txt", ".md", ".pdf")):
                    files.append(os.path.join(root, n))
    raw = []
    for fp in files:
        fname = os.path.basename(fp)
        if fp.lower().endswith(".pdf"):
            text = "\n".join((p.extract_text() or "") for p in PdfReader(fp).pages)
        else:
            text = open(fp, "r", encoding="utf-8", errors="ignore").read()
        parts = chunk_text(text, chunk_size=1000, overlap=150)
        for i, p in enumerate(parts):
            raw.append({"source": f"{fname} (Chunk {i + 1}/{len(parts)})", "text": p})
    return raw


def load_or_build_music_index(client, text_data_path=None, force_rebuild=False):
    if os.path.exists(LOCAL_INDEX_FILE) and not force_rebuild:
        with open(LOCAL_INDEX_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    target = text_data_path or MUSIC_BOOK_FILE
    raw = read_local_text_sources(target)
    if not raw:
        raise FileNotFoundError(
            f"未在 `{target}` 找到 .txt / .md / .pdf 文档，请先下载音乐史图书放进 datasets/ 目录并在侧边栏填入正确路径。"
        )
    texts = [item["text"] for item in raw]
    vectors = []
    for i in range(0, len(texts), 50):
        resp = client.embeddings.create(
            model="text-embedding-3-small", input=texts[i : i + 50]
        )
        vectors.extend([d.embedding for d in resp.data])
    indexed = [
        {
            "source": it.get("source", "music_dataset"),
            "text": it["text"],
            "embedding": v,
        }
        for it, v in zip(raw, vectors)
    ]
    with open(LOCAL_INDEX_FILE, "w", encoding="utf-8") as f:
        json.dump(indexed, f, ensure_ascii=False)
    return indexed


def midi_to_wav(midi_path, wav_path, sr=22050):
    """用纯 Python（mido + 简易钢琴音色合成）把 .mid 渲染成可播放的 .wav，无需 FluidSynth。"""
    import mido

    mid = mido.MidiFile(midi_path)
    notes, active, cur_t = [], {}, 0.0
    for msg in mid:
        cur_t += msg.time
        if msg.type == "note_on" and msg.velocity > 0:
            active[msg.note] = (cur_t, msg.velocity)
        elif msg.type in ("note_off", "note_on") and msg.note in active:
            start_t, vel = active.pop(msg.note)
            notes.append((start_t, cur_t, msg.note, vel))
    for note, (start_t, vel) in active.items():
        notes.append((start_t, cur_t + 0.4, note, vel))
    total_sec = min(max((n[1] for n in notes), default=4.0) + 0.5, 30.0)
    buf = [0.0] * int(total_sec * sr)
    for start_t, end_t, note, vel in notes:
        freq = 440.0 * (2.0 ** ((note - 69) / 12.0))
        i0, i1 = int(start_t * sr), min(int(end_t * sr), len(buf))
        amp = (vel / 127.0) * 0.25
        for i in range(i0, i1):
            t = (i - i0) / sr
            env = math.exp(-3.0 * t)
            buf[i] += amp * env * (
                math.sin(2 * math.pi * freq * t) + 0.3 * math.sin(4 * math.pi * freq * t)
            )
    peak = max((abs(x) for x in buf), default=1.0) or 1.0
    pcm = b"".join(
        struct.pack("<h", int(max(-1.0, min(1.0, x / peak * 0.9)) * 32767)) for x in buf
    )
    with wave.open(wav_path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm)
    return wav_path


def read_wav_mono_48k(wav_path, max_sec=10):
    """读取本地 .wav 并重采样到 48kHz 单声道（CLAP 所需输入格式）。"""
    import numpy as np

    with wave.open(wav_path, "rb") as wf:
        sr, ch, sw = wf.getframerate(), wf.getnchannels(), wf.getsampwidth()
        raw = wf.readframes(min(wf.getnframes(), sr * max_sec))
    dtype = np.int16 if sw == 2 else np.int32
    audio = np.frombuffer(raw, dtype=dtype).astype(np.float32) / float(2 ** (8 * sw - 1))
    if ch > 1:
        audio = audio.reshape(-1, ch).mean(axis=1)
    if sr != 48000 and len(audio) > 1:
        x_old = np.linspace(0, 1, len(audio))
        x_new = np.linspace(0, 1, int(len(audio) * 48000 / sr))
        audio = np.interp(x_new, x_old, audio).astype(np.float32)
    return audio


def scan_local_wav_files(audio_dir):
    """扫描本地音频数据集文件夹下的所有 .wav 文件（子文件夹名自动作为流派标签）。"""
    audio_dir = (audio_dir or "").strip().strip("'\"")
    if not audio_dir or not os.path.isdir(audio_dir):
        raise FileNotFoundError(f"找不到音频文件夹：{audio_dir}（请先下载 .wav 音频放进该目录）")
    files = []
    for root, _, names in os.walk(audio_dir):
        genre = os.path.basename(root)
        for n in sorted(names):
            if n.lower().endswith(".wav"):
                files.append((genre, n, os.path.join(root, n)))
    if not files:
        raise FileNotFoundError(f"目录 `{audio_dir}` 里还没有 .wav 音频文件")
    return files


@st.cache_resource(show_spinner="正在加载 Hugging Face 开源音频模型 laion/clap-htsat-unfused……")
def get_clap_model():
    from transformers import ClapModel, ClapProcessor

    processor = ClapProcessor.from_pretrained(CLAP_MODEL_ID)
    model = ClapModel.from_pretrained(CLAP_MODEL_ID)
    model.eval()
    return processor, model


def embed_audio_clap(wav_path):
    import torch

    processor, model = get_clap_model()
    audio = read_wav_mono_48k(wav_path)
    inputs = processor(audio=audio, sampling_rate=48000, return_tensors="pt")
    with torch.no_grad():
        feat = model.get_audio_features(**inputs)
        if not isinstance(feat, torch.Tensor):
            feat = feat.pooler_output
        feat = feat / feat.norm(p=2, dim=-1, keepdim=True)
    return feat[0].cpu().tolist()


def embed_text_clap(text):
    import torch

    processor, model = get_clap_model()
    inputs = processor(text=[text], return_tensors="pt", padding=True)
    with torch.no_grad():
        feat = model.get_text_features(**inputs)
        if not isinstance(feat, torch.Tensor):
            feat = feat.pooler_output
        feat = feat / feat.norm(p=2, dim=-1, keepdim=True)
    return feat[0].cpu().tolist()


def load_or_build_gtzan_clap_index(audio_dir=GTZAN_AUDIO_DIR, force_rebuild=False):
    if os.path.exists(GTZAN_CLAP_INDEX_FILE) and not force_rebuild:
        with open(GTZAN_CLAP_INDEX_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    wav_items = scan_local_wav_files(audio_dir)
    indexed, skipped = [], []
    for genre, fname, path in wav_items:
        if fname.startswith("."):
            continue
        try:
            vec = embed_audio_clap(path)
        except Exception as err:
            skipped.append((fname, str(err)))
            continue
        indexed.append(
            {
                "source": f"{genre} ({fname})",
                "genre": genre,
                "file": fname,
                "audio_path": path,
                "embedding": vec,
            }
        )
    if not indexed:
        sample_name, sample_err = skipped[0] if skipped else ("未知", "无有效音频")
        raise ValueError(f"所有 .wav 文件均读取失败（例如 `{sample_name}`：{sample_err}）")
    with open(GTZAN_CLAP_INDEX_FILE, "w", encoding="utf-8") as f:
        json.dump(indexed, f, ensure_ascii=False)
    return indexed


def search_music_knowledge(
    query, client, use_audio_rag=True, use_text_rag=True, query_wav_path=None, audio_dir=None, text_path=None
):
    payload, audio_hits = {}, []

    if use_audio_rag:
        indexed = load_or_build_gtzan_clap_index(audio_dir=audio_dir or GTZAN_AUDIO_DIR)
        q_vec = (
            embed_audio_clap(query_wav_path)
            if (query_wav_path and os.path.exists(query_wav_path))
            else embed_text_clap(query)
        )
        match_type = (
            "纯音频听感匹配 (Audio→Audio)" if query_wav_path else "跨模态文本搜音频 (Text→Audio)"
        )
        scored = sorted(
            ((sum(a * b for a, b in zip(q_vec, it["embedding"])), it) for it in indexed),
            key=lambda x: x[0],
            reverse=True,
        )
        audio_hits = [
            {
                "source": it["source"],
                "genre": it["genre"],
                "file": it["file"],
                "audio_path": it["audio_path"],
                "score": round(float(s), 3),
                "match_type": match_type,
            }
            for s, it in scored[:3]
        ]
        payload["audio_matches"] = audio_hits

    if use_text_rag:
        book_query = (
            " ".join(dict.fromkeys(h["genre"] for h in audio_hits)) + f" {query}"
            if audio_hits
            else query
        )
        book_indexed = load_or_build_music_index(client, text_data_path=text_path)
        bq_vec = (
            client.embeddings.create(model="text-embedding-3-small", input=[book_query])
            .data[0]
            .embedding
        )
        book_scored = sorted(
            ((cosine_similarity(bq_vec, it["embedding"]), it) for it in book_indexed),
            key=lambda x: x[0],
            reverse=True,
        )
        payload["music_history_book_matches"] = [
            {"source": it["source"], "score": round(s, 3), "text": it["text"]}
            for s, it in book_scored[:3]
        ]

    return json.dumps(payload, ensure_ascii=False), audio_hits


UPDATE_BRIEF_TOOL = {
    "type": "function",
    "name": "update_composition_brief",
    "description": "当用户在对话中提供了乐理熟悉度、核心情绪、想象意境、所处环境、BPM、调式、风格、小节数或确认生成时，调用此工具写入结构化用户需求档案。",
    "parameters": {
        "type": "object",
        "properties": {
            "theory_level": {"type": "string", "enum": ["零基础", "懂一点", "熟悉乐理"]},
            "emotion": {"type": "string", "description": "核心情绪基调，如 孤独沉思 / 微醺放松 / 淡淡怀旧 / 雀跃轻快"},
            "imagery": {"type": "string", "description": "用户想象的画面与意境，如 江南梅雨青石板 / 霓虹雨夜 / 落日海面"},
            "environment": {"type": "string", "description": "用户当下所处环境或聆听场景，如 深夜宿舍书桌 / 古镇窗边听雨 / 咖啡馆自习"},
            "bpm": {"type": "integer", "description": "速度 BPM，如 72"},
            "scale": {"type": "string", "enum": ["major", "minor", "pentatonic"]},
            "style": {"type": "string", "description": "音乐风格，如 江南抒情 / 午夜爵士 / Lo-fi"},
            "bars": {"type": "integer", "description": "小节数，如 8 或 16"},
            "confirmed": {"type": "boolean", "description": "用户是否已确认作曲方案可以生成"},
        },
    },
}

KB_TOOL_DEF = {
    "type": "function",
    "name": "search_music_knowledge",
    "description": "在本地音乐知识库（GTZAN + CLAP 纯音频匹配库，或音乐史文字库）中检索最相似的真实音乐片段、流派与音乐史参考资料。",
    "parameters": {
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "检索描述，如：pentatonic 72 BPM 雨夜 抒情 / mellow slow piano rain",
            }
        },
        "required": ["query"],
    },
}


def extract_midi_paths(text):
    """兼容完整路径（含空格）以及 create_full_arrangement 只返回文件名的情况。"""
    default_midi_dir = os.path.expanduser("~/Music/DAW/Claude_MIDI")
    dir_match = re.search(r"All saved to:\s*(.+)", text)
    search_dirs = [default_midi_dir]
    if dir_match:
        d = dir_match.group(1).strip()
        if os.path.isdir(d) and d not in search_dirs:
            search_dirs.insert(0, d)

    candidates = []
    for m in re.findall(r"File:\s*(.+?\.mid)", text):
        candidates.append(m.strip())
    for m in re.findall(r"[^\s'\"`<>:,;]+\.mid", text):
        candidates.append(m.strip())

    found = []
    for c in candidates:
        resolved = None
        if os.path.exists(c):
            resolved = c
        else:
            for d in search_dirs:
                alt = os.path.join(d, os.path.basename(c))
                if os.path.exists(alt):
                    resolved = alt
                    break
        if resolved and resolved not in found:
            found.append(resolved)
    return found


def run_agent_live(
    client, model, mcp_client, mcp_tools, use_audio_rag, use_text_rag, audio_dir, text_path, use_web
):
    steps, midi_files, similar_clips = [], [], []
    latest_wav_path = None

    with st.status(
        "🧠 步骤 1（Prompt + 结构化档案）：AI 正在与你共创并检查必填创作维度……", expanded=True
    ) as status:
        for _ in range(8):
            missing = [k for k, v in st.session_state.brief.items() if not v]
            level = st.session_state.brief.get("theory_level") or "未确认"
            output_hint = {
                "零基础": "输出风格要求：严禁照搬工具返回的 DAW 等专业词，只引导用户点上方播放器试听，并用生活比喻讲解乐理与相似曲目。",
                "懂一点": "输出风格要求：引导点上方播放器试听，可简短提一句下载 .mid 后能用库乐队换乐器，配合通俗乐理解释。",
                "熟悉乐理": "输出风格要求：可正常讨论 DAW 编曲精修、调式音阶、和弦进行与相似曲目的编曲特征。",
            }.get(level, "先温和确认用户对乐理的熟悉程度。")
            dynamic_instructions = (
                f"{SYSTEM_PROMPT}\n\n"
                f"当前已收集的用户结构化档案：{json.dumps(st.session_state.brief, ensure_ascii=False)}\n"
                f"尚未收齐的必填项：{missing}\n"
                f"{output_hint}\n"
                f"强规则：只把用户已经明确表达或明确同意的维度写入 `update_composition_brief`，凡是未明确或不确定的项严禁脑补乱填，必须留空并按主题合并成一段自然对话追问确认（不列编号/项目符号清单，也不逐个挤牙膏），未收齐前严禁调用作曲 MCP。"
            )
            tools = [UPDATE_BRIEF_TOOL]
            if not missing:
                tools += mcp_tools_to_openai_tools(mcp_tools)
                if use_audio_rag or use_text_rag:
                    tools.append(KB_TOOL_DEF)
                if use_web:
                    tools.append({"type": "web_search"})

            response = client.responses.create(
                model=model,
                instructions=dynamic_instructions,
                input=st.session_state.history,
                tools=tools,
            )
            st.session_state.history += response.output

            for item in response.output:
                if item.type == "web_search_call":
                    msg = "🔍 **辅助溯源（联网搜索）**：正在联网查找音乐史资料"
                    st.write(msg)
                    steps.append(msg)

            calls = [item for item in response.output if item.type == "function_call"]
            if not calls:
                label = (
                    "✅ 共创、作曲与相似音乐检索已完成（点击展开步骤）"
                    if midi_files
                    else "💬 本轮共创与需求收集已完成（点击展开查看更新记录）"
                )
                status.update(label=label, state="complete")
                return response.output_text, steps, midi_files, similar_clips

            for call in calls:
                args = json.loads(call.arguments or "{}")
                if call.name == "update_composition_brief":
                    for k, v in args.items():
                        if k in st.session_state.brief and v is not None:
                            st.session_state.brief[k] = v
                    rem = [k for k, v in st.session_state.brief.items() if not v]
                    msg = f"📝 **步骤 1（结构化档案更新）**：写入 `{args}` ｜ 剩余未填：`{rem or '已全部收齐'}`"
                    st.write(msg)
                    steps.append(msg)
                    result = json.dumps(
                        {"brief": st.session_state.brief, "missing": rem},
                        ensure_ascii=False,
                    )
                elif call.name == "search_music_knowledge":
                    active_modes = []
                    if use_audio_rag:
                        active_modes.append("GTZAN+CLAP 纯音频匹配")
                    if use_text_rag:
                        active_modes.append("本地音乐史图书索引")
                    mode_label = " + ".join(active_modes)
                    msg = f"📚 **步骤 3（本地 RAG · {mode_label}）**：检索 `{args.get('query', '')}`"
                    st.write(msg)
                    steps.append(msg)
                    result, hits = search_music_knowledge(
                        args.get("query", ""),
                        client,
                        use_audio_rag=use_audio_rag,
                        use_text_rag=use_text_rag,
                        query_wav_path=latest_wav_path,
                        audio_dir=audio_dir,
                        text_path=text_path,
                    )
                    for h in hits:
                        if h.get("audio_path"):
                            similar_clips.append(h)
                    if similar_clips:
                        clip_msg = f"🎧 **步骤 3.5（相似真实音频）**：按听感匹配到 {len(similar_clips)} 首 GTZAN 录音，将在下方播放并结合音乐史科普"
                        st.write(clip_msg)
                        steps.append(clip_msg)
                else:
                    msg = f"🔌 **步骤 2（本地 MCP）**：调用 `daw-midi-generator-mcp` 的 `{call.name}({call.arguments})`"
                    st.write(msg)
                    steps.append(msg)
                    call_start = time.time()
                    result = mcp_client.call_tool(call.name, args)
                    found_mids = extract_midi_paths(result)
                    if not found_mids:
                        midi_dir = os.path.expanduser("~/Music/DAW/Claude_MIDI")
                        if os.path.isdir(midi_dir):
                            found_mids = [
                                os.path.join(midi_dir, fn)
                                for fn in sorted(os.listdir(midi_dir))
                                if fn.endswith(".mid")
                                and os.path.getmtime(os.path.join(midi_dir, fn)) >= call_start - 2
                            ]
                    for path in found_mids:
                        wav_path = path[:-4] + ".wav"
                        wav_bytes = None
                        try:
                            midi_to_wav(path, wav_path)
                            latest_wav_path = wav_path
                            with open(wav_path, "rb") as wf:
                                wav_bytes = wf.read()
                            wav_msg = f"🎹 **步骤 2.5（MIDI → WAV 渲染）**：已将 `{os.path.basename(path)}` 转换为网页可试听 `.wav` 音频"
                            st.write(wav_msg)
                            steps.append(wav_msg)
                        except Exception as wav_err:
                            st.warning(f"⚠️ MIDI 转试听 WAV 失败：{wav_err}")
                            wav_path = None
                        with open(path, "rb") as mf:
                            midi_files.append(
                                {
                                    "name": os.path.basename(path),
                                    "bytes": mf.read(),
                                    "path": path,
                                    "wav_bytes": wav_bytes,
                                }
                            )
                st.session_state.history.append(
                    {
                        "type": "function_call_output",
                        "call_id": call.call_id,
                        "output": result,
                    }
                )

        status.update(label="⚠️ 工具调用次数过多", state="error")
    return "（工具调用次数过多，请重试）", steps, midi_files, similar_clips


st.title(TITLE)
st.caption(
    "Prompt 共创与结构化档案 → 本地 MCP 生成 MIDI/WAV → 本地 RAG（音乐史 / GTZAN+CLAP 纯音频匹配）→ 试听并结合音乐史科普"
)

if "messages" not in st.session_state:
    st.session_state.messages, st.session_state.history = [], []
if "brief" not in st.session_state:
    st.session_state.brief = DEFAULT_BRIEF.copy()
if "midi_mcp" not in st.session_state:
    st.session_state.midi_mcp, st.session_state.midi_tools = None, []

with st.sidebar:
    api_key = st.text_input("API Key", type="password")
    "[获取 CloseAI API Key](https://referer.shadowai.xyz/r/1066098)"
    model = st.selectbox("模型", ["gpt-4o-mini", "gpt-5.4"])

    st.subheader("1. 本地 MIDI MCP 配置")
    mcp_cmd = st.text_input("启动命令", value=sys.executable)
    default_mcp_script = ""
    for candidate in (
        os.path.join(APP_DIR, "..", "daw-midi-generator-mcp.nosync", "midi_generator_server.py"),
        os.path.join(APP_DIR, "..", "daw-midi-generator-mcp", "midi_generator_server.py"),
    ):
        if os.path.exists(candidate):
            default_mcp_script = os.path.abspath(candidate)
            break
    mcp_script = st.text_input(
        "midi_generator_server.py 路径（支持填文件夹或 .py 文件）",
        value=default_mcp_script,
        placeholder="/path/to/daw-midi-generator-mcp/midi_generator_server.py",
    )
    if st.button("连接本地 MIDI MCP", use_container_width=True):
        if st.session_state.midi_mcp:
            st.session_state.midi_mcp.close()
        try:
            script_path = mcp_script.strip().strip("'\"")
            if os.path.isdir(script_path):
                script_path = os.path.join(script_path, "midi_generator_server.py")
            client_mcp = LocalMCPClient(mcp_cmd.strip(), [script_path])
            st.session_state.midi_mcp = client_mcp
            st.session_state.midi_tools = client_mcp.list_tools()
            st.success(
                f"连接成功！已加载 {len(st.session_state.midi_tools)} 个作曲工具"
            )
        except Exception as err:
            st.session_state.midi_mcp, st.session_state.midi_tools = None, []
            st.error(f"连接失败：{err}")

    st.subheader("2. 本地 RAG 音乐库配置（可多选联动）")
    use_audio_rag = st.checkbox("🎧 纯音频匹配 RAG（GTZAN + CLAP）", value=True)
    audio_dir = GTZAN_AUDIO_DIR
    if use_audio_rag:
        audio_dir = st.text_input(
            "本地音频数据集文件夹路径（放入 .wav 文件）",
            value=GTZAN_AUDIO_DIR,
        )
        has_audio_idx = os.path.exists(GTZAN_CLAP_INDEX_FILE)
        if has_audio_idx:
            size_mb = os.path.getsize(GTZAN_CLAP_INDEX_FILE) / (1024 * 1024)
            st.success(f"✅ 已检测到本地音频索引（{size_mb:.1f} MB），直接聊天即可使用")
        btn_audio = "🔄 强制重建 CLAP 音频索引（仅换音频时点）" if has_audio_idx else "🔨 扫描音频目录并构建 CLAP 本地索引"
        if st.button(btn_audio, use_container_width=True):
            try:
                with st.spinner("正在扫描本地 .wav 音频并用 CLAP 计算音频向量……"):
                    idx_data = load_or_build_gtzan_clap_index(
                        audio_dir=audio_dir, force_rebuild=True
                    )
                st.success(f"纯音频本地索引构建完成！共 {len(idx_data)} 首真实音乐")
            except Exception as err:
                st.error(f"构建失败：{err}")

    use_text_rag = st.checkbox("📚 本地音乐史文字 RAG（整书索引）", value=True)
    text_path = MUSIC_BOOK_FILE
    if use_text_rag:
        text_path = st.text_input(
            "本地图书/文档路径（支持 .txt / .md / .pdf 或文件夹）",
            value=MUSIC_BOOK_FILE,
        )
        has_text_idx = os.path.exists(LOCAL_INDEX_FILE)
        if has_text_idx:
            size_mb = os.path.getsize(LOCAL_INDEX_FILE) / (1024 * 1024)
            st.success(f"✅ 已检测到本地文本索引（{size_mb:.1f} MB），直接聊天即可使用")
        btn_text = "🔄 强制重建文本本地索引（仅换图书时点）" if has_text_idx else "🔨 切块并构建文本本地索引"
        if st.button(btn_text, use_container_width=True):
            if not api_key:
                st.info("请先在上方粘贴 API Key 再建文本向量索引。")
            else:
                try:
                    with st.spinner("正在读取本地图书并切块建索引……"):
                        idx_data = load_or_build_music_index(
                            OpenAI(api_key=api_key, base_url=BASE_URL),
                            text_data_path=text_path,
                            force_rebuild=True,
                        )
                    st.success(f"文本本地索引构建完成！共 {len(idx_data)} 个语义切块")
                except Exception as err:
                    st.error(f"构建失败：{err}")
    use_web = st.checkbox("🔍 开启联网搜索辅助溯源", value=False)

    st.subheader("3. 当前用户作曲需求档案")
    st.json(st.session_state.brief)
    if st.button("清空聊天与需求档案", use_container_width=True):
        st.session_state.messages, st.session_state.history = [], []
        st.session_state.brief = DEFAULT_BRIEF.copy()
        st.rerun()


def show(message, idx):
    with st.chat_message(message["role"]):
        if message.get("steps"):
            with st.expander(
                f"👀 AI 执行过程（共 {len(message['steps'])} 步）", expanded=False
            ):
                for s in message["steps"]:
                    st.markdown(s)
        for j, mf in enumerate(message.get("midi_files", [])):
            if mf.get("wav_bytes"):
                st.markdown(f"**🎹 你共创的音乐试听（`{mf['name']}`）：**")
                st.audio(mf["wav_bytes"], format="audio/wav")
            st.download_button(
                f"⬇️ 下载 MIDI：{mf['name']}",
                data=mf["bytes"],
                file_name=mf["name"],
                mime="audio/midi",
                key=f"mid_{idx}_{j}",
            )
            level = st.session_state.brief.get("theory_level")
            if level == "零基础":
                st.caption("💡 上方已自动渲染好试听音频，点 ▶ 即可收听；如需保存乐谱可点按钮下载 .mid。")
            elif level == "懂一点":
                st.caption("💡 可直接点 ▶ 试听，也可以下载 .mid 乐谱文件拖进库乐队（GarageBand）换乐器音色。")
            else:
                st.caption(f"📁 本地 MIDI：`{mf['path']}`（可拖入 DAW：GarageBand / Logic / Ableton 换音源精修）")
        if message.get("similar_clips"):
            st.markdown("#### 🎧 听感最相似的真实音乐片段（GTZAN + CLAP 纯音频匹配）")
            for k, clip in enumerate(message["similar_clips"][:2]):
                st.caption(
                    f"相似片段 {k + 1}：{clip['genre']} · `{clip['file']}`（{clip.get('match_type', 'Audio RAG')} · 相似度 {clip['score']}）"
                )
                if clip.get("audio_path") and os.path.exists(clip["audio_path"]):
                    st.audio(clip["audio_path"])
        st.write(message["content"])


for i, m in enumerate(st.session_state.messages):
    show(m, i)

if prompt := st.chat_input("输入一段意境或画面，例如：江南梅雨，独坐古镇听雨"):
    if not api_key:
        st.info("请先在左边栏粘贴 API Key。")
        st.stop()
    if not st.session_state.midi_mcp:
        st.info(
            "请先在左边栏填入 midi_generator_server.py 路径并点击“连接本地 MIDI MCP”。"
        )
        st.stop()

    user_msg = {"role": "user", "content": prompt}
    st.session_state.messages.append(user_msg)
    history_len = len(st.session_state.history)
    st.session_state.history.append(user_msg.copy())
    show(user_msg, len(st.session_state.messages) - 1)

    client = OpenAI(api_key=api_key, base_url=BASE_URL)
    try:
        with st.chat_message("assistant"):
            answer, steps, midi_files, similar_clips = run_agent_live(
                client,
                model,
                st.session_state.midi_mcp,
                st.session_state.midi_tools,
                use_audio_rag,
                use_text_rag,
                audio_dir,
                text_path,
                use_web,
            )
    except Exception as err:
        del st.session_state.history[history_len:]
        answer, steps, midi_files, similar_clips = f"出错了：{err}", [], [], []

    st.session_state.messages.append(
        {
            "role": "assistant",
            "content": answer,
            "steps": steps,
            "midi_files": midi_files,
            "similar_clips": similar_clips,
        }
    )
    st.rerun()

