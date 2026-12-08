"""Persistent evidence, conservative completion matching and deduplicated notices."""
from datetime import datetime,timedelta
import hashlib
import json
from time_partner.shared import time_store as db
from time_partner.shared.core import AppError
from time_partner.learning.goomuse_sync import KINDS

CRITERIA={'submitted':'提交练习','graded':'获得批改','revised':'提交修改版'}
def dump(x): return json.dumps(x,ensure_ascii=False,sort_keys=True)
def now_iso(): return db.now().isoformat()

def source_status():
    with db.connect() as c:
        row=c.execute("SELECT * FROM learning_sources WHERE provider='goomuse'").fetchone()
        return dict(row) if row else {'status':'disconnected','account':None,'last_success':None,'error':''}

def set_source(status,account=None,error=''):
    at=now_iso()
    with db.connect() as c:
        old=c.execute("SELECT * FROM learning_sources WHERE provider='goomuse'").fetchone()
        last=old['last_success'] if old and old['account']==account else None
        if status=='ready':last=at
        c.execute("INSERT OR REPLACE INTO learning_sources VALUES('goomuse',?,?,?,?,?)",
                  (account,status,last,at,error[:500]))

def ingest(account,records):
    if not account:raise AppError('未确认同步账号。')
    at=now_iso();new=changed=0
    with db.connect() as c:
        for record in records:
            if record['kind'] not in KINDS:raise AppError('来源题型无效。')
            eid=hashlib.sha256(('goomuse:'+account+':'+record['external_id']).encode()).hexdigest()
            body=dump(record);digest=hashlib.sha256(body.encode()).hexdigest()
            old=c.execute('SELECT data_hash FROM learning_events WHERE id=?',(eid,)).fetchone()
            if old and old['data_hash']==digest:continue
            new+=int(not old);changed+=int(bool(old))
            fields=['external_id','group_key','kind','question_id','title','status','occurred_at','updated_at',
                    'minutes','score','score_max','version','source_url','content']
            values=[record.get(k) for k in fields]
            c.execute('INSERT INTO learning_events VALUES('+','.join(['?']*20)+') ON CONFLICT(id) DO UPDATE SET '+
                      ','.join(k+'=excluded.'+k for k in fields+['detail','data_hash','observed_at']),
                      (eid,'goomuse',account,*values,dump(record['detail']),digest,at))
            c.execute('INSERT OR IGNORE INTO learning_event_versions VALUES(?,?,?,?)',(eid,digest,body,at))
        db.audit(c,'goomuse_sync',{'account':account,'new':new,'updated':changed,'received':len(records)})
    set_source('ready',account)
    return {'new':new,'updated':changed,'received':len(records)}

def events(kind=None,limit=100,query=''):
    source=source_status()
    with db.connect() as c:
        rows=[dict(r) for r in c.execute('SELECT * FROM learning_events WHERE account=?'+
              (' AND kind=?' if kind else '')+' ORDER BY occurred_at DESC,version DESC LIMIT ?',
              (source.get('account'),kind,min(max(int(limit),1),1000)) if kind else
              (source.get('account'),min(max(int(limit),1),1000)))]
    if query:
        terms=[t for t in query.strip().split() if t]
        rows=[r for r in rows if any(t.lower() in (r['title']+' '+r['content']).lower() for t in terms)]
    return rows

def recent_summary(limit=12):
    rows=events(limit=limit)
    return [{'id':r['id'],'kind':r['kind'],'title':r['title'],'status':r['status'],'date':r['occurred_at'],
             'minutes':r['minutes'],'score':r['score'],'scale':r['score_max'],'version':r['version'],
             'question_id':r['question_id'],'source_url':r['source_url'],'score_note':'平台练习分，非正式考试成绩'}
            for r in rows]

def set_rule(task_id,kind,criterion,quantity=1,question_id='',min_version=2):
    src=source_status()
    if not src.get('account'):raise AppError('请先连接 Goomuse，再指定自动跟进的练习。')
    if kind not in KINDS or criterion not in CRITERIA:raise AppError('题型或完成标准无效。')
    if isinstance(quantity,bool) or not isinstance(quantity,int) or not 1<=quantity<=100:raise AppError('数量须为 1–100 的整数。')
    if not isinstance(min_version,int) or not 2<=min_version<=99:raise AppError('修改版从第 2 版起。')
    if criterion=='revised' and kind not in {'email','academic_discussion'}:raise AppError('修改版本跟进只适用于写作。')
    with db.connect() as c:
        task=c.execute('SELECT * FROM tasks WHERE id=?',(task_id,)).fetchone()
        if not task or task['status']=='done':raise AppError('请选择尚未完成的计划任务。')
        old=c.execute('SELECT * FROM learning_rules WHERE task_id=?',(task_id,)).fetchone()
        if old and old['matched']:raise AppError('此任务已有匹配证据，修改标准前请先核对这些记录。')
        c.execute('INSERT OR REPLACE INTO learning_rules VALUES(?,?,?,?,?,?,?,?,?,0)',
                  (task_id,src['account'],kind,criterion,quantity,question_id.strip()[:100],min_version,now_iso(),'pending'))
        db.audit(c,'learning_rule',{'task_id':task_id,'kind':kind,'criterion':criterion,'quantity':quantity,'question_id':question_id})
    return task_rules(task_id)[0]

def task_rules(task_id=None):
    with db.connect() as c:
        rows=c.execute("SELECT r.*,t.title,t.status task_status,b.start_at,b.end_at,p.state plan_state FROM learning_rules r "
            "JOIN tasks t ON t.id=r.task_id LEFT JOIN blocks b ON b.task_id=t.id LEFT JOIN plans p ON p.id=b.plan_id "+
            ("WHERE r.task_id=? " if task_id else "")+"ORDER BY b.start_at",(task_id,) if task_id else ())
        return [dict(r) for r in rows]

def notice(key,task_id,kind,message,at=None):
    with db.connect() as c:
        c.execute('INSERT OR IGNORE INTO learning_notices(id,task_id,kind,message,created_at) VALUES(?,?,?,?,?)',
                  (key,task_id,kind,message,at or now_iso()))

def fresh(source,at):
    if source.get('status')!='ready' or not source.get('last_success'):return False
    try:return 0 <= (at-datetime.fromisoformat(source['last_success'])).total_seconds() <= 900
    except (ValueError,TypeError):return False

def reconcile(at=None):
    at=at or db.now();source=source_status();updates=[]
    with db.connect() as c:
        # Superseded plans cannot reserve evidence; completed tasks stop follow-ups.
        c.execute("DELETE FROM learning_matches WHERE task_id IN (SELECT t.id FROM tasks t WHERE t.status<>'done' AND NOT EXISTS (SELECT 1 FROM blocks b JOIN plans p ON p.id=b.plan_id WHERE b.task_id=t.id AND p.state='confirmed'))")
        c.execute("UPDATE learning_notices SET cancelled=1 WHERE kind IN ('start','due') AND (task_id IN (SELECT id FROM tasks WHERE status='done') OR NOT EXISTS (SELECT 1 FROM blocks b JOIN plans p ON p.id=b.plan_id WHERE b.task_id=learning_notices.task_id AND p.state='confirmed'))")
        c.execute("UPDATE learning_notices SET cancelled=1 WHERE kind='due' AND task_id IN (SELECT task_id FROM learning_rules WHERE account<>?)",(source.get('account'),))
        rules=[dict(r) for r in c.execute("SELECT r.*,t.title,t.status task_status,b.start_at,b.end_at,b.id block_id "
            "FROM learning_rules r JOIN tasks t ON t.id=r.task_id JOIN blocks b ON b.task_id=t.id "
            "JOIN plans p ON p.id=b.plan_id WHERE p.state='confirmed' AND r.account=? ORDER BY b.start_at,r.created_at",
            (source.get('account'),))]
        for r in rules:
            if r['task_status']=='done':continue
            if not fresh(source,at):
                c.execute("UPDATE learning_rules SET state='unknown' WHERE task_id=?",(r['task_id'],))
                continue
            # New tasks cannot be satisfied by old history; the later boundary wins.
            since=max(r['start_at'],r['created_at'])
            until=min(at,datetime.fromisoformat(r['end_at'])+timedelta(days=1)).isoformat()
            candidates=[dict(e) for e in c.execute(
                "SELECT e.* FROM learning_events e LEFT JOIN learning_matches m ON m.event_id=e.id "
                "WHERE e.account=? AND e.kind=? AND e.occurred_at>=? AND e.occurred_at<=? "
                "AND (m.task_id IS NULL OR m.task_id=?) ORDER BY e.occurred_at,e.version DESC",
                (r['account'],r['kind'],since,until,r['task_id']))]
            eligible=[];groups=set();submitted=False
            for e in candidates:
                if r['question_id'] and e['question_id']!=r['question_id']:continue
                if e['status'] not in {'submitted','graded'}:continue
                submitted=True
                if r['criterion']=='graded' and e['status']!='graded':continue
                if r['criterion']=='revised' and e['version']<r['min_version']:continue
                # One sentence may have several recordings: count the sentence once per run.
                group=(e['group_key'],e['question_id']) if e['kind']=='listen_repeat' else e['group_key']
                if group in groups:continue
                # A version/sentence belonging to an already consumed logical attempt cannot
                # satisfy another task merely because it has a different external row ID.
                used=c.execute("SELECT 1 FROM learning_matches m JOIN learning_events x ON x.id=m.event_id "
                    "WHERE x.account=? AND x.group_key=? AND m.task_id<>?"+
                    (" AND x.version>="+str(int(e['version'])) if r['criterion']=='revised' else "")+
                    (" AND x.question_id=?" if e['kind']=='listen_repeat' else "")+" LIMIT 1",
                    (r['account'],e['group_key'],r['task_id'],e['question_id']) if e['kind']=='listen_repeat'
                    else (r['account'],e['group_key'],r['task_id'])).fetchone()
                if used:continue
                groups.add(group);eligible.append(e)
            chosen=eligible[:r['quantity']]
            c.execute('DELETE FROM learning_matches WHERE task_id=?',(r['task_id'],))
            for e in chosen:c.execute('INSERT OR IGNORE INTO learning_matches VALUES(?,?,?)',(e['id'],r['task_id'],at.isoformat()))
            complete=len(chosen)>=r['quantity']
            state='completed' if complete else 'waiting_feedback' if submitted and r['criterion']=='graded' else 'partial' if chosen else 'pending'
            c.execute('UPDATE learning_rules SET state=?,matched=? WHERE task_id=?',(state,len(chosen),r['task_id']))
            if complete:
                known=[e['minutes'] for e in chosen]
                minutes=sum(known) if all(v is not None for v in known) else None
                completed=max(e['occurred_at'] for e in chosen)
                db.save_log(r['task_id'],completed[:10],minutes,
                    outcome=f"Goomuse 已核对 {len(chosen)} 条符合标准的记录",result='已完成',
                    note='来源：'+'；'.join(e['source_url'] for e in chosen),source='Goomuse 自动同步',
                    import_key='goomuse-task:'+r['task_id'])
                c.execute("UPDATE learning_notices SET cancelled=1 WHERE task_id=? AND kind IN ('start','due')",(r['task_id'],))
                notice('complete:'+r['task_id'],r['task_id'],'completed','已根据 Goomuse 新记录确认完成：'+r['title'],at.isoformat())
                updates.append(r['task_id'])
    return updates

def queue_reminders(at=None):
    at=at or db.now();src=source_status();prefs=db.meta('learning_preferences') or {}
    if not prefs.get('enabled',True):return
    # Quiet hours affect newly generated follow-ups, not user-approved calendar alarms.
    quiet_start=int(prefs.get('quiet_start',23));quiet_end=int(prefs.get('quiet_end',8))
    quiet=(at.hour>=quiet_start or at.hour<quiet_end) if quiet_start>quiet_end else quiet_start<=at.hour<quiet_end
    if quiet:return
    with db.connect() as c:
        blocks=[dict(r) for r in c.execute("SELECT b.*,t.status FROM blocks b JOIN plans p ON p.id=b.plan_id "
            "JOIN tasks t ON t.id=b.task_id WHERE p.state='confirmed' AND t.status<>'done'")]
        for b in blocks:
            start=datetime.fromisoformat(b['start_at']);end=datetime.fromisoformat(b['end_at'])
            if start-timedelta(minutes=5)<=at<start:
                notice('start:'+b['id'],b['task_id'],'start','即将开始：'+b['title'],at.isoformat())
            if end+timedelta(minutes=10)<=at<end+timedelta(days=1) and fresh(src,at):
                rule=c.execute('SELECT state,matched,quantity FROM learning_rules WHERE task_id=? AND account=?',(b['task_id'],src.get('account'))).fetchone()
                if rule and rule['state'] not in {'completed','unknown','waiting_feedback'}:
                    notice('due:'+b['id'],b['task_id'],'due',
                           f"「{b['title']}」目前匹配到 {rule['matched']}/{rule['quantity']} 条新记录。若已完成，可告诉我核对；也可以调整安排。",at.isoformat())

def notices(unread=False):
    with db.connect() as c:
        return [dict(r) for r in c.execute('SELECT * FROM learning_notices WHERE cancelled=0'+
             (' AND read_at IS NULL' if unread else '')+' ORDER BY created_at DESC LIMIT 30')]

def mark_read(notice_id):
    with db.connect() as c:c.execute('UPDATE learning_notices SET read_at=? WHERE id=?',(now_iso(),notice_id))

def context():
    src=source_status()
    return {'connection':src,'fresh':fresh(src,db.now()),'recent_practice':recent_summary(),
            'tracking':task_rules(),'notices':notices(True)[:5],
            'coverage':db.meta('learning_coverage') or {},
            'limits':'同步记录是来源证据；未同步不代表未学习；平台分数不等于正式成绩。'}

def matching_evidence(task_id):
    with db.connect() as c:
        return [dict(r) for r in c.execute('SELECT e.* FROM learning_events e JOIN learning_matches m ON m.event_id=e.id WHERE m.task_id=?',(task_id,))]

