"""Conversation-first intake: exact user quotes become facts; tools own durable effects."""
from datetime import date,timedelta
import json
import re

from time_partner.shared.core import AppError,public_error
from time_partner.shared import time_store as db
from time_partner.agent import time_agent as agent
from time_partner.knowledge import time_rag as rag

def dump(x):return json.dumps(x,ensure_ascii=False)


def current_conversation():
    db.initialize()
    with db.connect() as conn:
        cid=db.meta('active_conversation')
        if cid and conn.execute('SELECT 1 FROM conversations WHERE id=?',(cid,)).fetchone():return cid
        cid=db.uid();stamp=db.now().isoformat()
        conn.execute('INSERT INTO conversations VALUES(?,?,?,?)',(cid,dump({'goals':{}}),stamp,stamp))
        db.meta('active_conversation',cid)
        text='我们就在这里聊，一步步把目标变成能执行的行动。你已经提到托福、HCI 申请与作品集、学术积累和学校课业，我会接着这些信息问，不用重新填表。\n\n这周你最希望先推进哪件事？'
        message(conn,cid,'assistant',text,{'kind':'welcome'})
    return cid


def message(conn,cid,role,text,body=None,mid=None):
    mid=mid or db.uid()
    conn.execute('INSERT INTO conversation_messages VALUES(?,?,?,?,?,?)',(mid,cid,role,text,dump(body or {}),db.now().isoformat()))
    return mid


def history(cid):return db.rows('conversation_messages','WHERE conversation_id=? ORDER BY rowid',(cid,))


def state_for(cid):
    with db.connect() as conn:return json.loads(conn.execute('SELECT state FROM conversations WHERE id=?',(cid,)).fetchone()[0])


def cn_number(s):
    try:return float(s)
    except ValueError:pass
    s=s.replace('两','二').replace('一百','百')
    digits={'零':0,'一':1,'二':2,'三':3,'四':4,'五':5,'六':6,'七':7,'八':8,'九':9}
    if s in digits:return digits[s]
    if s=='百':return 100
    if '百' in s:
        a,b=s.split('百',1);return (digits.get(a,1))*100+(cn_number(b.lstrip('零')) if b.lstrip('零') else 0)
    if '十' in s:
        a,b=s.split('十',1);return digits.get(a,1)*10+digits.get(b,0)
    raise ValueError


def duration(text):
    values=[]
    for m in re.finditer(r'([0-9]+(?:\.[0-9]+)?|[零一二两三四五六七八九十百]+)\s*(个?半小时|小时|分钟|分(?!钟|数))',text):
        try:
            n=cn_number(m[1]);values.append(n*60+30 if '半' in m[2] else n*60 if '小时' in m[2] else n)
        except ValueError:pass
    if not values and '半小时' in text:values=[30]
    return values[0] if len(values)==1 else None


def day_value(text,anchor=None):
    today=anchor or db.now().date();matches=[]
    for m in re.finditer(r'(?<![\d:])(?:(20\d{2})[-/年])?(\d{1,2})[-/月](\d{1,2})(?:日|号)?(?![\d:])',text):
        try:matches.append(date(int(m[1] or today.year),int(m[2]),int(m[3])))
        except ValueError:raise AppError('这个日期不存在，请再说一下日期。') from None
    for word,delta in [('今天',0),('刚才',0),('刚刚',0),('昨天',-1),('前天',-2),('明天',1),('后天',2)]:
        if word in text:matches.append(today+timedelta(days=delta))
    m=re.search(r'(本周|这周|下周|星期|周)([一二三四五六日天])',text)
    if m:
        weekday='一二三四五六日'.index(m[2].replace('天','日'))
        monday=today-timedelta(days=today.weekday())
        d=monday+timedelta(days=weekday+(7 if m[1]=='下周' else 0))
        if m[1] in {'星期','周'} and d<today:d+=timedelta(days=7)
        matches.append(d)
    unique=set(matches)
    return next(iter(unique)).isoformat() if len(unique)==1 else None


def windows_value(text):
    converted=text.replace('：',':').replace('～','-').replace('—','-').replace('–','-').replace('至','-').replace('到','-')
    converted=re.sub(r'[一二两三四五六七八九十]+(?=点)',lambda m:str(int(cn_number(m[0]))),converted)
    ranges=[]
    pattern=r'(\d{1,2})(?:[:点](\d{1,2}|半)?)\s*-\s*(\d{1,2})(?:[:点](\d{1,2}|半)?)'
    for m in re.finditer(pattern,converted):
        h1,h2=int(m[1]),int(m[3]);m1=30 if m[2]=='半' else int(m[2] or 0);m2=30 if m[4]=='半' else int(m[4] or 0)
        prefix=converted[max(0,m.start()-6):m.start()]
        if any(w in prefix for w in ['下午','晚上','傍晚']):
            if h1<12:h1+=12
            if h2<12:h2+=12
        if max(h1,h2)>23 or max(m1,m2)>59:raise AppError('时段格式需要再核对，例如明天 14:00–16:00。')
        ranges.append(f'{h1:02}:{m1:02}-{h2:02}:{m2:02}')
    return ','.join(ranges) if ranges else None


def handle(text,client,embed,cid=None,request_id=None):
    cid=cid or current_conversation();mid=request_id or db.uid();text=text.strip()
    if not text or len(text)>6000:raise AppError('请发一条 1–6000 字符的消息。')
    with db.connect() as conn:
        existing=conn.execute('SELECT 1 FROM conversation_messages WHERE id=?',(mid,)).fetchone()
        if existing:return history(cid)[-1]
        state=state_for(cid)
        if state.get('inflight'):raise AppError('上一条消息还在处理中，请稍候。')
        state['inflight']=mid
        conn.execute('UPDATE conversations SET state=?,updated=? WHERE id=?',(dump(state),db.now().isoformat(),cid))
        from time_partner.planner.time_calendar import selected_context
        selection={'calendar_selection':selected_context(cid)}
        if db.meta('workspace_view:'+cid)=='心得卡':
            from time_partner.journal import time_reflections
            selection={'reflection_selection':time_reflections.get(db.meta('reflection_selection:'+cid))}
        message(conn,cid,'user',text,body=selection,mid=mid)
    try:
        answer,body=process(cid,state,text,mid,client,embed)
    except Exception as error:
        state=state_for(cid)  # Failed transactions must not leak draft state.
        completed=state.pop('_completed_cards',[])
        answer=public_error(error)+'\n\n原消息已保留。'+('已执行的操作见下方回执，其余尚未完成。' if completed else '本轮尚未完成更新。')
        body={'kind':'error','cards':completed,'tool_trace':state.pop('_tool_trace',[]),'tool_errors':state.pop('_tool_errors',[])}
    state.pop('inflight',None)
    with db.connect() as conn:
        conn.execute('UPDATE conversations SET state=?,updated=? WHERE id=?',(dump(state),db.now().isoformat(),cid))
        message(conn,cid,'assistant',answer,body)
    return history(cid)[-1]


def process(cid,state,text,mid,client,embed):
    from time_partner.agent.time_conversation import process as converse
    return converse(cid,state,text,mid,client,embed)
