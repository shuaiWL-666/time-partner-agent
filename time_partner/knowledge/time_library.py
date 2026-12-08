"""RAG workspace: inspect original files, chunks, active parameters and retrieval."""
import json
from pathlib import Path
import pandas as pd
import streamlit as st

from time_partner.shared.core import corpus_id
from time_partner.shared import time_store as db
from time_partner.agent import time_agent as agent
from time_partner.knowledge import time_rag as rag
from time_partner.knowledge import time_knowledge as knowledge


def sources(hits):
    if not hits:
        st.info('没有命中符合条件的资料。可检查问题、阈值或资料内容。')
    for h in hits:
        mode='余弦相似度' if h.get('retrieval_mode')=='vector' else '文本相关度'
        with st.expander(f"[{h['citation']}] {h['source']} · {h['location']} · {mode} {h.get('score',0):.3f}"):
            st.caption(f"{len(h['text'])} 字符 · 片段 {h['id']}")
            st.text(h['text'])
            if h['url']:st.link_button('查看原始出处',h['url'])


def trace_info(hits,config):
    state=rag.index_status()
    return {'mode':config['mode'],'top_k':config['top_k'],'min_score':config['min_score'] if config['mode']=='vector' else None,
            'embedding_model':agent.EMBED_MODEL if config['mode']=='vector' else None,
            'chunk_config':rag.chunk_config(),'corpus':state['corpus'],'index_built_at':state['built_at'],
            'hit_count':len(hits),'context_characters':sum(len(h['text']) for h in hits),'created':db.now().isoformat()}


def show_trace(trace,hits):
    st.caption(f"{'语义向量检索' if trace['mode']=='vector' else '文本检索'} · 最多 {trace['top_k']} 块 · 本次命中 {len(hits)} 块 · 检索片段共 {sum(len(h['text']) for h in hits)} 字符")
    sources(hits)
    with st.expander('查看本次 RAG 参数与版本'):
        st.json(trace)


def chunk_table(chunks):
    st.dataframe([{'片段':i+1,'文件':c['source'],'位置':c['location'],'字符':len(c['text']),'开头':c['text'][:70]} for i,c in enumerate(chunks)],hide_index=True,width='stretch')
    if chunks:
        i=st.selectbox('查看一块完整内容',range(len(chunks)),format_func=lambda i:f"{i+1} · {chunks[i]['source']} · {chunks[i]['location']}",key='ta_chunk_pick')
        st.text(chunks[i]['text'])
        detail=chunks[i].get('detail')
        if detail:st.caption(f"页内位置 {detail['start']}–{detail['end']} · {detail['characters']} 字符 · 按字符计量，不是 token")


def library(local,get_client=None):
    state=rag.index_status();config=rag.chunk_config();files=db.rows('files')
    a,b,c=st.columns(3)
    a.metric('参考资料',len([f for f in files if Path(f['name']).suffix.lower() in {'.pdf','.txt','.md'}]))
    b.metric('文本切块',state['chunks']);c.metric('向量索引','可检索' if state['ready'] else '待更新')
    st.markdown('<div class="rag-flow"><span>上传原文件</span><b>→</b><span>切成片段</span><b>→</b><span>向量入库</span><b>→</b><span>按问题检索</span><b>→</b><span>模型回答＋来源</span></div>',unsafe_allow_html=True)
    section=st.radio('资料库操作',['资料与切块','检索实验','数据导入导出'],horizontal=True,key='ta_library_view',label_visibility='collapsed')
    if section=='检索实验':
        experiment(local);return
    if section=='数据导入导出':
        data_tools()
        if get_client:
            from time_partner.agent.time_evaluation import render as evaluation
            evaluation(get_client,local)
        return
    with st.expander('上传新资料',expanded=not files):
        upload=st.file_uploader('选择 PDF、TXT 或 Markdown',type=['pdf','txt','md'],accept_multiple_files=True,key='ta_doc_upload')
        category=st.selectbox('资料分类',knowledge.CATEGORIES,key='ta_upload_category',index=6)
        st.caption('扫描件先在「文档识别」转为文字并核对。完整 LMI 教材可在这里补充，目前使用公开纲要、官方文章和核查摘要。')
        if st.button('保存文件并切块',disabled=not upload):
            for f in upload:
                result=db.import_document(f.name,f.getvalue())
                knowledge.set_category(result['id'],category)
                st.success(f"{f.name}：{'已存在' if result['duplicate'] else '已保存'}，{result['chunks']} 块。")
            st.rerun()
    st.markdown('**当前切块**')
    st.caption(f"{'段落 / 句子优先' if config['strategy']=='paragraph' else '固定长度'} · 每块上限 {config['size']} 字符 · 相邻重叠 {config['overlap']} 字符 · PDF 不跨页 · 保留来源与页码")
    with st.expander('查看文件和切块内容'):
        docs=[f for f in files if Path(f['name']).suffix.lower() in {'.pdf','.txt','.md'}]
        if docs:
            fid=st.selectbox('选择资料',[f['id'] for f in docs],format_func=lambda k:next(f['name'] for f in docs if f['id']==k),key='ta_inspect_file')
            f=next(f for f in docs if f['id']==fid)
            st.caption(f['kind'])
            classified=next(v for v in knowledge.catalog() if v['id']==fid)
            category=st.selectbox('所属资料集',knowledge.CATEGORIES,index=knowledge.CATEGORIES.index(classified['category']),key='ta_file_category_'+fid)
            if st.button('保存资料分类',key='ta_classify_'+fid):knowledge.set_category(fid,category);st.rerun()
            st.caption('内容版本：'+classified['version']+' · 修改原文后作为新版本导入，原文件保留。')
            with db.connect() as conn:
                details={r['chunk_id']:json.loads(r['body']) for r in conn.execute('SELECT * FROM chunk_details')}
            chunks=[{**c,'detail':details.get(c['id'])} for c in db.rows('chunks','WHERE file_id=?',(fid,))]
            chunk_table(chunks)
            st.download_button('下载保存的原文件',Path(f['path']).read_bytes(),f['name'])
            if f['url']:st.link_button('原始出处',f['url'])
            st.caption('文件校验 SHA-256：'+f['sha256'])
    with st.expander('调整切块参数'):
        st.caption('先预览，再应用。原文件、旧索引版本和已保存复盘均保留。修改后需要重建向量索引。')
        strategy=st.selectbox('切块方式',['paragraph','fixed'],index=['paragraph','fixed'].index(config['strategy']),format_func=lambda x:{'paragraph':'段落 / 句子优先','fixed':'固定字符长度'}[x],key='ta_chunk_strategy')
        x,y=st.columns(2)
        size=x.number_input('每块上限（字符）',min_value=200,max_value=4000,value=config['size'],step=20,key='ta_chunk_size')
        overlap=y.number_input('重叠（字符）',min_value=0,max_value=1900,value=config['overlap'],step=10,key='ta_chunk_overlap')
        proposed={'size':size,'overlap':overlap,'strategy':strategy}
        st.caption('段落优先会在接近上限时寻找段落或句子边界；过长段落仍按长度切开。重叠用于保留边界上下文，并不保证语义完整。')
        if st.button('预览新的切块',key='ta_preview_chunks'):
            rag.validate_config(proposed)
            st.session_state.ta_chunk_preview={'config':proposed,'chunks':rag.preview_existing(proposed),'corpus':corpus_id(db.rows('chunks')),'files':db.rows('files')}
        preview=st.session_state.get('ta_chunk_preview')
        if preview and preview['config']==proposed:
            st.write(f"当前 {state['chunks']} 块 → 预览 {len(preview['chunks'])} 块")
            st.dataframe([{'文件':c['source'],'位置':c['location'],'字符':len(c['text']),'内容':c['text']} for c in preview['chunks']],hide_index=True,width='stretch')
            if st.button('应用这些切块',key='ta_apply_chunks'):
                rag.apply_chunks(preview['chunks'],proposed,preview['corpus'],preview['files'])
                st.session_state.pop('ta_chunk_preview',None);st.rerun()
    with st.container(border=True):
        st.markdown('**向量索引**')
        st.caption(f"模型 {agent.EMBED_MODEL} · SQLite 保存向量 · 余弦相似度检索")
        if state['ready']:st.success(f"{state['vectors']} 个向量与当前切块一致。")
        else:st.warning('当前资料尚未完成向量建库。语义检索会暂停，防止使用过期内容。')
        if st.button('建立 / 更新向量索引',disabled=not state['chunks'],type='primary' if not state['ready'] else 'secondary'):
            with st.spinner('正在本机生成向量并保存……'):agent.build_index(local)
            st.rerun()
        st.caption('这是本机生成的真实向量，不训练聊天模型。')


def experiment(local):
    config=rag.retrieval_config()
    st.markdown('**调试检索，不调用聊天模型**')
    with st.form('ta_retrieval_settings'):
        mode=st.selectbox('检索方式',['vector','text'],index=['vector','text'].index(config['mode']),format_func=lambda x:'语义向量检索' if x=='vector' else '文本关键词检索')
        x,y=st.columns(2)
        top=x.number_input('返回片段数 Top K',min_value=1,max_value=8,value=config['top_k'])
        threshold=y.number_input('最低余弦相似度',min_value=0.0,max_value=1.0,value=float(config['min_score']),step=.05)
        st.caption('阈值只作用于向量检索；这是可调的实验参数，相似度不是正确率。文本检索分数不能与它直接比较。保存后也作用于复盘对话。')
        if st.form_submit_button('保存检索设置'):
            rag.save_retrieval({'mode':mode,'top_k':top,'min_score':threshold});st.rerun()
    question=st.text_area('用一个真实问题试检索',key='ta_probe_question',placeholder='例如：LMI 怎样用书面目标和反馈安排学习？')
    category=st.selectbox('检索资料集',['全部参考资料',*knowledge.CATEGORIES],key='ta_probe_category')
    if st.button('检索并查看命中片段',disabled=not question,type='primary'):
        hits=knowledge.search_knowledge(question,category,local)['sources']
        st.session_state.ta_probe=(trace_info(hits,config),hits,question)
    if st.session_state.get('ta_probe'):
        trace,hits,q=st.session_state.ta_probe
        st.write('上次检索：'+q);show_trace(trace,hits)


def data_tools():
    with st.expander('前台对话与自动记录'):
        st.dataframe(db.rows('activity_entries','ORDER BY created DESC'),hide_index=True,width='stretch')
        statuses={r['fact_id']:r for r in db.rows('conversation_fact_status')}
        facts=[{**r,'状态':statuses.get(r['id'],{}).get('status','有效'),'说明':statuses.get(r['id'],{}).get('reason','')} for r in db.rows('conversation_facts','ORDER BY created DESC')]
        st.dataframe(facts,hide_index=True,width='stretch')
        with st.expander('查看原始对话'):
            for m in db.rows('conversation_messages','ORDER BY rowid'):
                st.markdown(('**我**' if m['role']=='user' else '**Agent**')+' · '+m['created'][:16])
                st.write(m['content'])
    st.caption('执行数据进入任务和记录表；参考资料进入 RAG 资料库。')
    with st.expander('批量导入任务 / 执行记录 CSV',expanded=True):
        kind=st.radio('CSV 类型',['tasks','logs'],format_func=lambda k:{'tasks':'任务','logs':'实际执行记录'}[k],horizontal=True)
        header={'tasks':'goal_id,title,outcome,estimate,priority,deadline\n','logs':'task_id,day,minutes,outcome,result,note\n'}[kind]
        st.download_button('下载空白 CSV 模板',header.encode('utf-8-sig'),kind+'-template.csv','text/csv')
        st.caption('estimate / minutes 单位为分钟；实际未知留空。priority 为 1 / 2 / 3；result 为 进行中 / 已完成 / 受阻。')
        with st.expander('查看目标和任务 ID'):
            st.dataframe([{'目标 ID':g['id'],'名称':g['title']} for g in db.rows('goals')],hide_index=True)
            st.dataframe([{'任务 ID':t['id'],'名称':t['title']} for t in db.rows('tasks')],hide_index=True)
        csvfile=st.file_uploader('选择 CSV',type=['csv'],key='ta_csv_upload')
        if csvfile:
            st.dataframe(db.parse_csv(csvfile.getvalue(),kind),hide_index=True,width='stretch')
            if st.button('确认导入以上数据'):st.success(f"已导入 {db.import_csv(csvfile.name,csvfile.getvalue(),kind)} 条。")
    with st.expander('下载备份'):
        st.download_button('下载 SQLite 数据库备份',db.export_database(),'time-agent-backup.sqlite3','application/octet-stream')
        export={name:db.rows(name) for name in ['goals','tasks','plans','blocks','logs','days','measures','files','reviews','activity_entries','conversations','conversation_messages','conversation_facts','conversation_fact_status']}
        st.download_button('导出目标、计划与记录 JSON',json.dumps(export,ensure_ascii=False,indent=2),'time-agent-data.json','application/json')
        st.caption('备份包含个人资料，请按个人文件保存。')
