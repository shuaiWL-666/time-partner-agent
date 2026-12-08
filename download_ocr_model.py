"""Download the actual safetensors/configs from zai-org/GLM-OCR, without remote code."""
import hashlib
import argparse
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

from huggingface_hub import HfApi, snapshot_download

ROOT = Path(__file__).resolve().parent
MODEL = ROOT / '.local/hf-models/GLM-OCR'
REPO = 'zai-org/GLM-OCR'
REVISION = '2e85a62840ccac27daa451df36c736c4636b8628'
FILES = ['model.safetensors', 'config.json', 'generation_config.json', 'tokenizer.json',
         'tokenizer_config.json', 'preprocessor_config.json', 'processor_config.json',
         'chat_template.jinja', 'README.md']


def checksum(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(8 * 1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def main(weights=None):
    receipt = MODEL / 'download-receipt.json'
    previous = json.loads(receipt.read_text()) if receipt.exists() else {}
    info = HfApi(token=False).model_info(REPO, revision=previous.get('revision', REVISION), files_metadata=True)
    print(f'仓库 {REPO}；版本 {info.sha}', flush=True)
    if weights:
        source = Path(weights).expanduser().resolve()
        expected = next(f for f in info.siblings if f.rfilename == 'model.safetensors')
        if source.stat().st_size != expected.size or checksum(source) != expected.lfs.sha256:
            raise RuntimeError('用户下载的权重不完整或与指定版本不一致，尚未安装。')
        MODEL.mkdir(parents=True, exist_ok=True)
        if source != MODEL / 'model.safetensors':
            shutil.copyfile(source, MODEL / 'model.safetensors')
        print('用户下载的权重 SHA-256 与 Hugging Face 完全一致，已复制到项目。', flush=True)
    files = [f for f in FILES if f != 'model.safetensors'] if weights else FILES
    snapshot_download(REPO, revision=info.sha, local_dir=MODEL, allow_patterns=files,
                      token=False, max_workers=3)
    records = []
    for item in info.siblings:
        if item.rfilename not in FILES:
            continue
        path = MODEL / item.rfilename
        actual = checksum(path)
        if item.lfs and actual != item.lfs.sha256:
            raise RuntimeError(f'校验失败：{item.rfilename}')
        if item.size is not None and path.stat().st_size != item.size:
            raise RuntimeError(f'文件不完整：{item.rfilename}')
        records.append({'name': item.rfilename, 'bytes': path.stat().st_size, 'sha256': actual,
                        'lfs_sha256_verified': bool(item.lfs)})
    data = {'repo': REPO, 'source': f'https://huggingface.co/{REPO}', 'revision': info.sha,
            'downloaded_at': datetime.now(timezone.utc).isoformat(), 'files': records,
            'format': 'original Hugging Face safetensors; not Ollama', 'license': 'MIT'}
    data['acquisition'] = 'user_download' if weights else 'huggingface_hub'
    receipt.write_text(json.dumps(data, ensure_ascii=False, indent=2))
    print(f'完成：{len(records)} 个文件，{sum(f["bytes"] for f in records):,} 字节；权重 SHA-256 校验通过。', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--weights', help='Import an already downloaded model.safetensors; verify it against the pinned HF revision.')
    main(parser.parse_args().weights)
