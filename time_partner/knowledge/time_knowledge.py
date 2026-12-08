"""Reusable retrieval service. This contract can later be exposed through MCP."""
from pathlib import Path
from time_partner.shared import time_store as db
from time_partner.agent import time_agent as agent
from time_partner.knowledge import time_rag as rag
from time_partner.shared.core import AppError

CATEGORIES=['LMI方法','英语学习','HCI与作品集','学校课业','学术资料','个人档案','其他资料']


def catalog():
    saved={v['file_id']:v['category'] for v in db.rows('file_metadata')}
    result=[]
    for f in db.rows('files'):
        if Path(f['name']).suffix.lower() not in {'.pdf','.txt','.md'}:continue
        default='LMI方法' if f['name'].startswith('LMI') else '个人档案' if f['kind']=='用户本次对话' else '其他资料'
        result.append({**f,'category':saved.get(f['id'],default),'version':f['sha256'][:12]})
    return result


def set_category(file_id,category):
    if category not in CATEGORIES or not any(f['id']==file_id for f in catalog()):raise AppError('资料分类无效。')
    with db.connect() as conn:
        conn.execute('INSERT OR REPLACE INTO file_metadata VALUES(?,?,?)',(file_id,category,db.now().isoformat()))
        db.audit(conn,'classify_document',{'file_id':file_id,'category':category})


def search_knowledge(query,category,client):
    if category not in ['全部参考资料',*CATEGORIES]:raise AppError('资料分类无效。')
    files={f['id']:f for f in catalog() if f['category']==category or (category=='全部参考资料' and f['category']!='个人档案')}
    config=rag.retrieval_config()
    hits=agent.search(query,client,config['mode']=='vector',config['top_k'],config['min_score'],file_ids=set(files))
    seen=set();result=[]
    for h in hits:
        key=''.join(h['text'].split())
        if key in seen:continue
        seen.add(key);f=files[h['file_id']]
        result.append({**h,'category':f['category'],'source_kind':f['kind'],'version':f['version'],'citation':len(result)+1})
    return {'sources':result,'retrieval':config,'category':category,'available_documents':len(files)}


def get_source_excerpt(chunk_id):
    chunks=db.rows('chunks','WHERE id=?',(chunk_id,))
    if not chunks:raise AppError('资料片段不存在或索引已更新，请重新检索。')
    chunk=chunks[0]
    # Adjacent chunks are restricted to the same file and page.
    page=db.rows('chunks','WHERE file_id=? AND location=? ORDER BY rowid',(chunk['file_id'],chunk['location']))
    index=next(i for i,c in enumerate(page) if c['id']==chunk_id)
    return page[max(0,index-1):index+2]
