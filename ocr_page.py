"""The Hugging Face → Transformers experiment, inside the existing Chatbox."""
import json
from pathlib import Path

import streamlit as st

from core import AppError, public_error
import hf_ocr
import storage


def render(chat, refresh_usage):
    st.markdown('<div class="eyebrow">HUGGING FACE / LOCAL MODEL</div>', unsafe_allow_html=True)
    st.title('文档识别 · GLM-OCR')
    st.write('从 Hugging Face 下载的模型，在这台 Mac 上用 Transformers 运行。上传图片或扫描 PDF，识别后加入现有资料库。')
    status = hf_ocr.model_status()
    if status['ready']:
        st.success('① 模型已下载并校验　→　② 上传文件　→　③ 本机识别　→　④ 加入资料库')
    else:
        st.info('① 模型文件准备中。完成后点击下方按钮刷新状态。')
        st.button('重新检查下载状态')
        st.code('.venv/bin/python setup_ocr.py', language='bash')
        st.caption('此命令安装项目内运行库，再从 Hugging Face 下载模型。下载日志在 evidence/huggingface-setup.log。')
    with st.expander('模型从哪里来？查看下载文件与接入方式'):
        st.markdown('[Hugging Face 原始仓库](https://huggingface.co/zai-org/GLM-OCR/tree/main) · [Transformers 官方用法](https://huggingface.co/docs/transformers/model_doc/glm_ocr)')
        st.write('下载原始 safetensors、图片处理配置、分词器和对话模板；使用 AutoProcessor + GlmOcrForConditionalGeneration 加载。')
        st.caption('模型是 OCR 专用模型；聊天仍使用左侧所选 GPT。此次按整页识别，未接官方 SDK 的版面分区流程。')
        st.code(str(hf_ocr.MODEL), language=None)
        if status['ready']:
            st.caption(f"Hugging Face 版本：{status['revision']} · 权重已按仓库 SHA-256 校验 · MIT")
            st.dataframe([{'文件': f['name'], '大小 MB': round(f['bytes'] / 1_000_000, 3)} for f in status['files']],
                         hide_index=True, use_container_width=True)
    source = st.radio('实验文件', ['内置测试图片', '上传自己的文件'], horizontal=True, key='ocr_source')
    data, name = None, None
    if source == '内置测试图片':
        sample = hf_ocr.ROOT / 'assets/ocr-sample.png'
        if sample.exists():
            data, name = sample.read_bytes(), 'HuggingFace接入实验.png'
            st.image(data, width=650)
            st.caption('这是程序绘制的已知文字样例；点击识别会真实运行模型，不使用预设答案。')
    else:
        upload = st.file_uploader('图片 / 扫描 PDF', type=['png', 'jpg', 'jpeg', 'webp', 'pdf'], key='ocr_upload')
        if upload:
            data, name = upload.getvalue(), upload.name
            if Path(name).suffix.lower() != '.pdf':
                st.image(data, width=650)
    count = 0
    if data:
        try:
            count = hf_ocr.inspect_upload(name, data)
        except AppError as error:
            st.error(str(error))
    left, right = st.columns(2)
    task = left.selectbox('识别任务', hf_ocr.TASKS, key='ocr_task')
    limit = right.selectbox('输出长度上限', [512, 1024, 2048], index=1, key='ocr_output',
                            format_func=lambda n: f'{n} token' + (' · 默认' if n == 1024 else ''))
    pages = [1] if count == 1 else st.multiselect('识别页码（每次最多 3 页）', list(range(1, count + 1)), default=[1] if count else [], max_selections=3)
    st.caption('文件仅在本机处理，不需要 OpenAI 或 Hugging Face Key；识别后可预览并修正。整页输出过长时会标为未完成。')
    if st.button('用 GLM-OCR 识别', type='primary', disabled=not (status['ready'] and count and pages), key='run_ocr'):
        try:
            progress = st.empty()
            def update(item):
                if item['status'] == 'loading':
                    progress.info('正在从本机模型文件加载 GLM-OCR……')
                elif item['status'] == 'recognizing':
                    progress.info(f"正在识别第 {item['current_page']} 页；首次运行可能需要较长时间……")
            with st.spinner('Transformers 正在运行真实模型……'):
                result = hf_ocr.recognize(name, data, pages, task, limit, on_progress=update)
            progress.empty()
            st.session_state.ocr_result = result
            for event in hf_ocr.usage_events(result, chat['id']):
                storage.save_usage(event)
            refresh_usage()
        except Exception as error:
            st.error(public_error(error))
    history = hf_ocr.recent_results()
    with st.expander('恢复最近的识别结果'):
        choices = {r['id']: r for r in history}
        selected = st.selectbox('本机记录', [''] + list(choices), key='ocr_history',
                                format_func=lambda v: f"{choices[v]['name']} · {choices[v]['created'][:19]}" if v else '选择一次识别')
        if st.button('恢复识别结果', disabled=not selected):
            st.session_state.ocr_result = choices[selected]
    result = st.session_state.get('ocr_result')
    if not result:
        return
    st.divider()
    st.subheader(f"识别结果 · {result['name']}")
    if result['status'] == 'error':
        st.error(f"本次识别失败（{result.get('error_type', '未知错误')}）。请尝试更小的图片或单页文件。已完成的页保留在下方。")
        st.caption(f"本机诊断日志：.local/ocr-jobs/{result['id']}/worker.log")
    elif result['status'] == 'incomplete':
        st.warning('部分页面未完整结束。可以查看和下载已有输出；这些页面不会加入资料库。请提高输出长度或缩小识别区域后重试。')
    else:
        st.success('真实模型识别完成。请对照原图检查后加入资料库。')
    inp = sum(p['input_tokens'] for p in result.get('pages', []))
    out = sum(p['output_tokens'] for p in result.get('pages', []))
    a, b, c = st.columns(3)
    a.metric('耗时（含加载）', f"{result.get('elapsed_seconds', 0):.1f} 秒")
    b.metric('本地输入 / 输出 token', f'{inp} / {out}')
    c.metric('API 费用', '$0')
    st.caption(f"运行设备：{result.get('device', '未加载')} · Transformers {result.get('transformers', '—')}。本地 token 计数不是 OpenAI 账单，不包含电费。")
    edits = {}
    for page in result.get('pages', []):
        edits[page['page']] = st.text_area(f"第 {page['page']} 页" + (' · 未完成' if page['status'] != 'success' else ''),
                                         value=page['text'], height=220, key=f"ocr_edit_{result['id']}_{page['page']}")
    text = '\n\n'.join(f"## 第 {p} 页\n\n{t}" for p, t in edits.items())
    st.download_button('下载识别文字', text, Path(result['name']).stem + '-OCR.md', 'text/markdown')
    st.download_button('下载原始结果与用量', json.dumps(result, ensure_ascii=False, indent=2), 'ocr-result.json', 'application/json')
    if st.button('将完整识别的页面加入资料库', disabled=not any(p['status'] == 'success' for p in result.get('pages', []))):
        try:
            chunks = hf_ocr.to_chunks(result, edits)
            existing = {c['id'] for c in storage.documents()}
            if len(existing | {c['id'] for c in chunks}) > 2500:
                raise AppError('资料库已接近 2500 个片段上限，请缩小范围。')
            storage.add_documents(chunks)
            st.success(f'已加入 {len(chunks)} 个资料片段，保留文件名和页码。可到「资料库」检索，或在「示例 Agent」里提问。')
        except Exception as error:
            st.error(public_error(error))
