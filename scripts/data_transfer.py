"""Offline transfer of personal data. Archives never belong in Git.

Stop the web app and the learning worker on both machines before transferring.
Import only backups you exported yourself; restore refuses an existing data directory.
"""
from time_partner.paths import PROJECT_ROOT
import argparse
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile
import zipfile

ROOT=PROJECT_ROOT
DATABASES=('chatbox.sqlite3','time-agent/time-agent.sqlite3')
FOLDERS=('time-agent/uploads',)


def export_data(project,output):
    local=project/'.local'
    if output.exists():raise ValueError('备份文件已存在，请换一个文件名。')
    if not any((local/p).is_file() for p in DATABASES):raise ValueError('源目录没有个人数据库。')
    output.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        staging=Path(tmp)
        for rel in DATABASES:
            source=local/rel
            if source.is_file():
                target=staging/rel;target.parent.mkdir(parents=True,exist_ok=True)
                with sqlite3.connect(source.as_uri()+'?mode=ro',uri=True) as src,sqlite3.connect(target) as dst:src.backup(dst)
        for rel in FOLDERS:
            folder=local/rel
            if folder.exists():
                # Only normal files; don't follow symlinks out of the personal data directory.
                for f in folder.rglob('*'):
                    if f.is_file() and not f.is_symlink() and f.resolve().is_relative_to(folder.resolve()):
                        target=staging/f.relative_to(local);target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(f,target)
        (staging/'manifest.json').write_text(json.dumps({'format':1,'private_data':True,'credentials_included':False}))
        with zipfile.ZipFile(output,'x',compression=zipfile.ZIP_DEFLATED) as archive:
            for f in staging.rglob('*'):
                if f.is_file():archive.write(f,f.relative_to(staging))
    output.chmod(0o600)
    print('个人备份已保存（含对话/资料原文，不含系统钥匙串与登录会话）：',output)


def restore_data(archive,project):
    local=project/'.local'
    if local.exists():raise ValueError('目标 .local 已存在。请在尚未启动过的全新项目副本中导入，避免覆盖。')
    with tempfile.TemporaryDirectory(dir=project) as tmp:
        staged=Path(tmp)/'data';staged.mkdir()
        with zipfile.ZipFile(archive) as z:
            if json.loads(z.read('manifest.json')).get('format')!=1:raise ValueError('不支持的备份版本')
            for info in z.infolist():
                p=Path(info.filename)
                allowed=info.filename in (*DATABASES,'manifest.json') or any(info.filename.startswith(x+'/') for x in FOLDERS)
                if not allowed or p.is_absolute() or '..' in p.parts:raise ValueError('备份包含无效路径')
                target=staged/p
                if info.is_dir():target.mkdir(parents=True,exist_ok=True)
                else:
                    target.parent.mkdir(parents=True,exist_ok=True)
                    with z.open(info) as src,target.open('wb') as dst:shutil.copyfileobj(src,dst)
        database=staged/'time-agent/time-agent.sqlite3'
        if database.exists():
            with sqlite3.connect(database) as c:
                if c.execute('PRAGMA integrity_check').fetchone()[0]!='ok':raise ValueError('数据库校验失败')
                for fid,path in c.execute('SELECT id,path FROM files').fetchall():
                    upload=staged/'time-agent/uploads'/Path(path).name
                    if upload.exists():c.execute('UPDATE files SET path=? WHERE id=?',(str(local/'time-agent/uploads'/upload.name),fid))
                # Machine-specific sessions/permissions must be established on the new device.
                c.execute("DELETE FROM meta WHERE key IN ('reminder_source','learning_heartbeat','learning_phone_status')")
                for cid,state in c.execute('SELECT id,state FROM conversations').fetchall():
                    value=json.loads(state);value.pop('inflight',None)
                    c.execute('UPDATE conversations SET state=? WHERE id=?',(json.dumps(value,ensure_ascii=False),cid))
        shutil.move(str(staged),str(local))
    print('已恢复数据。请重新设置模型密钥、Goomuse 登录及手机提醒授权。')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=['export','restore']);p.add_argument('archive',type=Path)
    p.add_argument('--project',type=Path,default=ROOT)
    a=p.parse_args()
    try:
        if a.action=='export':export_data(a.project.resolve(),a.archive.expanduser().resolve())
        else:restore_data(a.archive.expanduser().resolve(),a.project.resolve())
    except (ValueError,OSError,sqlite3.DatabaseError,zipfile.BadZipFile) as e:p.exit(1,str(e)+'\n')

if __name__=='__main__':main()
