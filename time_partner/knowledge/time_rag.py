"""Inspectable character chunking and versioned local RAG configuration."""
import hashlib
import json
from pathlib import Path
import re

from time_partner.shared.core import AppError, corpus_id, load_pages
from time_partner.shared import time_store as db

LEGACY = {'size':720,'overlap':120,'strategy':'fixed'}
RETRIEVAL = {'mode':'vector','top_k':4,'min_score':0.35}


def chunk_config():
    return db.meta('chunk_config') or dict(LEGACY)


def validate_config(config):
    try:
        size=int(config['size']);overlap=int(config['overlap']);strategy=config['strategy']
        if not 200<=size<=4000 or not 0<=overlap<size/2 or strategy not in {'fixed','paragraph'}:raise ValueError
    except (TypeError,KeyError,ValueError):
        raise AppError('每块需为 200–4000 字符；重叠需小于块长的一半。') from None
    return {'size':size,'overlap':overlap,'strategy':strategy}


def retrieval_config():
    return {**RETRIEVAL,**(db.meta('retrieval_config') or {})}


def save_retrieval(config):
    try:
        top=int(config['top_k']);score=float(config['min_score'])
        if config['mode'] not in {'vector','text'} or not 1<=top<=8 or not 0<=score<=1:raise ValueError
    except (TypeError,KeyError,ValueError):raise AppError('检索参数无效。') from None
    value={'mode':config['mode'],'top_k':top,'min_score':score}
    db.meta('retrieval_config',value)
    return value


def document_chunks(name,data,config=None):
    config=validate_config(config or chunk_config())
    digest=hashlib.sha256(data).hexdigest();file_id=digest[:24]
    revision=hashlib.sha256(json.dumps(config,sort_keys=True).encode()).hexdigest()[:10]
    result=[]
    for location,raw in load_pages(name,data):
        text=raw.strip();start=0
        while start<len(text):
            end=min(start+config['size'],len(text))
            if config['strategy']=='paragraph' and end<len(text):
                low=start+max(config['overlap']+1,int(config['size']*.6))
                boundaries=[start+m.end() for m in re.finditer(r'\n\s*\n|\n|(?<=[。！？])|(?<=[.!?])\s+',text[start:end])]
                choices=[x for x in boundaries if x>=low]
                if choices:end=choices[-1]
            piece=text[start:end]
            if piece.strip():
                result.append({'id':f'{file_id}-{revision}-{len(result)}','file_id':file_id,'source':Path(name).name,
                    'location':location,'text':piece,'url':'','detail':{'ordinal':len(result)+1,'start':start,'end':end,
                    'characters':len(piece),'config':config,'offset_unit':'页内去除首尾空白后的字符位置'}})
            if end==len(text):break
            start=end-config['overlap']
    return result


def index_status():
    chunks=db.rows('chunks');vectors=db.rows('vectors')
    current=corpus_id(chunks)
    ready=bool(chunks) and db.meta('index_corpus')==current and {c['id'] for c in chunks}=={v['chunk_id'] for v in vectors}
    return {'ready':ready,'chunks':len(chunks),'vectors':len(vectors),'corpus':current,'built_at':db.meta('index_built_at')}


def preview_existing(config):
    chunks=[]
    for f in db.rows('files'):
        if Path(f['name']).suffix.lower() not in {'.pdf','.txt','.md'}:continue
        raw=Path(f['path']).read_bytes()
        if hashlib.sha256(raw).hexdigest()!=f['sha256']:raise AppError('原文件校验不一致，停止重建：'+f['name'])
        chunks.extend([{**c,'url':f['url']} for c in document_chunks(f['name'],raw,config)])
    if not chunks:raise AppError('请先上传有文字的参考资料。')
    return chunks


def apply_chunks(chunks,config,old_corpus,old_files=None):
    """Replace derived data in one transaction; retain full previous index for rollback."""
    config=validate_config(config)
    with db.connect() as conn:
        if corpus_id(db.rows('chunks'))!=old_corpus or (old_files is not None and db.rows('files')!=old_files):
            raise AppError('资料在预览后发生变化，请重新预览。')
        previous={'config':chunk_config(),'chunks':db.rows('chunks'),'vectors':db.rows('vectors'),
                  'details':[dict(r) for r in conn.execute('SELECT * FROM chunk_details')],
                  'index_corpus':db.meta('index_corpus')}
        conn.execute('INSERT INTO index_versions VALUES(?,?,?)',(db.uid(),json.dumps(previous,ensure_ascii=False),db.now().isoformat()))
        conn.execute('DELETE FROM chunk_details');conn.execute('DELETE FROM vectors');conn.execute('DELETE FROM chunks')
        for c in chunks:
            conn.execute('INSERT INTO chunks VALUES(?,?,?,?,?,?)',tuple(c[k] for k in ['id','file_id','source','location','text','url']))
            conn.execute('INSERT INTO chunk_details VALUES(?,?)',(c['id'],json.dumps(c['detail'],ensure_ascii=False)))
        db.meta('chunk_config',config)
        db.audit(conn,'rechunk_documents',{'config':config,'chunks':len(chunks),'previous_corpus':old_corpus})
    return len(chunks)
