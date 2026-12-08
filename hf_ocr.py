"""Hugging Face file → local model → source-labelled knowledge chunks."""
from datetime import datetime
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import time
import uuid

from PIL import Image
from core import AppError

ROOT = Path(__file__).resolve().parent
MODEL = ROOT / '.local/hf-models/GLM-OCR'
PYTHON = ROOT / '.venv-ocr/bin/python'
JOBS = ROOT / '.local/ocr-jobs'
TASKS = ['文字', '表格', '公式']
REPO = 'zai-org/GLM-OCR'


def model_status():
    receipt = MODEL / 'download-receipt.json'
    if not PYTHON.exists() or not receipt.exists():
        return {'ready': False}
    try:
        data = json.loads(receipt.read_text())
        data['ready'] = all((MODEL / f['name']).is_file() and (MODEL / f['name']).stat().st_size == f['bytes']
                            for f in data['files']) and any(f['name'] == 'model.safetensors' for f in data['files'])
        return data
    except (ValueError, OSError, KeyError):
        return {'ready': False}


def inspect_upload(name, data):
    if not data or len(data) > 10 * 1024 * 1024:
        raise AppError('请选择一份不超过 10 MB 的文件。')
    suffix = Path(name).suffix.lower()
    try:
        if suffix == '.pdf':
            from pypdf import PdfReader
            reader = PdfReader(io.BytesIO(data))
            if reader.is_encrypted:
                raise AppError('请先解除 PDF 密码保护。')
            count = len(reader.pages)
            if not 1 <= count <= 200:
                raise AppError('请将 PDF 拆分到 1–200 页，本次最多识别其中 3 页。')
            return count
        if suffix not in {'.png', '.jpg', '.jpeg', '.webp'}:
            raise AppError('请选择 PNG、JPG、WebP 或 PDF。')
        with Image.open(io.BytesIO(data)) as image:
            if image.width * image.height > 25_000_000:
                raise AppError('图片过大，请缩小到 2500 万像素以内。')
            image.verify()
        return 1
    except AppError:
        raise
    except Exception:
        raise AppError('无法读取文件，请检查图片 / PDF 是否完整。') from None


def recognize(name, data, pages, task='文字', max_tokens=1024, on_progress=None):
    page_count = inspect_upload(name, data)
    if not pages or len(pages) > 3 or any(type(p) is not int or not 1 <= p <= page_count for p in pages):
        raise AppError('一次请选择 1–3 个有效页码。')
    if task not in TASKS or max_tokens not in {512, 1024, 2048}:
        raise AppError('识别参数无效。')
    if not model_status()['ready']:
        raise AppError('模型尚未下载完整，请先完成 Hugging Face 模型安装。')
    JOBS.mkdir(parents=True, exist_ok=True)
    with (JOBS.parent / 'ocr.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise AppError('这台电脑正在识别另一份文件，请稍后重试。') from None
        job = JOBS / uuid.uuid4().hex
        job.mkdir()
        input_file = 'input' + Path(name).suffix.lower()
        (job / input_file).write_bytes(data)
        request = {'name': Path(name).name, 'pages': sorted(set(pages)), 'task': task,
                   'max_tokens': max_tokens, 'input_file': input_file}
        (job / 'request.json').write_text(json.dumps(request, ensure_ascii=False))
        env = {k: os.environ[k] for k in ('PATH', 'HOME', 'TMPDIR', 'LANG') if k in os.environ}
        env.update(HF_HOME=str(ROOT / '.local/hf-cache'), HF_HUB_OFFLINE='1',
                   TRANSFORMERS_OFFLINE='1', HF_HUB_DISABLE_TELEMETRY='1',
                   HF_HUB_DISABLE_IMPLICIT_TOKEN='1', TOKENIZERS_PARALLELISM='false',
                   PYTORCH_ENABLE_MPS_FALLBACK='1', PYTHONUNBUFFERED='1')
        started = time.monotonic()
        result = {}
        with (job / 'worker.log').open('w') as log:
            process = subprocess.Popen([str(PYTHON), str(ROOT / 'hf_ocr_worker.py'), str(job)],
                                       env=env, cwd=ROOT, stdout=log, stderr=log)
            try:
                while process.poll() is None:
                    if time.monotonic() - started > 600:
                        process.kill()
                        process.wait()
                        result = {'status': 'error', 'error_type': 'TimeoutError', 'pages': [],
                                  'elapsed_seconds': round(time.monotonic() - started, 2)}
                        break
                    if on_progress and (job / 'result.json').exists():
                        on_progress(json.loads((job / 'result.json').read_text()))
                    time.sleep(.4)
                if not result:
                    result = json.loads((job / 'result.json').read_text()) if (job / 'result.json').exists() else {}
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait()
        if result.get('status') not in {'success', 'incomplete', 'error'}:
            result.update(status='error', error_type='WorkerExit')
        result.update(id=job.name, name=Path(name).name, task=task, model=REPO,
                      revision=model_status().get('revision'), created=datetime.now().astimezone().isoformat(),
                      file_sha256=hashlib.sha256(data).hexdigest())
        (job / 'result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2))
        return result


def usage_events(result, chat_id):
    pages = result.get('pages', [])
    entries = list(pages)
    if result['status'] == 'error':
        entries.append({'page': None, 'status': 'error', 'input_tokens': None, 'output_tokens': None})
    for page in entries:
        inp, out = page['input_tokens'], page['output_tokens']
        yield {'id': f"ocr-{result['id']}-{page['page']}", 'action_id': result['id'], 'chat_id': chat_id,
               'created': result['created'], 'purpose': f"文档识别 · {page['page'] or '失败'} 页",
               'model': REPO, 'requested_model': REPO, 'service': 'Hugging Face 下载 · 本机 Transformers',
               'official': False, 'operation': 'local_ocr', 'status': page['status'],
               'input_tokens': inp, 'output_tokens': out, 'total_tokens': inp + out if inp is not None and out is not None else None,
               'cached_tokens': 0, 'cache_write_tokens': 0, 'cache_write_30m_tokens': 0,
               'cache_write_12h_tokens': 0, 'reasoning_tokens': 0, 'service_tier': 'local',
               'elapsed_seconds': page.get('elapsed_seconds', result.get('elapsed_seconds', 0)),
               'estimated_usd': 0, 'price_date': None,
               'cost_note': '本机推理，API 费用为 0；不含电费。token 为本地处理器输入与实际生成序列长度，不是 OpenAI 账单。'}


def to_chunks(result, edits):
    chunks = []
    for page in result.get('pages', []):
        if page['status'] != 'success':
            continue
        text = edits.get(page['page'], page['text']).strip()
        if len(text) > 100_000:
            raise AppError('单页文字超过 10 万字符，请缩短后导入。')
        for offset in range(0, len(text), 600):
            piece = text[offset:offset + 720].strip()
            if piece:
                chunks.append({'id': f"ocr-{result['file_sha256'][:16]}-{result['task']}-{page['page']}-{offset}",
                               'source': result['name'], 'location': f"第 {page['page']} 页 · GLM-OCR",
                               'text': piece, 'url': '', 'ocr_model': REPO, 'ocr_revision': result['revision']})
    if not chunks:
        raise AppError('没有完整识别的文字可加入资料库。请重试，或提高输出长度。')
    return chunks


def recent_results():
    paths = sorted(JOBS.glob('*/result.json'), key=lambda p: p.stat().st_mtime, reverse=True)[:10]
    results = []
    for path in paths:
        try:
            result = json.loads(path.read_text())
            if result.get('status') in {'success', 'incomplete', 'error'} and 'created' in result:
                results.append(result)
        except (ValueError, OSError):
            continue
    return results
