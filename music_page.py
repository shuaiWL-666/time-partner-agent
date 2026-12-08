"""现有 Chatbox 内的音乐课堂实验页面。"""
import json
import streamlit as st

import storage
from core import AppError, corpus_id, load_upload, public_error
from music_core import (FIELDS, LEVELS, SCALES, SAMPLE, SOURCE, MCP_SOURCE, artifact_file, compose,
                        discuss, explain, missing, music_sources, new_music_state, update_music)


def render(chat, demo, make_client, show_usage, run_usage):
    if "brief" not in chat["state"]:
        chat["state"] = new_music_state()
    state = chat["state"]
    st.markdown('<div class="eyebrow">MUSIC COMPOSER / 课堂示例</div>', unsafe_allow_html=True)
    st.title("意境作曲与音乐溯源")
    st.write("把一段画面聊成创作草案，确认后生成音乐小样，直接试听、下载，再继续修改。")
    st.caption("来自课件 music_composer_agent.py；已接入同一套模型设置和用量记录。")
    if demo:
        st.info("本地工具演示：无需 API Key，实际生成 MIDI 和 WAV；参数由你填写，说明使用固定文字，未调用 GPT。")
    else:
        st.caption("可以和 GPT 聊意境，也可以直接填写草案。生成 MIDI / WAV 在本机完成；共创和解读会调用所选模型。")
    st.markdown("**" + {"collect": "① 聊想法 / 填写草案", "review": "② 草案待确认", "done": "③ 小样已生成，可试听与迭代"}[state["stage"]] + "**")
    if st.button("载入「江南听雨」示例", type="primary"):
        chat["state"] = update_music(state, SAMPLE)
        chat["title"] = "音乐 · 江南听雨"
        storage.save_chat(chat)
        st.rerun()
    with st.expander("创作草案 · 查看与修改", expanded=state["stage"] != "done"):
        b = state["brief"]
        with st.form(f"music_brief_{chat['id']}_{state['version']}"):
            level = st.selectbox("乐理熟悉度", [""] + LEVELS, index=([""] + LEVELS).index(b["theory_level"] or ""), format_func=lambda v: v or "请选择")
            emotion = st.text_input("想表达的情绪", value=b["emotion"] or "", max_chars=500)
            imagery = st.text_input("脑海中的画面", value=b["imagery"] or "", max_chars=500)
            environment = st.text_input("聆听场景", value=b["environment"] or "", max_chars=500)
            style = st.text_input("风格描述", value=b["style"] or "", max_chars=500)
            a, c = st.columns(2)
            bpm = a.number_input("速度 BPM", min_value=40, max_value=200, value=b["bpm"] or 72, step=1)
            bars = c.number_input("小节数", min_value=2, max_value=16, value=b["bars"] or 8, step=1)
            scale = st.selectbox("调式", list(SCALES), index=list(SCALES).index(b["scale"] or "pentatonic"), format_func=SCALES.get)
            st.caption("72 BPM 接近舒缓步速；8 小节约 27 秒。当前试听使用简易合成音色，风格文字不等于专业编曲效果。")
            if st.form_submit_button("保存创作草案"):
                try:
                    chat["state"] = update_music(state, dict(theory_level=level, emotion=emotion, imagery=imagery, environment=environment,
                                                            style=style, bpm=int(bpm), bars=int(bars), scale=scale))
                    storage.save_chat(chat)
                    st.rerun()
                except AppError as err:
                    st.error(str(err))
    if missing(state):
        st.caption("待补充：" + "、".join(missing(state)))
    else:
        st.write(f"当前草案：{state['brief']['bpm']} BPM · {SCALES[state['brief']['scale']]} · {state['brief']['bars']} 小节")
    if st.button("确认草案并生成音乐" if state["stage"] != "done" else "按当前草案再生成一版", disabled=bool(missing(state)), type="primary"):
        try:
            with st.status("正在生成音乐……", expanded=True) as status:
                next_state, artifact = compose(state, confirmed=True, on_step=st.write)
                chat["state"] = next_state
                if chat["title"] == "新对话":
                    chat["title"] = "音乐 · " + state["brief"]["imagery"][:18]
                storage.save_chat(chat)
                status.update(label="MIDI 和试听音频已生成", state="complete", expanded=False)
            st.rerun()
        except Exception as err:
            st.error(public_error(err))

    for artifact in reversed(state["artifacts"]):
        with st.container(border=True):
            st.markdown(f"**音乐小样 · {artifact['brief']['bpm']} BPM · {artifact['brief']['bars']} 小节**")
            st.caption(f"{artifact['brief']['imagery']} · {artifact['duration']} 秒 · 本地 MIDI 工具生成")
            try:
                wav, midi = artifact_file(artifact["wav"]), artifact_file(artifact["midi"])
                st.audio(str(wav), format="audio/wav")
                a, b = st.columns(2)
                a.download_button("下载 MIDI 乐谱", midi.read_bytes(), f"music-{artifact['id'][:8]}.mid", "audio/midi", key=f"mid_{artifact['id']}")
                b.download_button("下载 WAV 音频", wav.read_bytes(), f"music-{artifact['id'][:8]}.wav", "audio/wav", key=f"wav_{artifact['id']}")
                with st.expander("生成步骤与分轨"):
                    for event in artifact["events"]:
                        st.write(event)
                    for relative in artifact["tracks"]:
                        track = artifact_file(relative)
                        st.download_button(track.name, track.read_bytes(), track.name, "audio/midi", key=artifact["id"] + track.name)
            except AppError as err:
                st.error(str(err))
            if st.button("查看资料与解读" if demo else "检索资料并让 GPT 解读", key=f"explain_{artifact['id']}"):
                try:
                    client = None if demo else make_client("音乐资料解读")
                    index = st.session_state.get("music_index") if not demo else None
                    if index and (index["corpus"] != corpus_id(music_sources()) or index["endpoint"] != client.config.base_url):
                        raise AppError("音乐资料已改变，请重建向量索引，或在音乐资料设置里切回文本检索。")
                    with st.spinner("检索音乐资料……"):
                        answer, hits = explain(artifact, client, semantic=index)
                    artifact.update(answer=answer, sources=hits, usage=list(run_usage))
                    storage.save_chat(chat)
                    st.rerun()
                except Exception as err:
                    st.error(public_error(err))
                    if run_usage:
                        show_usage(run_usage)
            if artifact.get("answer"):
                st.markdown(artifact["answer"])
                if artifact.get("usage"):
                    show_usage(artifact["usage"])
                with st.expander("引用资料原文"):
                    for hit in artifact.get("sources", []):
                        st.markdown(f"**[{hit['citation']}] {hit['source']} · {hit['location']}**")
                        st.write(hit["text"])
                        if hit.get("url"):
                            st.markdown(f"[来源]({hit['url']})")

    with st.expander("音乐资料 · RAG 设置"):
        st.write("内置 4 份源码核查摘要；可添加音乐史书籍、讲义或个人笔记。默认使用本地文本检索，向量检索需调用 embedding API。")
        files = st.file_uploader("添加音乐资料", type=["pdf", "txt", "md"], accept_multiple_files=True, key="music_uploads")
        if st.button("加入音乐资料库", disabled=not files):
            try:
                chunks = []
                for file in files:
                    chunks.extend(load_upload(file.name, file.getvalue()))
                for chunk in chunks:
                    chunk.update(id="music-" + chunk["id"], collection="music")
                storage.add_documents(chunks)
                st.success(f"已加入 {len(chunks)} 个音乐资料片段。")
            except Exception as err:
                st.error(public_error(err))
        st.caption(f"当前 {len(music_sources())} 个片段；只凭来源支持的内容做解释，不编造音乐史出处。")
        a, b = st.columns(2)
        if a.button("建立音乐语义索引"):
            try:
                corpus = music_sources()
                client = make_client("音乐资料向量建库")
                with st.spinner("生成资料向量……"):
                    vectors = client.embeddings([c["text"] for c in corpus], "text-embedding-3-small")
                st.session_state.music_index = {"corpus": corpus_id(corpus), "model": "text-embedding-3-small", "vectors": vectors, "endpoint": client.config.base_url}
                st.success("音乐语义索引已建立，仅在当前浏览器会话内有效。")
                show_usage(run_usage)
            except Exception as err:
                st.error(public_error(err))
        if b.button("使用本地文本检索"):
            st.session_state.pop("music_index", None)
            st.success("已切回不调用 embedding API 的文本检索。")
        st.caption("课件的 GTZAN + CLAP 录音相似度模式需要额外音频数据和本地模型；本入口当前提供音乐文本 RAG，不把文本匹配称为听感匹配。完整原始脚本已保留在项目 vendor/LLMtools 下。")

    for message in chat["messages"]:
        with st.chat_message(message["role"]):
            st.markdown(message["content"])
            if message.get("usage"):
                show_usage(message["usage"])
    if not chat["messages"]:
        st.write("可以从这句话开始：江南梅雨，独坐古镇听雨，我想做一段安静的小样。")
    if prompt := st.chat_input("和音乐搭档聊聊画面、情绪，或想怎样修改……", disabled=demo):
        try:
            with st.spinner("音乐搭档正在整理想法……"):
                next_state, reply = discuss(state, prompt, chat["messages"], make_client("音乐共创"))
            chat["state"] = next_state
            chat["messages"].extend([{"role": "user", "content": prompt}, {"role": "assistant", "content": reply, "usage": list(run_usage)}])
            storage.save_chat(chat)
            st.rerun()
        except Exception as err:
            st.error(public_error(err))
            if run_usage:
                show_usage(run_usage)
    with st.expander("示例来源与运行记录"):
        st.markdown(f"[课程原始 music_composer_agent.py]({SOURCE}) · [课件指定 MIDI MCP]({MCP_SOURCE})")
        st.caption("本入口沿课程示例做接入改编：统一模型与记账、固定本机输出目录、增加明确确认与参数检查。作曲依旧是规则式 MIDI 小样，GPT 不直接生成录音。")
        for event in state["events"][-15:]:
            st.write(event)
        st.download_button("导出音乐对话", json.dumps(chat, ensure_ascii=False, indent=2), "music-conversation.json", "application/json")
