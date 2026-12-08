"""Install Hugging Face OCR in a project-only environment; no global changes."""
from pathlib import Path
import os
import subprocess
import sys
import urllib.request

ROOT = Path(__file__).resolve().parent


def main():
    local = ROOT / '.local'
    local.mkdir(exist_ok=True)
    python = ROOT / '.venv-ocr/bin/python'
    if not python.exists():
        subprocess.run([sys.executable, '-m', 'venv', str(python.parent.parent)], check=True)
    env = {k: v for k, v in os.environ.items() if not any(s in k.upper() for s in ('TOKEN', 'API_KEY', 'SECRET'))}
    proxy = urllib.request.getproxies().get('https')
    if proxy:
        env['HTTPS_PROXY'] = proxy
    ca = local / 'system-ca.pem'
    if ca.exists():
        env.update(PIP_CERT=str(ca), SSL_CERT_FILE=str(ca), REQUESTS_CA_BUNDLE=str(ca))
    env.update(HF_HOME=str(local / 'hf-cache'), HF_HUB_DISABLE_TELEMETRY='1',
               HF_HUB_DISABLE_IMPLICIT_TOKEN='1', HF_HUB_DISABLE_XET='0',
               HF_XET_HIGH_PERFORMANCE='1',
               HF_HUB_DOWNLOAD_TIMEOUT='120', HF_HUB_ETAG_TIMEOUT='30',
               PYTHONUNBUFFERED='1')
    requirements = ROOT / 'requirements-ocr.txt'
    if not requirements.exists():
        requirements = ROOT / 'requirements-ocr.txt'
    print('1/2 安装项目内 OCR 运行环境', flush=True)
    subprocess.run([str(python), '-m', 'pip', 'install', '-r', str(requirements)], env=env, check=True)
    print('2/2 从 Hugging Face 下载原始模型文件', flush=True)
    subprocess.run([str(python), str(ROOT / 'download_ocr_model.py')], env=env, check=True)


if __name__ == '__main__':
    main()
