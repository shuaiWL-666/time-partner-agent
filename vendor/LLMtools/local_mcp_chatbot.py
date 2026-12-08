"""
会调用本地 MCP 服务器的 chatbot（以 music-mcp-server 为例）

和 tool_chatbot.py 里的远端 MCP（DeepWiki）不同，本地 MCP 服务器运行在你自己的电脑上，
可以访问你本地的文件夹（例如本地音乐收藏目录），不需要把文件上传到云端。

使用同一个环境（不需要额外安装 mcp 包，直接用 Python 标准库通过 stdio 与本地 MCP 通信）：
    pip install -r requirements.txt
    streamlit run local_mcp_chatbot.py

以 https://github.com/gorums/music-mcp-server 为例的准备步骤：
    1. 下载或克隆仓库：git clone https://github.com/gorums/music-mcp-server.git
    2. 安装它的依赖：cd music-mcp-server && pip install -r requirements.txt
    3. 回到本目录运行：streamlit run local_mcp_chatbot.py
    4. 在左边栏填入：
       - API Key（CloseAI）
       - 启动命令：python3（Windows 通常是 python）
       - 服务器脚本路径：/你的路径/music-mcp-server/main.py
       - 音乐文件夹路径（MUSIC_ROOT_PATH）：仓库自带的 test_music_collection 或你自己的音乐目录
    5. 点“连接本地 MCP”，看到工具列表后即可开始提问！
"""

import json
import os
import subprocess
import sys

import streamlit as st
from openai import OpenAI


# =====================================================================
# 第 1 部分：可以改的地方
# =====================================================================

TITLE = "🎵 会调用本地 MCP 的助手"
SYSTEM_PROMPT = "你是一个音乐资料库助手。需要查询本地音乐文件夹时，请调用已连接的 MCP 工具，并用简洁的中文回答。"
BASE_URL = "https://api.openai-proxy.org/v1"


# =====================================================================
# 第 2 部分：极简本地 MCP 客户端（标准库实现，stdio + JSON-RPC 2.0）
#
# 本地 MCP 的工作原理：
#   1. 我们的程序在后台启动本地 MCP 服务器进程（例如 python main.py）
#   2. 通过标准输入/输出（stdio）发 JSON-RPC 请求：
#      - initialize：握手
#      - tools/list：向服务器要一份“工具说明书列表”
#      - tools/call：让服务器真正执行某个工具并返回结果
# =====================================================================

class LocalMCPClient:
    def __init__(self, command, args, env_overrides=None):
        env = os.environ.copy()
        if env_overrides:
            env.update({k: v for k, v in env_overrides.items() if v})
        self.process = subprocess.Popen(
            [command, *args],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            bufsize=1,
            env=env,
        )
        self._id = 0
        self._initialize()

    def _next_id(self):
        self._id += 1
        return self._id

    def _send(self, payload):
        self.process.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
        self.process.stdin.flush()

    def _read_response(self, expected_id):
        while True:
            line = self.process.stdout.readline()
            if not line:
                err = self.process.stderr.read() if self.process.stderr else ""
                raise RuntimeError(f"本地 MCP 服务器已退出。错误信息：{err.strip() or '无输出'}")
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                # 忽略服务器偶尔打印到 stdout 的非 JSON 日志
                continue
            if msg.get("id") == expected_id:
                if "error" in msg:
                    raise RuntimeError(f"MCP 错误：{msg['error']}")
                return msg.get("result", {})

    def _request(self, method, params=None):
        req_id = self._next_id()
        self._send({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}})
        return self._read_response(req_id)

    def _initialize(self):
        self._request(
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "llmtools-local-mcp-chatbot", "version": "1.0.0"},
            },
        )
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def list_tools(self):
        result = self._request("tools/list")
        return result.get("tools", [])

    def call_tool(self, name, arguments):
        result = self._request("tools/call", {"name": name, "arguments": arguments})
        content_blocks = result.get("content", [])
        texts = [b.get("text", json.dumps(b, ensure_ascii=False)) for b in content_blocks]
        return "\n".join(texts) if texts else json.dumps(result, ensure_ascii=False)

    def close(self):
        if self.process and self.process.poll() is None:
            self.process.terminate()


def mcp_tools_to_openai_tools(mcp_tools):
    """把 MCP 服务器返回的工具说明书，转成 OpenAI Responses API 需要的 function 格式。"""
    openai_tools = []
    for tool in mcp_tools:
        schema = tool.get("inputSchema") or {"type": "object", "properties": {}}
        openai_tools.append(
            {
                "type": "function",
                "name": tool["name"],
                "description": tool.get("description") or f"本地 MCP 工具：{tool['name']}",
                "parameters": schema,
            }
        )
    return openai_tools


# =====================================================================
# 第 3 部分：agent loop（AI 决定调哪个本地 MCP 工具，我们的程序代为执行）
# =====================================================================

def run_agent(client, model, mcp_client, openai_tools):
    steps = []
    for _ in range(10):
        response = client.responses.create(
            model=model,
            instructions=SYSTEM_PROMPT,
            input=st.session_state.history,
            tools=openai_tools,
        )
        st.session_state.history += response.output

        calls = [item for item in response.output if item.type == "function_call"]
        if not calls:
            return response.output_text, steps

        for call in calls:
            args = json.loads(call.arguments or "{}")
            try:
                result = mcp_client.call_tool(call.name, args)
            except Exception as err:
                result = f"调用本地 MCP 工具失败：{err}"
            preview = result if len(result) <= 220 else result[:220] + "……"
            steps.append(f"🔌 调用本地 MCP 工具 `{call.name}({call.arguments})` → {preview}")
            st.session_state.history.append(
                {"type": "function_call_output", "call_id": call.call_id, "output": str(result)}
            )
    return "（连续调用工具次数过多，先停下来）", steps


# =====================================================================
# 第 4 部分：网页界面
# =====================================================================

st.title(TITLE)
st.caption("示例服务器：https://github.com/gorums/music-mcp-server（也可替换成任意本地 stdio MCP 服务器）")

if "messages" not in st.session_state:
    st.session_state.messages = []
    st.session_state.history = []
if "mcp_client" not in st.session_state:
    st.session_state.mcp_client = None
    st.session_state.mcp_tools = []

with st.sidebar:
    api_key = st.text_input("API Key", type="password")
    "[获取 CloseAI API Key](https://referer.shadowai.xyz/r/1066098)"
    model = st.selectbox("模型", ["gpt-4o-mini", "gpt-5.4"])

    st.subheader("本地 MCP 服务器配置")
    mcp_command = st.text_input("启动命令", value=sys.executable)
    mcp_script = st.text_input(
        "MCP 服务器脚本路径（如 main.py）",
        placeholder="/path/to/music-mcp-server/main.py",
    )
    music_root = st.text_input(
        "MUSIC_ROOT_PATH（本地音乐目录）",
        placeholder="/path/to/music-mcp-server/test_music_collection",
    )

    col1, col2 = st.columns(2)
    with col1:
        if st.button("连接本地 MCP", use_container_width=True):
            if not mcp_script.strip():
                st.warning("请先填写 MCP 服务器脚本路径。")
            else:
                if st.session_state.mcp_client:
                    st.session_state.mcp_client.close()
                try:
                    env_map = {"MUSIC_ROOT_PATH": music_root.strip()} if music_root.strip() else {}
                    mcp_client = LocalMCPClient(mcp_command.strip(), [mcp_script.strip()], env_map)
                    tools = mcp_client.list_tools()
                    st.session_state.mcp_client = mcp_client
                    st.session_state.mcp_tools = tools
                    st.success(f"连接成功，发现 {len(tools)} 个本地工具")
                except Exception as err:
                    st.session_state.mcp_client = None
                    st.session_state.mcp_tools = []
                    st.error(f"连接失败：{err}")
    with col2:
        if st.button("断开连接", use_container_width=True):
            if st.session_state.mcp_client:
                st.session_state.mcp_client.close()
            st.session_state.mcp_client = None
            st.session_state.mcp_tools = []
            st.info("已断开本地 MCP。")

    if st.session_state.mcp_tools:
        st.subheader(f"已加载工具（{len(st.session_state.mcp_tools)} 个）")
        for tool in st.session_state.mcp_tools:
            st.write(f"🔌 `{tool['name']}`：{tool.get('description', '')[:60]}")

    if st.button("清空聊天"):
        st.session_state.messages = []
        st.session_state.history = []
        st.rerun()


def show(message):
    with st.chat_message(message["role"]):
        for step in message.get("steps", []):
            st.caption(step)
        st.write(message["content"])


for message in st.session_state.messages:
    show(message)

if prompt := st.chat_input("试试：帮我扫描音乐文件夹 / 列出有哪些乐队 / 分析我的音乐收藏"):
    if not api_key:
        st.info("请先在左边栏粘贴 API Key。")
        st.stop()
    if not st.session_state.mcp_client:
        st.info("请先在左边栏点击“连接本地 MCP”。")
        st.stop()

    user_message = {"role": "user", "content": prompt}
    st.session_state.messages.append(user_message)
    history_length = len(st.session_state.history)
    st.session_state.history.append(user_message.copy())
    show(user_message)

    client = OpenAI(api_key=api_key, base_url=BASE_URL)
    openai_tools = mcp_tools_to_openai_tools(st.session_state.mcp_tools)
    with st.spinner("思考并调用本地 MCP 工具中……"):
        try:
            answer, steps = run_agent(client, model, st.session_state.mcp_client, openai_tools)
        except Exception as error:
            del st.session_state.history[history_length:]
            answer = f"出错了：{error}"
            steps = []

    st.session_state.messages.append({"role": "assistant", "content": answer, "steps": steps})
    st.rerun()

