"""Project-local installer/launcher for macOS, Linux and Windows WSL2."""
import argparse
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser

ROOT = Path(__file__).resolve().parent
PYTHON = ROOT / '.venv' / 'bin' / 'python'


def healthy(url):
    try:
        opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(url+'/_stcore/health',timeout=1) as response:return response.status==200
    except Exception:return False


def main():
    parser=argparse.ArgumentParser(description='安装并启动时间伙伴，仅安装项目依赖')
    parser.add_argument('--install-only',action='store_true')
    parser.add_argument('--no-browser',action='store_true')
    parser.add_argument('--port',type=int,default=8517)
    parser.add_argument('--locked',action='store_true',help='使用原开发环境的精确版本；默认使用兼容版本范围')
    args=parser.parse_args()
    if sys.platform=='win32':
        parser.error('当前后台依赖 Unix socket；请在 Windows WSL2/Ubuntu 中运行。')
    if sys.version_info<(3,12):parser.error('请使用 Python 3.12 或更新版本，建议 3.12。')
    if not 1024<=args.port<=65535:parser.error('端口需在1024–65535之间')
    os.chdir(ROOT)
    url=f'http://127.0.0.1:{args.port}'
    if not args.install_only and healthy(url):
        print('这个端口已有 Streamlit 服务。若不是本项目，请使用 --port 8518。')
        if not args.no_browser:webbrowser.open(url+'/?page=time')
        return
    if not PYTHON.exists():subprocess.run([sys.executable,'-m','venv',str(ROOT/'.venv')],check=True)
    requirement=ROOT/('requirements.lock.txt' if args.locked else 'requirements.txt')
    import hashlib
    stamp=ROOT/'.venv/.requirements-sha256'
    digest=hashlib.sha256(requirement.read_bytes()).hexdigest()
    if not stamp.exists() or stamp.read_text()!=digest:
        print('安装项目依赖（不修改全局 Python）',flush=True)
        env=os.environ.copy()
        proxy=urllib.request.getproxies().get('https')
        if proxy:env.setdefault('HTTPS_PROXY',proxy)
        if sys.platform=='darwin' and not env.get('PIP_CERT'):
            # Keep verification enabled; use certificates already trusted by this Mac.
            pem=Path('/etc/ssl/cert.pem').read_bytes()
            for keychain in ['/Library/Keychains/System.keychain','/System/Library/Keychains/SystemRootCertificates.keychain']:
                result=subprocess.run(['/usr/bin/security','find-certificate','-a','-p',keychain],capture_output=True)
                if result.returncode==0:pem+=result.stdout
            ca=ROOT/'.local/system-ca.pem';ca.parent.mkdir(exist_ok=True);ca.write_bytes(pem)
            env['PIP_CERT']=str(ca)
        subprocess.run([str(PYTHON),'-m','pip','install','-r',str(requirement)],env=env,check=True)
        stamp.write_text(digest)
    if sys.platform=='darwin':
        from scripts.setup_macos import build
        build(reminders=False)
    if args.install_only:return
    def launch_browser():
        for _ in range(60):
            if healthy(url):webbrowser.open(url+'/?page=time');return
            time.sleep(.5)
    if not args.no_browser:threading.Thread(target=launch_browser,daemon=True).start()
    print('打开 '+url+'/?page=time；Control+C 停止网页。',flush=True)
    subprocess.run([str(PYTHON),'-m','streamlit','run','app.py','--server.headless=true','--server.address=127.0.0.1',f'--server.port={args.port}'],check=True)


if __name__=='__main__':main()
