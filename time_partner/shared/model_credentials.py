"""Endpoint-scoped secrets in macOS Keychain; non-secret settings in local JSON."""
from time_partner.paths import PROJECT_ROOT
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from urllib.parse import urlsplit, urlunsplit
from time_partner.shared import storage
from time_partner.shared.core import AppError

BINARY=PROJECT_ROOT/'.local/chatbox-credentials'
FIELDS={'provider_choice','model_choice','custom_model_id','model_effort','saved_endpoints'}

def endpoint(value):
    p=urlsplit(value.strip())
    if not p.hostname or p.username or p.password or p.query or p.fragment:
        raise AppError('接口地址不能包含凭据、查询参数或片段。')
    return urlunsplit((p.scheme.lower(),p.netloc.lower(),p.path.rstrip('/'),'',''))

def read_preferences():
    try:
        value=json.loads((storage.ROOT/'model-preferences.json').read_text())
        return {k:v for k,v in value.items() if k in FIELDS or k.startswith(('base_','protocol_'))}
    except (FileNotFoundError,ValueError,OSError):return {}

def save_preferences(values):
    safe={k:v for k,v in values.items() if k in FIELDS or k.startswith(('base_','protocol_'))}
    storage.ROOT.mkdir(parents=True,exist_ok=True)
    path=storage.ROOT/'model-preferences.json'
    temp=path.with_suffix('.tmp')
    fd=os.open(temp,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
    with os.fdopen(fd,'w') as file:json.dump(safe,file,ensure_ascii=False)
    temp.replace(path)

def account(base):
    return hashlib.sha256((str(storage.ROOT.resolve())+'\n'+endpoint(base)).encode()).hexdigest()

def call(action,base,key=None):
    if sys.platform != 'darwin':
        try:
            import keyring
            service='local.chatbox.model-credentials'
            user=account(base)
            if action=='get':return {'key':keyring.get_password(service,user) or ''}
            if action=='set':keyring.set_password(service,user,key)
            elif action=='delete':
                if keyring.get_password(service,user) is not None:keyring.delete_password(service,user)
            return {'ok':True}
        except Exception:
            raise AppError('系统密钥服务不可用；可配置桌面 Secret Service，或通过环境变量 CHATBOX_API_KEY 提供密钥。') from None
    if not BINARY.exists():
        try:
            from scripts.setup_macos import build
            build(reminders=False)
        except (Exception,SystemExit):
            raise AppError('请先运行 python3 setup_macos.py，编译 Mac 安全密钥存储桥接。') from None
    payload={'action':action,'account':account(base)}
    if key is not None:payload['key']=key
    try:
        result=subprocess.run([str(BINARY)],input=json.dumps(payload),text=True,capture_output=True,timeout=30)
        value=json.loads(result.stdout)
    except (OSError,ValueError,subprocess.TimeoutExpired):
        raise AppError('无法访问 Mac 钥匙串；原有密钥没有被清除。') from None
    if value.get('error'):raise AppError('Mac 钥匙串暂时不可用；原有连接未被替换。')
    return value

def load(base):
    base=endpoint(base)
    if base not in read_preferences().get('saved_endpoints',[]):
        env_base=os.environ.get('CHATBOX_BASE_URL','https://api.openai.com/v1')
        return os.environ.get('CHATBOX_API_KEY','') if base==endpoint(env_base) else ''
    return call('get',base).get('key','')

def save(base,key):
    base=endpoint(base)
    call('set',base,key.strip())
    prefs=read_preferences();prefs['saved_endpoints']=sorted(set(prefs.get('saved_endpoints',[]))|{base})
    save_preferences(prefs)

def forget(base):
    base=endpoint(base);call('delete',base)
    prefs=read_preferences();prefs['saved_endpoints']=[b for b in prefs.get('saved_endpoints',[]) if b!=base]
    save_preferences(prefs)
