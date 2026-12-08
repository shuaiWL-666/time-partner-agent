"""Persistent personal planning data. Unknown values stay NULL; no demo history."""
from time_partner.paths import PROJECT_ROOT
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date, datetime, timedelta
import csv
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import uuid
from zoneinfo import ZoneInfo

from time_partner.shared.core import AppError, load_upload

ROOT = PROJECT_ROOT / '.local/time-agent'
TZ = ZoneInfo('Asia/Shanghai')
DOMAINS = ['英语 / 托福', 'HCI 申请 / 作品集', '长期学术积累', '学校课业 / 智能制造']
ACTIVE_DB = ContextVar('time_agent_db', default=None)
ROOT_OVERRIDE = ContextVar('time_agent_root', default=None)


def root():return ROOT_OVERRIDE.get() or ROOT


@contextmanager
def isolated_database(directory):
    """Per-context test storage: no global path patch and no personal-data writes."""
    if ACTIVE_DB.get() is not None:raise AppError('不能在正在写入的事务中切换测试库。')
    token=ROOT_OVERRIDE.set(Path(directory))
    try:yield
    finally:ROOT_OVERRIDE.reset(token)


def now():
    return datetime.now(TZ)


def uid():
    return uuid.uuid4().hex


@contextmanager
def connect():
    if ACTIVE_DB.get() is not None:
        yield ACTIVE_DB.get()
        return
    root().mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(root() / 'time-agent.sqlite3', timeout=15)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys=ON')
    db.execute('PRAGMA journal_mode=WAL')
    db.executescript('''
    CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS goals(id TEXT PRIMARY KEY,title TEXT NOT NULL,domain TEXT NOT NULL,
      deadline TEXT,weekly_minutes REAL,baseline REAL,target REAL,unit TEXT NOT NULL DEFAULT '',
      details TEXT NOT NULL DEFAULT '',source TEXT NOT NULL,updated TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY,goal_id TEXT NOT NULL REFERENCES goals(id),
      title TEXT NOT NULL,outcome TEXT NOT NULL,estimate REAL NOT NULL CHECK(estimate>0),
      priority INTEGER NOT NULL CHECK(priority BETWEEN 1 AND 3),deadline TEXT,status TEXT NOT NULL,
      source TEXT NOT NULL,updated TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS plans(id TEXT PRIMARY KEY,day TEXT NOT NULL,state TEXT NOT NULL,
      windows TEXT NOT NULL,buffer REAL NOT NULL,created TEXT NOT NULL);
    CREATE UNIQUE INDEX IF NOT EXISTS one_confirmed_plan ON plans(day) WHERE state='confirmed';
    CREATE TABLE IF NOT EXISTS blocks(id TEXT PRIMARY KEY,plan_id TEXT NOT NULL REFERENCES plans(id),
      task_id TEXT NOT NULL REFERENCES tasks(id),start_at TEXT NOT NULL,end_at TEXT NOT NULL,
      title TEXT NOT NULL,goal_id TEXT NOT NULL,outcome TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS logs(id TEXT PRIMARY KEY,task_id TEXT NOT NULL REFERENCES tasks(id),
      day TEXT NOT NULL,start_at TEXT,minutes REAL CHECK(minutes>=0),outcome TEXT NOT NULL,
      result TEXT NOT NULL,note TEXT NOT NULL,source TEXT NOT NULL,created TEXT NOT NULL,
      import_key TEXT UNIQUE);
    CREATE TABLE IF NOT EXISTS days(day TEXT PRIMARY KEY,note TEXT NOT NULL,closed INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS measures(id TEXT PRIMARY KEY,goal_id TEXT NOT NULL REFERENCES goals(id),
      day TEXT NOT NULL,value REAL NOT NULL,note TEXT NOT NULL,created TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS files(id TEXT PRIMARY KEY,name TEXT NOT NULL,sha256 TEXT NOT NULL UNIQUE,
      path TEXT NOT NULL,kind TEXT NOT NULL,url TEXT NOT NULL,created TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS chunks(id TEXT PRIMARY KEY,file_id TEXT NOT NULL REFERENCES files(id),
      source TEXT NOT NULL,location TEXT NOT NULL,text TEXT NOT NULL,url TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS vectors(chunk_id TEXT PRIMARY KEY REFERENCES chunks(id),model TEXT NOT NULL,vector TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS file_metadata(file_id TEXT PRIMARY KEY REFERENCES files(id),category TEXT NOT NULL,updated TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS chunk_details(chunk_id TEXT PRIMARY KEY REFERENCES chunks(id),body TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS index_versions(id TEXT PRIMARY KEY,body TEXT NOT NULL,created TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS reviews(id TEXT PRIMARY KEY,start_day TEXT NOT NULL,end_day TEXT NOT NULL,
      question TEXT NOT NULL,answer TEXT NOT NULL,sources TEXT NOT NULL,stats TEXT NOT NULL,
      model TEXT NOT NULL,created TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS reminders(block_id TEXT PRIMARY KEY,remote_id TEXT NOT NULL,status TEXT NOT NULL,updated TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS audit(id TEXT PRIMARY KEY,action TEXT NOT NULL,body TEXT NOT NULL,created TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS activity_entries(id TEXT PRIMARY KEY,goal_id TEXT NOT NULL REFERENCES goals(id),
      day TEXT NOT NULL,title TEXT NOT NULL,minutes REAL CHECK(minutes>=0),outcome TEXT NOT NULL,
      result TEXT NOT NULL,note TEXT NOT NULL,source TEXT NOT NULL,created TEXT NOT NULL,import_key TEXT UNIQUE);
    CREATE TABLE IF NOT EXISTS conversations(id TEXT PRIMARY KEY,state TEXT NOT NULL,created TEXT NOT NULL,updated TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS week_plans(id TEXT PRIMARY KEY,start_day TEXT NOT NULL,end_day TEXT NOT NULL,state TEXT NOT NULL,body TEXT NOT NULL,created TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS productivity_insights(id TEXT PRIMARY KEY,goal_id TEXT NOT NULL REFERENCES goals(id),
      activity TEXT NOT NULL,rationale TEXT NOT NULL,next_observation TEXT NOT NULL,evidence TEXT NOT NULL,
      status TEXT NOT NULL,created TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS conversation_messages(id TEXT PRIMARY KEY,conversation_id TEXT NOT NULL REFERENCES conversations(id),
      role TEXT NOT NULL,content TEXT NOT NULL,body TEXT NOT NULL,created TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS conversation_facts(id TEXT PRIMARY KEY,conversation_id TEXT NOT NULL REFERENCES conversations(id),
      goal_id TEXT NOT NULL,field TEXT NOT NULL,value TEXT NOT NULL,quote TEXT NOT NULL,
      message_id TEXT NOT NULL REFERENCES conversation_messages(id),created TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS conversation_fact_status(fact_id TEXT PRIMARY KEY REFERENCES conversation_facts(id),
      status TEXT NOT NULL,reason TEXT NOT NULL,updated TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS learning_sources(provider TEXT PRIMARY KEY,account TEXT,status TEXT NOT NULL,
      last_success TEXT,last_attempt TEXT,error TEXT NOT NULL DEFAULT '');
    CREATE TABLE IF NOT EXISTS learning_events(id TEXT PRIMARY KEY,provider TEXT NOT NULL,account TEXT NOT NULL,
      external_id TEXT NOT NULL,group_key TEXT NOT NULL,kind TEXT NOT NULL,question_id TEXT NOT NULL,
      title TEXT NOT NULL,status TEXT NOT NULL,occurred_at TEXT,updated_at TEXT,minutes REAL,
      score REAL,score_max REAL,version INTEGER NOT NULL,source_url TEXT NOT NULL,content TEXT NOT NULL,
      detail TEXT NOT NULL,data_hash TEXT NOT NULL,observed_at TEXT NOT NULL,
      UNIQUE(provider,account,external_id));
    CREATE INDEX IF NOT EXISTS learning_event_lookup ON learning_events(account,kind,occurred_at);
    CREATE TABLE IF NOT EXISTS learning_event_versions(event_id TEXT NOT NULL,hash TEXT NOT NULL,
      body TEXT NOT NULL,observed_at TEXT NOT NULL,PRIMARY KEY(event_id,hash));
    CREATE TABLE IF NOT EXISTS learning_rules(task_id TEXT PRIMARY KEY REFERENCES tasks(id),account TEXT NOT NULL,
      kind TEXT NOT NULL,criterion TEXT NOT NULL,quantity INTEGER NOT NULL,question_id TEXT NOT NULL,
      min_version INTEGER NOT NULL,created_at TEXT NOT NULL,state TEXT NOT NULL,matched INTEGER NOT NULL DEFAULT 0);
    CREATE TABLE IF NOT EXISTS learning_matches(event_id TEXT PRIMARY KEY REFERENCES learning_events(id),
      task_id TEXT NOT NULL REFERENCES tasks(id),created_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS learning_notices(id TEXT PRIMARY KEY,task_id TEXT,kind TEXT NOT NULL,
      message TEXT NOT NULL,created_at TEXT NOT NULL,read_at TEXT,delivery TEXT NOT NULL DEFAULT 'chat',
      cancelled INTEGER NOT NULL DEFAULT 0);
    ''')
    token=ACTIVE_DB.set(db)
    try:
        with db:
            yield db
    finally:
        ACTIVE_DB.reset(token)
        db.close()


def audit(db, action, body):
    db.execute('INSERT INTO audit VALUES(?,?,?,?)', (uid(), action, json.dumps(body, ensure_ascii=False), now().isoformat()))


def rows(table, where='', params=()):
    if table not in {'goals','tasks','plans','blocks','logs','days','measures','files','chunks','vectors','file_metadata','reviews','reminders','audit','activity_entries','conversations','conversation_messages','conversation_facts','conversation_fact_status'}:
        raise ValueError('Unknown table')
    with connect() as db:
        return [dict(r) for r in db.execute(f'SELECT * FROM {table} ' + where, params)]


def meta(key, value=None):
    with connect() as db:
        if value is not None:
            db.execute('INSERT OR REPLACE INTO meta VALUES(?,?)', (key,json.dumps(value,ensure_ascii=False)))
        row = db.execute('SELECT value FROM meta WHERE key=?',(key,)).fetchone()
        return json.loads(row[0]) if row else None


def initialize():
    """Only seed the four directions explicitly supplied by the user; no dates or hours."""
    with connect() as db:
        if db.execute("SELECT 1 FROM meta WHERE key='initialized'").fetchone():
            return
        titles = ['准备托福，提升英语能力','推进 HCI 申请与作品集','阅读文章和研究 full paper','完成学校课业与智能制造课程']
        for i, (domain,title) in enumerate(zip(DOMAINS,titles)):
            db.execute('INSERT INTO goals(id,title,domain,source,updated) VALUES(?,?,?,?,?)',
                       (f'user-goal-{i+1}',title,domain,'用户 2026-11-30 本次对话',now().isoformat()))
        db.execute("INSERT INTO meta VALUES('initialized','true')")
        audit(db,'initialize_user_directions',{'source':'用户本次对话','unknown':['成绩','目标分数','考试日期','截止日期','每天时长']})


def valid_day(value):
    try:
        return date.fromisoformat(str(value)).isoformat()
    except (ValueError,TypeError):
        raise AppError('日期请使用 YYYY-MM-DD。') from None


def optional_number(value, label, minimum=0):
    if value is None or str(value).strip() == '':
        return None
    try:
        number = float(value)
        import math
        if not math.isfinite(number) or number < minimum:
            raise ValueError
        return number
    except (ValueError,TypeError):
        raise AppError(f'{label}请填写不小于 {minimum} 的数字，未知留空。') from None


def save_goal(goal):
    title = str(goal.get('title') or '').strip()
    if not title or goal.get('domain') not in DOMAINS:
        raise AppError('请填写目标名称并选择方向。')
    item = dict(id=goal.get('id') or uid(), title=title[:300],domain=goal['domain'],
                deadline=valid_day(goal['deadline']) if goal.get('deadline') else None,
                weekly_minutes=optional_number(goal.get('weekly_minutes'),'每周计划分钟'),
                baseline=optional_number(goal.get('baseline'),'起点'),target=optional_number(goal.get('target'),'目标值'),
                unit=str(goal.get('unit',''))[:50],details=str(goal.get('details',''))[:10000],
                source=goal.get('source','用户填写'),updated=now().isoformat())
    with connect() as db:
        keys=','.join(item)
        db.execute(f'INSERT INTO goals({keys}) VALUES({",".join("?" for _ in item)}) ON CONFLICT(id) DO UPDATE SET '+
                   ','.join(f'{k}=excluded.{k}' for k in item if k!='id'),tuple(item.values()))
        audit(db,'save_goal',item)
    return item['id']


def validate_task(task):
    title=str(task.get('title') or '').strip()
    outcome=str(task.get('outcome') or '').strip()
    estimate=optional_number(task.get('estimate'),'预计分钟',1)
    if not title or not outcome or estimate is None or estimate>1440:
        raise AppError('任务需要名称、完成标准及 1–1440 分钟的预计用时。')
    try:
        priority=int(task.get('priority',2))
    except (ValueError,TypeError):
        priority=0
    if priority not in {1,2,3}:
        raise AppError('优先级请选择 1、2 或 3。')
    return {'id':task.get('id') or uid(),'goal_id':task['goal_id'],'title':title[:300],'outcome':outcome[:3000],
            'estimate':estimate,'priority':priority,'deadline':valid_day(task['deadline']) if task.get('deadline') else None,
            'status':task.get('status','todo'),'source':task.get('source','用户填写'),'updated':now().isoformat()}


def add_tasks(tasks):
    items=[validate_task(t) for t in tasks]
    with connect() as db:
        for item in items:
            if not db.execute('SELECT 1 FROM goals WHERE id=?',(item['goal_id'],)).fetchone():
                raise AppError('任务对应的目标不存在。')
            if item['status'] not in {'todo','doing','done','blocked'}:
                raise AppError('任务状态无效。')
            db.execute('INSERT INTO tasks VALUES(?,?,?,?,?,?,?,?,?,?)',tuple(item.values()))
        audit(db,'add_tasks',items)
    return [t['id'] for t in items]


def update_task(task_id,status):
    if status not in {'todo','doing','done','blocked'}:
        raise AppError('任务状态无效。')
    with connect() as db:
        db.execute('UPDATE tasks SET status=?,updated=? WHERE id=?',(status,now().isoformat(),task_id))
        audit(db,'task_status',{'task_id':task_id,'status':status})


def edit_task(task):
    item=validate_task(task)
    with connect() as db:
        if not db.execute('SELECT 1 FROM tasks WHERE id=?',(item['id'],)).fetchone():raise AppError('任务不存在。')
        db.execute('UPDATE tasks SET title=?,outcome=?,estimate=?,priority=?,deadline=?,updated=? WHERE id=?',
                   (item['title'],item['outcome'],item['estimate'],item['priority'],item['deadline'],item['updated'],item['id']))
        audit(db,'edit_task',item)


def save_log(task_id, day, minutes, outcome='', result='进行中', note='', start_at=None, source='用户填写', import_key=None):
    day=valid_day(day)
    if day>now().date().isoformat():
        raise AppError('实际记录不能填写未来日期。')
    minutes=optional_number(minutes,'实际分钟')
    if minutes is not None and minutes>1440:
        raise AppError('单条实际记录不能超过一天。')
    if result not in {'进行中','已完成','受阻'}:
        raise AppError('执行结果无效。')
    with connect() as db:
        if not db.execute('SELECT 1 FROM tasks WHERE id=?',(task_id,)).fetchone():
            raise AppError('对应任务不存在。')
        if import_key and db.execute('SELECT 1 FROM logs WHERE import_key=?',(import_key,)).fetchone():
            return False
        total=day_minutes(db,day)
        if minutes is not None and total+minutes>1440:
            raise AppError('这一天的记录已超过 24 小时，请检查重复记录。')
        db.execute('INSERT INTO logs VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                   (uid(),task_id,day,start_at,minutes,outcome,result,note,source,now().isoformat(),import_key))
        db.execute('UPDATE tasks SET status=?,updated=? WHERE id=?',
                   ({'已完成':'done','受阻':'blocked','进行中':'doing'}[result],now().isoformat(),task_id))
        db.execute('UPDATE days SET closed=0 WHERE day=?',(day,))
        audit(db,'save_log',{'task_id':task_id,'day':day,'minutes':minutes,'result':result,'source':source})
    return True


def close_day(day,note):
    day=valid_day(day)
    if day>now().date().isoformat():
        raise AppError('未来日期不能标为记录完整。')
    with connect() as db:
        if db.execute('SELECT 1 FROM logs WHERE day=? AND minutes IS NULL',(day,)).fetchone():
            raise AppError('这一天仍有用时未知的记录，请补齐后再标记完整。')
        if db.execute('SELECT 1 FROM activity_entries WHERE day=? AND minutes IS NULL',(day,)).fetchone():
            raise AppError('这一天仍有用时未知的对话记录，请补齐后再标记完整。')
        db.execute('INSERT OR REPLACE INTO days VALUES(?,?,1)',(day,note))


def edit_log(log_id,minutes,outcome,note):
    value=optional_number(minutes,'实际分钟')
    with connect() as db:
        old=db.execute('SELECT * FROM logs WHERE id=?',(log_id,)).fetchone()
        if not old:raise AppError('这条记录不存在。')
        total=day_minutes(db,old['day'])-(old['minutes'] or 0)
        if value is not None and total+value>1440:raise AppError('当天总用时不能超过 24 小时。')
        db.execute('UPDATE logs SET minutes=?,outcome=?,note=? WHERE id=?',(value,outcome,note,log_id))
        db.execute('UPDATE days SET closed=0 WHERE day=?',(old['day'],))
        audit(db,'correct_actual_log',{'before':dict(old),'after':{'minutes':value,'outcome':outcome,'note':note}})


def add_measure(goal_id,day,value,note):
    day=valid_day(day);value=optional_number(value,'实际数值')
    if value is None or day>now().date().isoformat():
        raise AppError('请填写实际日期和测量数值。')
    with connect() as db:
        db.execute('INSERT INTO measures VALUES(?,?,?,?,?,?)',(uid(),goal_id,day,value,note,now().isoformat()))


def import_document(name,data,kind='用户上传',url=''):
    from time_partner.knowledge.time_rag import document_chunks
    chunks=document_chunks(name,data)
    digest=hashlib.sha256(data).hexdigest()
    file_id=digest[:24]
    directory=root()/'uploads';directory.mkdir(parents=True,exist_ok=True)
    path=directory/(digest+Path(name).suffix.lower())
    path.write_bytes(data)
    with connect() as db:
        existing=db.execute('SELECT id FROM files WHERE sha256=?',(digest,)).fetchone()
        if existing:return {'duplicate':True,'chunks':db.execute('SELECT COUNT(*) FROM chunks WHERE file_id=?',(existing[0],)).fetchone()[0],'id':existing[0]}
        db.execute('INSERT INTO files VALUES(?,?,?,?,?,?,?)',(file_id,Path(name).name,digest,str(path),kind,url,now().isoformat()))
        for c in chunks:
            db.execute('INSERT INTO chunks VALUES(?,?,?,?,?,?)',(c['id'],file_id,Path(name).name,c['location'],c['text'],url))
            db.execute('INSERT INTO chunk_details VALUES(?,?)',(c['id'],json.dumps(c['detail'],ensure_ascii=False)))
        audit(db,'upload_document',{'name':Path(name).name,'sha256':digest,'chunks':len(chunks),'kind':kind})
    return {'duplicate':False,'chunks':len(chunks),'id':file_id}


def parse_csv(data, kind):
    if len(data)>2*1024*1024:raise AppError('CSV 最多 2 MB。')
    try:
        reader=csv.DictReader(io.StringIO(data.decode('utf-8-sig')))
        items=list(reader)
    except (UnicodeError,csv.Error):
        raise AppError('CSV 请保存为 UTF-8 编码。') from None
    if not 1<=len(items)<=1000:raise AppError('每次导入 1–1000 行。')
    required={'tasks':{'goal_id','title','outcome','estimate','priority'},'logs':{'task_id','day','minutes','outcome','result','note'}}[kind]
    if not required.issubset(set(reader.fieldnames or [])):
        raise AppError('列名不匹配，请下载空白模板填写。')
    return items


def import_csv(name,data,kind):
    items=parse_csv(data,kind)
    digest=hashlib.sha256(data).hexdigest()
    if meta('csv-'+digest):return 0
    # Re-entrant connections share this transaction: invalid rows roll back the entire upload.
    with connect() as db:
        count=_apply_csv(items,kind,digest,name)
        uploads=root()/'uploads';uploads.mkdir(exist_ok=True)
        path=uploads/(digest+'.csv');path.write_bytes(data)
        db.execute('INSERT OR IGNORE INTO files VALUES(?,?,?,?,?,?,?)',
                   (digest[:24],Path(name).name,digest,str(path),'CSV '+kind,'',now().isoformat()))
        meta('csv-'+digest,True)
    return count


def _apply_csv(items,kind,digest,name):
    if kind=='tasks':
        existing={t['id'] for t in rows('tasks')}
        tasks=[{**r,'id':f'csv-{digest[:16]}-{i}','source':f'上传 CSV：{Path(name).name}'} for i,r in enumerate(items)]
        fresh=[t for t in tasks if t['id'] not in existing]
        add_tasks(fresh)
        return len(fresh)
    return sum(save_log(r['task_id'],r['day'],r['minutes'],r['outcome'],r['result'],r['note'],
                        source=f'上传 CSV：{Path(name).name}',import_key=f'{digest}-{i}') for i,r in enumerate(items))


def export_database():
    import tempfile
    with tempfile.NamedTemporaryFile(suffix='.sqlite3') as tmp:
        with connect() as db:
            dest=sqlite3.connect(tmp.name);db.backup(dest);dest.execute('PRAGMA journal_mode=DELETE');dest.close()
        return Path(tmp.name).read_bytes()


def day_minutes(conn,day):
    return sum(conn.execute(f'SELECT COALESCE(SUM(minutes),0) FROM {t} WHERE day=?',(str(day),)).fetchone()[0] for t in ['logs','activity_entries'])


def save_activity(goal_id,day,title,minutes,outcome='',result='进行中',note='',import_key=None):
    day=valid_day(day);minutes=optional_number(minutes,'实际分钟')
    if day>now().date().isoformat():raise AppError('实际执行记录不能使用未来日期。')
    if not title.strip() or result not in {'进行中','已完成','受阻'}:raise AppError('请说明实际做了什么。')
    with connect() as conn:
        if import_key and conn.execute('SELECT 1 FROM activity_entries WHERE import_key=?',(import_key,)).fetchone():return False
        if minutes is not None and day_minutes(conn,day)+minutes>1440:raise AppError('当天累计超过 24 小时，请核对是否重复记录。')
        conn.execute('INSERT INTO activity_entries VALUES(?,?,?,?,?,?,?,?,?,?,?)',
            (uid(),goal_id,day,title[:300],minutes,outcome,result,note,'用户对话自报',now().isoformat(),import_key))
        conn.execute('UPDATE days SET closed=0 WHERE day=?',(day,))
        audit(conn,'save_conversation_activity',{'goal_id':goal_id,'day':day,'minutes':minutes,'message_id':import_key})
    return True


def edit_activity(entry_id,minutes,outcome,note,goal_id=None,title=None):
    value=optional_number(minutes,'实际分钟')
    with connect() as conn:
        old=conn.execute('SELECT * FROM activity_entries WHERE id=?',(entry_id,)).fetchone()
        if not old:raise AppError('没有找到这条对话记录。')
        if value is not None and day_minutes(conn,old['day'])-(old['minutes'] or 0)+value>1440:raise AppError('当天累计超过 24 小时。')
        goal_id=goal_id or old['goal_id'];title=title or old['title']
        if not conn.execute('SELECT 1 FROM goals WHERE id=?',(goal_id,)).fetchone():raise AppError('没有找到所属目标。')
        conn.execute('UPDATE activity_entries SET minutes=?,outcome=?,note=?,goal_id=?,title=? WHERE id=?',(value,outcome,note,goal_id,title,entry_id))
        conn.execute('UPDATE days SET closed=0 WHERE day=?',(old['day'],))
        audit(conn,'correct_conversation_activity',{'before':dict(old),'after':{'minutes':value,'outcome':outcome,'note':note,'goal_id':goal_id,'title':title}})
