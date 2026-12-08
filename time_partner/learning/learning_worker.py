"""Detached, user-local monitoring process; secrets live only in RAM."""
from time_partner.paths import PROJECT_ROOT
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import socket
import socketserver
import subprocess
import sys
import tempfile
import threading
import time

from time_partner.shared import time_store as db
from time_partner.learning import learning_monitor as monitor
from time_partner.learning.goomuse_sync import GoomuseClient,AuthenticationRequired
from time_partner.shared.core import AppError

def socket_dir():
    digest=hashlib.sha256(str(db.root().resolve()).encode()).hexdigest()[:16]
    return Path(tempfile.gettempdir())/f'chatbox-monitor-{os.getuid()}-{digest}'

def rpc(action,timeout=40,**kwargs):
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as s:
        s.settimeout(timeout)
        try:
            s.connect(str(socket_dir()/'control.sock'))
            s.sendall((json.dumps({'action':action,**kwargs})+'\n').encode());s.shutdown(socket.SHUT_WR)
            result=b''
            while True:
                part=s.recv(65536)
                if not part:break
                result+=part
                if len(result)>200000:raise AppError('后台返回异常。')
            data=json.loads(result)
        except (OSError,ValueError):raise AppError('跟进后台未运行，点“启动后台”后再试。') from None
    if not data.get('ok'):raise AppError(data.get('error','后台暂时无法完成操作。'))
    return data

def running():
    try:return rpc('status',timeout=1)
    except AppError:return {'ok':False,'running':False,'connected':False}

def ensure_started():
    state=running()
    if state.get('running'):return state
    folder=socket_dir();folder.mkdir(mode=0o700,parents=True,exist_ok=True);folder.chmod(0o700)
    log=db.root()/'monitor-process.log';log.parent.mkdir(parents=True,exist_ok=True)
    with log.open('ab') as output:
        os.chmod(log,0o600)
        process=subprocess.Popen([sys.executable,'-m','time_partner.learning.learning_worker','--serve','--root',str(db.root().resolve())],
            cwd=PROJECT_ROOT,stdin=subprocess.DEVNULL,stdout=output,stderr=output,
            start_new_session=True,close_fds=True)
        threading.Thread(target=process.wait,daemon=True).start()
    for _ in range(40):
        state=running()
        if state.get('running'):return state
        time.sleep(.1)
    raise AppError('后台尚未启动，请查看连接状态后重试。')

def phone_cycle():
    """EventKit owns pre-scheduled reminders; background owns completion/catch-up."""
    from time_partner.planner import time_reminders as reminders
    source_id=db.meta('reminder_source')
    if not source_id:return {'state':'not_configured'}
    if not reminders.call('status')['authorized']:return {'state':'permission_required'}
    reminders.pull(source_id)
    monitor.reconcile()  # A manual completion on the phone also cancels queued follow-ups.
    blocks,obsolete=reminders.payload()
    if blocks or obsolete:reminders.sync(source_id,int((db.meta('learning_preferences') or {}).get('lead_minutes',5)))
    pending=[];cancelled=[];ids=[]
    with db.connect() as c:
        rows=[dict(r) for r in c.execute("SELECT * FROM learning_notices WHERE kind='due' AND "
            "(delivery<>'phone_written' OR cancelled=1)")]
    from datetime import timedelta
    for n in rows:
        external='notice-'+hashlib.sha256(n['id'].encode()).hexdigest()[:24]
        if n['cancelled']:
            cancelled.append(external);continue
        # Don't send yesterday's queued notification when permissions become available.
        if n['created_at'][:10]!=db.now().date().isoformat():continue
        if not monitor.fresh(monitor.source_status(),db.now()):continue
        pending.append({'id':external,'title':'时间伙伴 · 计划跟进','start_at':(db.now()+timedelta(minutes=1)).isoformat(),
                        'outcome':n['message'],'completed':False});ids.append(n['id'])
    if pending or cancelled:
        reminders.call('sync',source_id=source_id,blocks=pending,obsolete=cancelled,lead_minutes=0)
        with db.connect() as c:
            for nid in ids:c.execute("UPDATE learning_notices SET delivery='phone_written' WHERE id=?",(nid,))
    return {'state':'written_not_delivery_verified','followups':len(ids)}

class Service:
    def __init__(self):
        self.client=None;self.lock=threading.RLock();self.wake=threading.Event()
        self.stopping=False;self.due=0;self.last_phone=0;self.syncing=False
        self.started=monitor.now_iso()
    def handle(self,request):
        action=request.get('action')
        if action=='status':
            return {'ok':True,'running':True,'pid':os.getpid(),'started':self.started,
                    'connected':self.client is not None,'syncing':self.syncing,'source':monitor.source_status()}
        if action in {'connect','resume'}:
            candidate=GoomuseClient()
            try:
                account=(candidate.resume(request.get('session')) if action=='resume' else
                         candidate.login(str(request.get('username','')),str(request.get('password',''))))
                with self.lock:
                    if self.client:self.client.close()
                    self.client=candidate
                    monitor.set_source('connecting',account)
                    self.due=0;self.wake.set()
                return {'ok':True,'account':account,'state':'sync_requested'}
            except Exception:
                candidate.close();raise
            finally:
                request.pop('password',None);request.pop('session',None)
        if action=='sync':
            if not self.client:raise AppError('请先连接 Goomuse。')
            self.due=0;self.wake.set();return {'ok':True,'state':'sync_requested'}
        if action=='disconnect':
            with self.lock:
                if self.client:self.client.close()
                self.client=None
                old=monitor.source_status();monitor.set_source('disconnected',old.get('account'))
            return {'ok':True}
        if action=='stop':
            self.stopping=True;self.wake.set();return {'ok':True}
        raise AppError('不支持此后台操作。')
    def tick(self):
        at=time.monotonic()
        with self.lock:
            if self.client and at>=self.due:
                self.syncing=True
                try:
                    records=self.client.collect()
                    receipt=monitor.ingest(self.client.account,records)
                    db.meta('learning_last_receipt',receipt)
                    db.meta('learning_coverage',self.client.coverage)
                except AuthenticationRequired as e:
                    monitor.set_source('auth_required',self.client.account,str(e));self.client.close();self.client=None
                except Exception as e:
                    error=str(e) if isinstance(e,AppError) else '数据同步失败，原有记录已保留；完成情况暂时未知。'
                    monitor.set_source('error',self.client.account,error)
                finally:self.syncing=False;self.due=time.monotonic()+600
        monitor.reconcile()
        monitor.queue_reminders()
        if at-self.last_phone>=60:
            try:db.meta('learning_phone_status',phone_cycle())
            except Exception as e:db.meta('learning_phone_status',{'state':'error','error':str(e) if isinstance(e,AppError) else '手机提醒同步暂时失败。'})
            self.last_phone=at
        db.meta('learning_heartbeat',{'at':monitor.now_iso(),'pid':os.getpid(),'interval_seconds':600})

def serve(root):
    db.ROOT=Path(root);db.initialize()
    folder=socket_dir();folder.mkdir(mode=0o700,parents=True,exist_ok=True);folder.chmod(0o700)
    lockfile=(folder/'worker.lock').open('a');os.chmod(folder/'worker.lock',0o600)
    try:fcntl.flock(lockfile,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError:return
    sock=folder/'control.sock'
    if sock.exists():sock.unlink()
    service=Service()
    old=monitor.source_status()
    monitor.set_source('disconnected',old.get('account'),'后台已启动，请连接 Goomuse；登录凭据不落盘。')
    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            try:
                raw=self.rfile.readline(65537)
                if len(raw)>65536:raise AppError('请求过大。')
                req=json.loads(raw);raw=None
                result=service.handle(req)
            except Exception as e:
                result={'ok':False,'error':str(e) if isinstance(e,AppError) else '后台操作失败，请重试。'}
            self.wfile.write((json.dumps(result,ensure_ascii=False)+'\n').encode())
    class Server(socketserver.ThreadingUnixStreamServer):
        daemon_threads=True
    server=Server(str(sock),Handler);os.chmod(sock,0o600)
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    try:
        while not service.stopping:
            try:service.tick()
            except Exception:db.meta('learning_worker_error','后台检查失败，将自动重试；原有记录保留。')
            service.wake.wait(30);service.wake.clear()
    finally:
        server.shutdown();server.server_close()
        if service.client:service.client.close()
        monitor.set_source('disconnected',monitor.source_status().get('account'),'后台已停止。')
        if sock.exists():sock.unlink()
        lockfile.close()

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--serve',action='store_true');parser.add_argument('--root',required=True)
    args=parser.parse_args()
    if args.serve:serve(args.root)

