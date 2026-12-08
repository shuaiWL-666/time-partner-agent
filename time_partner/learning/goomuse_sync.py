"""Read-only Goomuse adapter. Credentials/cookies stay in worker memory only."""
from datetime import datetime,timezone
import json
import re
import time
from urllib.parse import urlparse
import httpx
from time_partner.shared.core import AppError
from time_partner.shared import time_store as db

KINDS = {'email':'邮件写作','academic_discussion':'学术讨论','listen_repeat':'听后复述',
         'exam_listening':'听力模考','exam_reading':'阅读模考'}
ORIGINS = {'goomuse.com','login.goomuse.com','mock.goomuse.com'}
class AuthenticationRequired(AppError): pass
class SourceChanged(AppError): pass

def mock_stamp(value):
    # This endpoint returns naive UTC. Verified against the rendered +08:00 page.
    if not value:return None
    try:
        value=datetime.fromisoformat(str(value).replace('Z','+00:00'))
        return (value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value).astimezone(db.TZ).isoformat()
    except (ValueError,TypeError):return None

def exam_records(attempt,payload,account):
    report=json_object((payload.get('report') or {}).get('report_json'))
    if report.get('user')!=account or report.get('attemptId')!=attempt.get('id'):
        raise SourceChanged('模考报告的账号或编号不一致，未导入。')
    end=mock_stamp(report.get('finishedAt'));start=mock_stamp(report.get('startedAt'))
    if not end or not start:raise SourceChanged('模考完成时间缺失，未猜测。')
    seconds=(datetime.fromisoformat(end)-datetime.fromisoformat(start)).total_seconds()
    if not 0<=seconds<=86400:raise SourceChanged('模考用时超出有效范围。')
    sections=report.get('sections')
    if not isinstance(sections,list):raise SourceChanged('模考科目结构变化。')
    records=[]
    for section in sections:
        name=section.get('section')
        if name not in {'reading','listening'} or section.get('status')!='done':continue
        key=str(attempt['id'])+':'+name
        wrong=[item for item in report.get('items',[]) if item.get('section')==name
               and numeric(item.get('earned')) is not None and numeric(item.get('points')) is not None
               and numeric(item['earned'])<numeric(item['points'])]
        content='\n'.join(json.dumps(item,ensure_ascii=False) for item in wrong)
        records.append(dict(external_id='exam:'+key,group_key='exam:'+key,kind='exam_'+name,
            question_id=str(report.get('testId') or ''),title=str(report.get('title') or report.get('testId'))+' · '+KINDS['exam_'+name],
            status='graded',occurred_at=end,updated_at=end,
            minutes=round(seconds/60,4) if len(report.get('scope') or [])==1 else None,
            score=numeric(section.get('score')),score_max=6,version=1,
            source_url='https://mock.goomuse.com/review/'+str(attempt['id']),content=content,
            detail={'raw_score':section.get('raw'),'raw_total':section.get('max'),'wrong_items':wrong,
                    'attempt_duration_seconds':seconds,'scope':report.get('scope'),'started_at':start,'finished_at':end,
                    'score_source':'Goomuse 教学换算 / '+str(report.get('answerSource') or '平台评分')+'；非正式考试成绩',
                    'time_note':'单科模考才计入该科用时；多科整场用时不分摊到各科'}))
    return records

def stamp(value):
    if value is None or value == '': return None
    try:
        if isinstance(value,(int,float)):
            return datetime.fromtimestamp(value / 1000 if value > 1e11 else value,db.TZ).isoformat()
        parsed=datetime.fromisoformat(str(value).replace('Z','+00:00'))
        return (parsed.replace(tzinfo=db.TZ) if parsed.tzinfo is None else parsed.astimezone(db.TZ)).isoformat()
    except (ValueError,TypeError,OverflowError,OSError): return None

def numeric(value):
    try:
        number=float(value)
        return number if number==number and abs(number)!=float('inf') else None
    except (ValueError,TypeError): return None

def json_object(value):
    if isinstance(value,dict): return value
    try:
        result=json.loads(value or '{}')
        return result if isinstance(result,dict) else {}
    except (ValueError,TypeError): return {}

def writing_records(payload):
    items=payload.get('essays') if isinstance(payload,dict) else None
    if not isinstance(items,list): raise SourceChanged('写作接口格式变化，未覆盖已有记录。')
    parents={str(x.get('id')):str(x['parent_id']) for x in items if x.get('parent_id')}
    records=[]
    for item in items:
        if 'id' not in item or 'status' not in item: raise SourceChanged('写作记录缺少编号或状态。')
        kind=item.get('task_type')
        # Legacy essay 923 is labeled ad-006 on the site with an empty type.
        if not kind and str(item.get('qid') or '').startswith('ad-'):kind='ad'
        if kind not in {'email','ad'}: continue
        key=str(item['id']); ancestor=key; seen=set()
        while ancestor in parents and ancestor not in seen:
            seen.add(ancestor);ancestor=parents[ancestor]
        submitted=stamp(item.get('submitted_at'))
        graded=stamp(item.get('graded_at'))
        score=next((numeric(item.get(k)) for k in ['score_fine','score','official_score','ai_score'] if numeric(item.get(k)) is not None),None)
        status='draft' if item['status']=='draft' else ('graded' if score is not None or graded else 'submitted' if submitted else 'unknown')
        records.append(dict(external_id='writing:'+key,group_key='writing:'+ancestor,
            kind='email' if kind=='email' else 'academic_discussion',
            question_id=str(item.get('qid') or ''),title=str(item.get('title') or item.get('qid') or '写作'),
            status=status,occurred_at=submitted,updated_at=stamp(item.get('updated_at')),
            minutes=None,score=score,score_max=6 if score is not None else None,
            version=int(item.get('version') or 1),
            source_url='https://goomuse.com/toefl/writing/writing_lab.html?type='+kind+'#e='+key,
            content=str(item.get('preview') or ''),
            detail={'word_count':item.get('word_count'),'submitted_at':submitted,'graded_at':graded,
                    'excerpt_only':True,'score_source':'Goomuse 平台显示，非 ETS 正式成绩'}))
    return records

def speaking_records(payload):
    items=payload.get('recordings') if isinstance(payload,dict) else None
    if not isinstance(items,list): raise SourceChanged('口语接口格式变化，未覆盖已有记录。')
    records=[]
    for item in items:
        if 'id' not in item or 'created_at' not in item: raise SourceChanged('口语记录缺少编号或时间。')
        if item.get('module')!='lr': continue
        meta=json_object(item.get('chunk_meta'));rubric=json_object(item.get('rubric'))
        run=str(meta.get('lri_run') or item['id']);qid=str(item.get('item_id') or '')
        code=qid.rsplit('_s',1)[0];score=numeric(rubric.get('score'))
        records.append(dict(external_id='speaking:'+str(item['id']),group_key='speaking:'+run,
            kind='listen_repeat',question_id=qid,title=code+' · '+qid,
            status='graded' if score is not None else 'submitted',
            occurred_at=stamp(item['created_at']),updated_at=stamp(item.get('graded_at') or item.get('whisper_done_at') or item['created_at']),
            minutes=None,score=score,score_max=5 if score is not None else None,
            version=int(meta.get('tries') or 1),
            source_url='https://goomuse.com/toefl/lr-interactive-next?code='+code+'&fb=1&run='+run,
            content='原句：'+str(item.get('original_text') or '')+'\n转写：'+str(item.get('whisper_transcript') or '')+'\n反馈：'+str(rubric.get('why') or ''),
            detail={'recording_id':item['id'],'run':run,'original':item.get('original_text'),
                    'transcript':item.get('whisper_transcript'),'rubric':rubric,
                    'teacher_note':item.get('teacher_note'),'score_source':'Goomuse 单句 0–5，非科目成绩',
                    'timing_note':'录音长度不等于练习用时；转写不等于发音诊断'}))
    return records

class GoomuseClient:
    def __init__(self,client=None):
        self.http=client or httpx.Client(timeout=25,follow_redirects=True)
        self.account=None
        self.writing_cache={}
        self.coverage={}
    def close(self): self.http.close()
    def request(self,url):
        if urlparse(url).hostname not in ORIGINS: raise AppError('数据来源域名不允许。')
        try:
            r=self.http.get(url)
            if r.status_code in {401,403} or urlparse(str(r.url)).hostname=='login.goomuse.com':
                raise AuthenticationRequired('Goomuse 登录已失效，请重新连接；完成状态暂时未知。')
            if r.status_code==429: raise AppError('Goomuse 请求过于频繁，稍后自动重试。')
            if r.status_code!=200: raise AppError('Goomuse 暂时无法读取，已保留上次记录。')
            return r
        except httpx.HTTPError: raise AppError('Goomuse 网络连接失败，已保留上次记录。') from None
    def get_json(self,url):
        r=self.request(url)
        try: return r.json()
        except ValueError: raise SourceChanged('Goomuse 返回了非数据页面，请重新连接。') from None
    def login(self,username,password):
        try:
            self.http.get('https://login.goomuse.com/toefl/login?next=/')
            r=self.http.post('https://login.goomuse.com/toefl/api/login',
                json={'username':username.strip(),'password':password},
                headers={'Origin':'https://login.goomuse.com','Referer':'https://login.goomuse.com/toefl/login?next=/'})
            if r.status_code!=200 or not r.json().get('ok'):
                raise AuthenticationRequired('Goomuse 未接受此用户名或密码，请核对后重新连接。')
            self.account=str(r.json().get('username') or username.strip())
            self.verify()
        except httpx.HTTPError: raise AppError('连接 Goomuse 失败，请稍后重试。') from None
        except ValueError: raise AuthenticationRequired('网站登录响应无效，请重试。') from None
        return self.account
    def verify(self):
        me=self.get_json('https://goomuse.com/toefl/api/me')
        if not isinstance(me,dict):raise AuthenticationRequired('登录账号响应无效。')
        who=me.get('username') or (me.get('user') or {}).get('username')
        if not who or (self.account and who!=self.account): raise AuthenticationRequired('登录账号核对失败。')
        self.account=who
        return who
    def resume(self,session):
        # Authorized browser session transfer to the same user's local worker.
        # Never persist cookie values or include them in error messages.
        if not isinstance(session,list) or not 1<=len(session)<=8:
            raise AuthenticationRequired('临时会话格式无效。')
        accepted=0
        for cookie in session:
            if (not isinstance(cookie,dict) or cookie.get('name') not in {'tf_session','toefl_session'}
                    or cookie.get('domain') not in {'.goomuse.com','goomuse.com'}
                    or not isinstance(cookie.get('value'),str) or not cookie['value']):
                raise AuthenticationRequired('临时会话来源或字段无效。')
            self.http.cookies.set(cookie['name'],cookie['value'],domain=cookie['domain'],path='/')
            accepted+=1
        if not accepted:raise AuthenticationRequired('没有可用的临时登录会话。')
        return self.verify()
    def collect(self):
        self.verify()
        records=writing_records(self.get_json('https://goomuse.com/toefl/writing/api/essays/mine'))
        self.coverage={'writing_records':len(records),'notes':['网站内部读取接口可能变化；仅覆盖已接入题型。']}
        for i,record in enumerate(records):
            key=record['external_id'].split(':',1)[1]
            if not key.isdigit():raise SourceChanged('写作编号格式变化。')
            signature=json.dumps(record,ensure_ascii=False,sort_keys=True)
            cached=self.writing_cache.get(key)
            if cached and cached[0]==signature and time.monotonic()-cached[1]<3600:
                records[i]=cached[2];continue
            payload=self.get_json('https://goomuse.com/toefl/writing/api/essays/get?id='+key)
            essay=payload.get('essay') if isinstance(payload,dict) else None
            if not isinstance(essay,dict) or str(essay.get('id'))!=key or essay.get('username')!=self.account:
                raise SourceChanged('写作全文编号或账号核对失败，未导入。')
            record['content']='原文：'+str(essay.get('content') or '')+'\n批改：'+str(essay.get('feedback') or '')
            record['detail']={**record['detail'],'excerpt_only':False,'prompt':essay.get('prompt'),
                'feedback':essay.get('feedback'),'annotations':essay.get('annotations'),'ai_feedback':essay.get('ai_feedback')}
            self.writing_cache[key]=(signature,time.monotonic(),record)
        oral=speaking_records(self.get_json('https://goomuse.com/toefl/api/my/recordings?module=lr'))
        self.coverage['speaking_records']=len(oral)
        self.coverage['notes'].append('口语接口本次返回 '+str(len(oral))+' 条；未验证更早历史是否完整。')
        records+=oral
        payload=self.get_json('https://mock.goomuse.com/api/my-exams')
        attempts=payload.get('attempts') if isinstance(payload,dict) else None
        if not isinstance(attempts,list):raise SourceChanged('模考列表格式变化。')
        listings=[a for a in attempts if a.get('status')=='completed' and a.get('hasReport')]
        self.coverage['exam_completed_attempts']=len(listings)
        if len(listings)>100: raise SourceChanged('模考超过当前单次同步上限，需要补充分页后继续。')
        for attempt in listings:
            key=str(attempt.get('id') or '')
            if attempt.get('user')!=self.account or not re.fullmatch(r'[A-Za-z0-9_-]+',key):
                raise SourceChanged('模考来源编号或账号无效。')
            payload=self.get_json('https://mock.goomuse.com/api/toefl/attempts/'+key+'/report')
            records+=exam_records(attempt,payload,self.account)
        return records

