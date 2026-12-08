from __future__ import annotations

import html
import json
import uuid
from datetime import datetime
from pathlib import Path

import streamlit as st

import storage
from usage import MODELS, PRICE_DATE, PRICE_URL, money, summarize
from core import (AppError, DEFAULT_MODEL, FIELD_LABELS, GPTClient, ModelConfig,
                  SAMPLE_PROFILE, STAGES, answer_question, builtins, corpus_id,
                  generate_plan, load_upload, public_error, retrieve,
                  understand_input, update_profile)


st.set_page_config(page_title="Chatbox · 我的智能体", page_icon="💬", layout="wide")
st.markdown("""<style>
  .block-container {max-width:1100px; padding-top:4.5rem; padding-bottom:3rem;}
  h1 {font-size:2rem!important; letter-spacing:-.035em; font-weight:650!important;}
  h2,h3 {letter-spacing:-.02em;}
  [data-testid='stSidebar'] {border-right:1px solid #e7e8ef;}
  [data-testid='stChatMessage'] {padding:1.1rem 1.2rem; border-radius:14px; margin-bottom:.6rem;}
  .eyebrow {font-size:12px; color:#697082; letter-spacing:.14em; margin-bottom:10px;}
  .intro {font-size:17px; color:#62697b; line-height:1.8; margin-bottom:1.6rem;}
  .steps {display:flex; flex-wrap:wrap; gap:8px; margin:16px 0 22px;}
  .step {font-size:14px; padding:7px 13px; border:1px solid #e4e6ed; border-radius:7px; color:#646b7c;}
  .step.active {background:#eeedff; border-color:#d7d3ff; color:#4338ca;}
  .welcome {padding:34px 0 18px;}
  .welcome p {max-width:600px; color:#62697b; font-size:17px; line-height:1.9;}
  a {text-decoration:none;}
  @media(max-width:640px){.block-container{padding-top:4.5rem;} h1{font-size:1.7rem!important;}.welcome{padding:10px 0;}}
</style>""", unsafe_allow_html=True)


if "nav" not in st.session_state:
    st.session_state.nav = st.session_state.get('_workspace', '自由聊天')
if st.query_params.get("page") == "time" and not st.session_state.get("time_link_opened"):
    st.session_state.nav = "时间管理"
    st.session_state.time_link_opened = True
if st.query_params.get("page") == "music" and not st.session_state.get("music_link_opened"):
    st.session_state.nav = "音乐共创"
    st.session_state.music_link_opened = True
if st.query_params.get("page") == "ocr" and not st.session_state.get("ocr_link_opened"):
    st.session_state.nav = "文档识别"
    st.session_state.ocr_link_opened = True
if "runtime" not in st.session_state:
    st.session_state.runtime = "连接 GPT"
if "chat" not in st.session_state:
    st.session_state.chat = storage.new_chat("自由聊天")
if "kb_include" not in st.session_state:
    st.session_state.kb_include = True
if "kb_retrieval" not in st.session_state:
    st.session_state.kb_retrieval = "本地文本检索"


def keep_library_settings():
    if "use_builtin" in st.session_state:
        st.session_state.kb_include = st.session_state.use_builtin
    if "retrieval_style" in st.session_state:
        st.session_state.kb_retrieval = st.session_state.retrieval_style


def open_ocr():
    st.session_state.nav = "文档识别"


def keep_workspace():
    st.session_state._workspace = st.session_state.nav


def restore_chat():
    chat = storage.get_chat(st.session_state.archive)
    if chat:
        st.session_state.chat = chat
        st.session_state.nav = chat["mode"]
        st.session_state.runtime = "离线流程演示" if chat["demo"] else "连接 GPT"
        st.session_state.pop("failure", None)


def save():
    storage.save_chat(st.session_state.chat)


run_usage = []


def show_turn_usage(events):
    total = summarize(events)
    known = f"输入 {total['input_tokens']:,} · 输出 {total['output_tokens']:,} token"
    if total["unknown_usage"]:
        known += f" · {total['unknown_usage']} 次用量未返回"
    cost = money(total["estimated_usd"]) if not total["unknown_costs"] else f"已知部分 {money(total['estimated_usd'])}，另有 {total['unknown_costs']} 次费用待核对"
    st.caption(f"本次 {total['calls']} 次 API 调用 · {known} · 估算 {cost}")
    with st.expander("查看本次用量明细"):
        for e in events:
            st.write(f"{e['purpose']} · {e['model']} · {e['service']}")
            st.caption(f"输入 {e['input_tokens']} / 输出 {e['output_tokens']} · 缓存读取 {e['cached_tokens']} / 写入 {e['cache_write_tokens']} · 推理 {e['reasoning_tokens']} token · {money(e['estimated_usd'])} · {e['elapsed_seconds']} 秒")
        st.caption("输入包含系统提示、历史对话与检索资料；推理 token 已包含在输出中。费用为估算，以服务商账单为准。")


def render_usage_sidebar():
    events = storage.list_usage()
    today = datetime.now().astimezone().date().isoformat()
    total = summarize([e for e in events if e["created"].startswith(today)])
    with usage_sidebar.container():
        st.markdown("**今日用量 · 仅此应用**")
        st.caption(f"{total['calls']} 次调用 · 已知 {total['input_tokens'] + total['output_tokens']:,} token")
        st.write(f"已知费用估算 {money(total['estimated_usd'])}")
        if total["unknown_costs"]:
            st.caption(f"另有 {total['unknown_costs']} 次费用待核对；未返回用量不代表免费。")
        if events:
            last = events[0]
            st.caption(f"最近：{last['purpose']} · {last['model']} · {money(last['estimated_usd'])}")
        st.link_button("账户账单 / 剩余额度", "https://platform.openai.com/settings/organization/billing/overview", use_container_width=True)


def make_client(purpose="聊天 / Agent"):
    action_id = uuid.uuid4().hex
    chat_id = st.session_state.chat["id"]
    def record(event):
        event.update(purpose=purpose, action_id=action_id, chat_id=chat_id)
        # Persist before validating output so incomplete replies still count.
        storage.save_usage(event)
        run_usage.append(event)
        if "usage_sidebar" in globals():
            render_usage_sidebar()
    return GPTClient(config, on_usage=record)


def add_turn(question, answer, sources=None):
    chat = st.session_state.chat
    if chat["title"] == "新对话":
        chat["title"] = question[:24]
    chat["messages"].extend([{"role": "user", "content": question}, {"role": "assistant", "content": answer, "sources": sources or [], "usage": list(run_usage)}])
    save()


# Daily interaction is a single chat. Existing controls are mounted only in management.
if st.session_state.nav == "时间管理" and st.session_state.get("ta_surface", "chat") != "admin":
    # Retain the route while its sidebar widget is deliberately unmounted.
    st.session_state.nav = "时间管理"
    st.session_state._workspace = "时间管理"
    from time_chat_page import render as render_time_chat
    from model_settings import current_config
    render_time_chat(current_config())
    st.stop()



with st.sidebar:
    st.markdown("## Chatbox")
    st.caption("课堂搭建实验")
    with st.expander("切换工作区", expanded=st.session_state.nav != "时间管理"):
        workspaces = ["自由聊天", "示例 Agent", "时间管理", "音乐共创", "文档识别", "资料库", "用量与费用"]
        st.radio("工作区", workspaces, index=workspaces.index(st.session_state.nav), key="nav", on_change=keep_workspace, label_visibility="collapsed")
        keep_workspace()
        if st.button("新建对话", use_container_width=True):
            mode = st.session_state.nav if st.session_state.nav in {"自由聊天", "示例 Agent", "音乐共创"} else "自由聊天"
            st.session_state.chat = storage.new_chat(mode, st.session_state.runtime == "离线流程演示")
            st.session_state.pop("failure", None)
            st.rerun()
    st.divider()
    with st.expander("统一模型设置", expanded=False):
        from model_settings import render_fields
        config = render_fields()
        model = config.model
        if st.button("检查密钥与模型（不生成回答）", use_container_width=True):
            try:
                with st.spinner("验证密钥并读取模型列表……"):
                    access = make_client("密钥诊断").check_access()
                if access["selected_model_listed"]:
                    st.success("密钥验证通过，当前模型在可见列表中。可继续测试生成；此检查未消耗生成 token，也不代表账户一定有余额。")
                else:
                    st.warning("密钥验证通过，但当前模型未出现在列表中。请换一个可用模型再测试生成。")
                    st.write([m for m in access["models"] if m.startswith(("gpt-", "o3", "o4"))])
            except Exception as error:
                st.error(public_error(error))
                st.caption("这个按钮只读取模型列表。受限 Key 也可能没有列表读取权限；此时请检查 Key 的权限设置。")
        if st.button("测试连接", use_container_width=True):
            try:
                with st.spinner("等待模型回应……"):
                    reply = make_client("测试连接").complete([{"role": "user", "content": "仅回复：连接成功"}], "执行简短连接测试。")
                st.success(f"{model} 已返回：{reply[:80]}")
                show_turn_usage(run_usage)
            except Exception as error:
                st.error(public_error(error))
        st.caption("发送消息和测试连接会调用所选 API。密钥不会保存到聊天记录或文件。")
        st.caption("粘贴完整 Key 后按回车，自动保存到 Mac 钥匙串；刷新或服务重启后自动读取。")
        st.link_button("获取 OpenAI API Key", "https://platform.openai.com/api-keys", use_container_width=True)
        st.caption("Pro / Business 可在 ChatGPT 账单中查看是否有 API 额度福利。额度与 API Key 需要分别开通。")
        st.divider()
        from hf_ocr import model_status
        st.selectbox("文档识别模型", ["GLM-OCR · Hugging Face / 本机"], key="ocr_model")
        st.caption("原始模型已下载 · Transformers 运行" if model_status()["ready"] else "Hugging Face 模型文件尚未准备完整")
        st.button("打开 GLM-OCR 实验", on_click=open_ocr, use_container_width=True)
    with st.expander("课堂演示与聊天历史", expanded=st.session_state.nav != "时间管理"):
        st.radio("运行方式", ["连接 GPT", "离线流程演示"], key="runtime")
        st.caption("课堂演示模式不调用模型；时间伙伴始终使用统一模型设置。")
        archives = storage.list_chats()
        lookup = {row[0]: f"{row[1]} · {row[2]}" for row in archives}
        st.selectbox("最近对话", [""] + list(lookup), format_func=lambda value: lookup.get(value, "选择历史对话"), key="archive", on_change=restore_chat)
    with st.expander("调用用量", expanded=st.session_state.nav != "时间管理"):
        usage_sidebar = st.empty()
    st.caption("聊天与上传资料保存在这台 Mac。")



nav = st.session_state.nav
demo = st.session_state.runtime == "离线流程演示"
if nav in {"自由聊天", "示例 Agent", "音乐共创"} and (st.session_state.chat["mode"] != nav or st.session_state.chat["demo"] != demo):
    st.session_state.chat = storage.new_chat(nav, demo)
    st.session_state.pop("failure", None)
chat = st.session_state.chat
render_usage_sidebar()

if nav == "时间管理":
    from time_page import render
    render(chat, make_client, render_usage_sidebar)
    st.stop()

if nav == "文档识别":
    from ocr_page import render
    render(chat, render_usage_sidebar)
    st.stop()

if nav == "音乐共创":
    from music_page import render
    render(chat, demo, make_client, show_turn_usage, run_usage)
    st.stop()


if nav == "用量与费用":
    st.title("用量与费用")
    st.caption("记录此应用的 API 调用和本机模型运行；不包含 ChatGPT、其他应用或记录功能上线前的用量。")
    scope = st.radio("查看范围", ["今天", "当前对话", "全部记录"], horizontal=True)
    events = storage.list_usage(chat["id"] if scope == "当前对话" else None)
    if scope == "今天":
        today = datetime.now().astimezone().date().isoformat()
        events = [e for e in events if e["created"].startswith(today)]
    total = summarize(events)
    a, b, c = st.columns(3)
    a.metric("模型调用", total["calls"])
    b.metric("已知 token", f"{total['input_tokens'] + total['output_tokens']:,}")
    c.metric("已知费用估算（USD）", f"{total['estimated_usd']:.6f}")
    if total["unknown_costs"]:
        st.warning(f"有 {total['unknown_costs']} 次费用待核对，其中 {total['unknown_usage']} 次未返回完整用量。上方合计不包括未知费用，失败或超时也可能已消耗额度。")
    st.info("账户真实剩余额度请查看官方账单。本页是调用记录和费用估算，不会用本机统计推算账户余额。")
    left, right = st.columns(2)
    left.link_button("查看 OpenAI 实际用量", "https://platform.openai.com/usage", use_container_width=True)
    right.link_button("查看账单与剩余额度", "https://platform.openai.com/settings/organization/billing/overview", use_container_width=True)
    if events:
        rows = [{"时间": e["created"], "用途": e["purpose"], "模型": e["model"], "服务": e["service"], "状态": e["status"],
                 "输入 token": e["input_tokens"], "输出 token": e["output_tokens"], "缓存读取": e["cached_tokens"],
                 "缓存写入": e["cache_write_tokens"], "推理 token（包含在输出内）": e["reasoning_tokens"],
                 "费用估算 USD": e["estimated_usd"], "说明": e["cost_note"]} for e in events]
        st.dataframe(rows, hide_index=True, use_container_width=True, column_config={"费用估算 USD": st.column_config.NumberColumn(format="$%.6f")})
        st.download_button("导出用量记录", json.dumps(events, ensure_ascii=False, indent=2), "chatbox-usage.json", "application/json")
    else:
        st.write("还没有 API 调用记录。离线演示和本地文本检索不消耗模型额度。")
    with st.expander("价格与统计口径"):
        st.write("GLM-OCR 从 Hugging Face 下载后在本机运行，API 费用为 0（不含电费）。其 token 来自本地处理器和实际生成序列；与远端 API 用量分别列出，不代表账户余额。")
        st.write("token 来自服务返回的 usage，不按字数猜测。一次提问可能触发向量检索、需求提取、生成回答等多次请求，每次独立记录。")
        st.write("价格估算区分普通输入、缓存读取、缓存写入与输出；推理 token 已包含在输出中。超过 272K 输入的适用模型按长上下文档计价。官方请求使用 Standard 档位，未知模型、兼容服务或不完整用量显示待核对。")
        st.markdown(f"[官方价格表]({PRICE_URL}) · 核查日期 {PRICE_DATE}。未扣除优惠额度、税费或特殊合约折扣；实际结算以服务商账单为准。")
        st.write("记录保存在本机，刷新或重启后仍保留，不保存 API Key 或请求正文。")
    st.stop()


def get_corpus():
    return (builtins() if st.session_state.kb_include else []) + storage.documents()


def active_index(chunks):
    if st.session_state.kb_retrieval != "语义向量检索":
        return None
    index = st.session_state.get("semantic")
    if not index or index["corpus"] != corpus_id(chunks) or index["endpoint"] != config.base_url:
        raise AppError("请到资料库建立或重建语义索引，或切回本地文本检索。")
    return index


if nav == "资料库":
    st.markdown('<div class="eyebrow">KNOWLEDGE</div>', unsafe_allow_html=True)
    st.title("给智能体一些依据")
    st.markdown('<div class="intro">放入你希望它参考的资料。回答时，可以展开查看检索到的原文。</div>', unsafe_allow_html=True)
    st.checkbox("使用内置的智能体搭建资料", value=st.session_state.kb_include, key="use_builtin", on_change=keep_library_settings)
    st.caption("8 份中文核查摘要，附官方文档或课程源码链接。它们用于演示搭建流程。")
    st.button("图片 / 扫描 PDF：先用 GLM-OCR 识别", on_click=open_ocr)
    uploaded = st.file_uploader("添加自己的资料", type=["pdf", "txt", "md"], accept_multiple_files=True)
    if st.button("加入资料库", disabled=not uploaded, type="primary"):
        try:
            chunks = []
            for file in uploaded:
                chunks.extend(load_upload(file.name, file.getvalue()))
            if len(storage.documents()) + len(chunks) > 2500:
                raise AppError("当前原型最多保存 2500 个自建资料片段，请缩小资料范围。")
            storage.add_documents(chunks)
            st.success(f"已加入 {len(uploaded)} 份资料，共 {len(chunks)} 个片段。相同内容会去重。")
        except Exception as error:
            st.error(public_error(error))
    corpus = get_corpus()
    st.caption(f"当前可检索 {len(corpus)} 个片段。上传仅存本机；生成回答会把检索片段发给所选模型服务。")
    with st.expander("检索设置"):
        st.radio("检索方式", ["本地文本检索", "语义向量检索"], index=0 if st.session_state.kb_retrieval == "本地文本检索" else 1, key="retrieval_style", on_change=keep_library_settings)
        st.caption("本地文本检索不调用 API；语义检索需要 embedding 服务，会发送待索引文本及检索问题。")
        embedding_model = st.text_input("Embedding 模型", value="text-embedding-3-small")
        if st.button("建立语义索引", disabled=not corpus):
            try:
                with st.spinner("生成资料向量……"):
                    vectors = make_client("资料向量建库").embeddings([c["text"] for c in corpus], embedding_model)
                    st.session_state.semantic = {"corpus": corpus_id(corpus), "vectors": vectors, "model": embedding_model, "endpoint": config.base_url}
                st.success("语义索引已就绪。它保留在当前浏览器会话中。")
            except Exception as error:
                st.error(public_error(error))
    with st.form("try_retrieval"):
        query = st.text_input("试着查一条资料", placeholder="例如：RAG 和状态机怎样一起用？")
        search = st.form_submit_button("检索资料")
    if search and query:
        try:
            index = active_index(corpus)
            results = retrieve(query, corpus, semantic=index, client=make_client("资料检索测试") if index else None)
            if not results:
                st.info("未找到匹配片段。请换一个具体问题。")
            for hit in results:
                with st.container(border=True):
                    st.markdown(f"**{hit['source']} · {hit['location']}**")
                    st.write(hit["text"])
                    if hit["url"]:
                        st.link_button("查看来源", hit["url"])
        except Exception as error:
            st.error(public_error(error))
    else:
        for document in corpus[:8]:
            with st.expander(document["source"]):
                st.write(document["text"])
                if document["url"]:
                    st.link_button("查看来源", document["url"])
    if run_usage:
        show_turn_usage(run_usage)
    st.stop()


head, export = st.columns([4, 1])
with head:
    st.markdown('<div class="eyebrow">CHATBOX / YOUR AGENT WORKSPACE</div>', unsafe_allow_html=True)
    st.title("自由聊天" if nav == "自由聊天" else "课堂示例 · 搭建顾问")
with export:
    st.download_button("导出对话", json.dumps(chat, ensure_ascii=False, indent=2), file_name="chatbox-conversation.json", mime="application/json", disabled=not chat["messages"], use_container_width=True)
if demo:
    st.warning("离线流程演示：检索在本机实际运行，回答使用固定模板，不代表 GPT 的回答效果。")
elif not config.key:
    st.info(f"模型已设为 {model}。请在左侧模型设置中填写 API Key；也可以先切换到离线流程演示。")
else:
    from model_settings import provider_label
    st.caption(f"{model} · {provider_label(config)} · 等待你发起请求")

if nav == "自由聊天":
    use_rag = st.toggle("回答时参考资料库", value=False)
    if not chat["messages"]:
        st.markdown('<div class="welcome"><h2>从一个想法开始。</h2><p>向 GPT 提问、整理思路，或打开资料库，让回答有据可查。想体验按步骤工作的智能体？切到左侧「示例 Agent」。</p></div>', unsafe_allow_html=True)
else:
    state = chat["state"]
    st.markdown('<div class="intro">用一组示例需求，观察 Agent 如何收集信息、查资料并给出回答。这是课堂小实验，需求可以随意替换。</div>', unsafe_allow_html=True)
    st.markdown('<div class="steps">' + ''.join(f'<span class="step {"active" if state["stage"] == k else ""}">{html.escape(v)}</span>' for k, v in STAGES.items()) + '</div>', unsafe_allow_html=True)
    if not chat["messages"] and not any(state["profile"].values()):
        st.write("先说说：给谁用，希望它帮忙做什么，以及有哪些可参考的资料。没有资料也可以明确写“暂时没有”。")
        if st.button("载入一组示例需求"):
            chat["state"] = update_profile(state, SAMPLE_PROFILE)
            chat["title"] = "课程资料助手 · 示例需求"
            add_turn("载入课程资料助手的示例需求", "示例需求已填入下方。你可以修改，或确认后查看检索和回答。")
            st.rerun()


for message in chat["messages"]:
    with st.chat_message(message["role"]):
        st.markdown(message["content"])
        if message.get("usage"):
            show_turn_usage(message["usage"])
        if message.get("sources"):
            with st.expander(f"参考资料 · {len(message['sources'])} 个检索片段"):
                for hit in message["sources"]:
                    st.markdown(f"**[{hit['citation']}] {hit['source']} · {hit['location']}**")
                    st.write(hit["text"])
                    if hit.get("url"):
                        st.markdown(f"[打开来源]({hit['url']})")


if nav == "示例 Agent":
    state = chat["state"]
    with st.expander("查看 / 修改需求", expanded=state["stage"] != "done"):
        with st.form(f"profile_{chat['id']}"):
            edits = {field: st.text_input(label, value=state["profile"][field], max_chars=500) for field, label in FIELD_LABELS.items()}
            if st.form_submit_button("保存需求"):
                try:
                    chat["state"] = update_profile(state, edits)
                    save()
                    st.rerun()
                except AppError as error:
                    st.error(str(error))
    if state["stage"] == "review":
        st.caption("确认这三项需求后，Agent 才会检索资料并生成方案。")
        if st.button("确认需求并生成方案", type="primary"):
            try:
                with st.status("检索资料并整理方案……", expanded=True) as status:
                    st.write("已确认需求，正在读取资料库。")
                    corpus = get_corpus()
                    index = None if demo else active_index(corpus)
                    next_state, answer, hits = generate_plan(state, corpus, client=None if demo else make_client("Agent 生成方案"), demo=demo, semantic=index)
                    status.update(label=f"已检索 {len(hits)} 个片段，结果已生成", state="complete", expanded=False)
                chat["state"] = next_state
                add_turn("确认以上需求，请生成搭建方案。", answer, hits)
                st.rerun()
            except Exception as error:
                st.error(public_error(error))
    with st.expander("本次运行记录"):
        st.caption("这里显示程序实际发生的步骤，不展示模型内部思考。")
        if state["events"]:
            for event in state["events"]:
                st.write(event)
        else:
            st.write("等待输入需求。")


failure = st.session_state.get("failure")
if failure and failure["chat_id"] == chat["id"]:
    st.error(failure["error"])
    st.caption("未发送成功的内容：" + failure["text"])
    if failure.get("usage"):
        show_turn_usage(failure["usage"])
    if st.button("重试这条消息"):
        st.session_state.pending = failure["text"]

disabled = demo and nav == "自由聊天"
if disabled:
    st.info("自由聊天需要真实模型连接。离线体验请打开「示例 Agent」，载入示例需求。")
prompt = st.chat_input("说说你的想法……" if nav == "自由聊天" else "告诉我你的需求，或继续追问……", disabled=disabled)
prompt = prompt or st.session_state.pop("pending", None)
if prompt:
    try:
        with st.spinner("正在处理……"):
            if nav == "自由聊天":
                client = make_client("资料问答" if use_rag else "自由聊天")
                if use_rag:
                    corpus = get_corpus()
                    answer, hits = answer_question(prompt, chat["messages"], corpus, client, semantic=active_index(corpus))
                else:
                    messages = [{"role": m["role"], "content": m["content"]} for m in chat["messages"][-30:]]
                    answer = client.complete(messages + [{"role": "user", "content": prompt}], "你是用户自己的中文助手。清晰、自然地回答。你当前没有联网搜索、文件操作或设备控制工具，不要声称执行了这些操作。")
                    hits = []
            elif demo:
                if chat["state"]["stage"] != "done":
                    raise AppError("离线演示不做自然语言理解。请载入示例需求，或在需求表中填写。")
                hits = retrieve(prompt, get_corpus())
                answer = "**离线检索结果 · 未调用 GPT。**\n\n" + ("\n\n".join(f"[{h['citation']}] {h['text']}" for h in hits) if hits else "没有找到匹配片段。")
            elif chat["state"]["stage"] != "done":
                next_state, answer = understand_input(chat["state"], prompt, make_client("Agent 整理需求"))
                chat["state"] = next_state
                hits = []
            else:
                corpus = get_corpus()
                answer, hits = answer_question(prompt, chat["messages"], corpus, make_client("Agent 资料追问"), profile=chat["state"]["profile"], semantic=active_index(corpus))
        add_turn(prompt, answer, hits)
        st.session_state.pop("failure", None)
        st.rerun()
    except Exception as error:
        st.session_state.failure = {"chat_id": chat["id"], "text": prompt, "error": public_error(error), "usage": list(run_usage)}
        st.rerun()
