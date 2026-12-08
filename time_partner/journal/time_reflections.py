"""Daily reflection cards backed by the same personal SQLite database."""
from datetime import date,timedelta
from html import escape
import streamlit as st
from time_partner.shared import time_store as db
from time_partner.shared.core import AppError

CATEGORIES=['综合','英语','作品集','学校','日常','其他事务']
COLORS={'综合':'#8375bd','英语':'#6097d2','作品集':'#9676cb','学校':'#d1a057','日常':'#74a18b','其他事务':'#8796aa'}


def ensure_table():
    with db.connect() as conn:
        conn.execute('''CREATE TABLE IF NOT EXISTS reflection_cards(
          id TEXT PRIMARY KEY,day TEXT NOT NULL,title TEXT NOT NULL,
          content TEXT NOT NULL,learned TEXT NOT NULL,next_step TEXT NOT NULL,
          category TEXT NOT NULL,source TEXT NOT NULL,created TEXT NOT NULL,updated TEXT NOT NULL)''')
        conn.execute('CREATE INDEX IF NOT EXISTS reflection_day ON reflection_cards(day,created)')


def get(card_id):
    ensure_table()
    with db.connect() as conn:
        row=conn.execute('SELECT * FROM reflection_cards WHERE id=?',(card_id,)).fetchone()
        return dict(row) if row else None


def list_cards(day=None,limit=60):
    ensure_table()
    with db.connect() as conn:
        return [dict(r) for r in conn.execute('SELECT * FROM reflection_cards '+('WHERE day=? ' if day else '')+'ORDER BY day DESC,created DESC LIMIT ?',((str(day),limit) if day else (limit,)))]


def save_card(values,card_id=None,expected_updated=None,source='用户手写'):
    ensure_table()
    day=date.fromisoformat(str(values['day'])).isoformat()
    fields={k:str(values.get(k) or '').strip() for k in ['title','content','learned','next_step','category']}
    if not (fields['content'] or fields['learned']):raise AppError('写下一点心得或学到的东西，就可以保存。')
    if fields['category'] not in CATEGORIES:raise AppError('请选择一个已有分类。')
    if len(fields['title'])>100 or any(len(fields[k])>12000 for k in ['content','learned','next_step']):raise AppError('标题最多 100 字，每段最多 12000 字。')
    fields['title']=fields['title'] or (fields['content'] or fields['learned']).splitlines()[0][:32]
    with db.connect() as conn:
        stamp=db.now().isoformat()
        if card_id:
            old=conn.execute('SELECT * FROM reflection_cards WHERE id=?',(card_id,)).fetchone()
            if not old:raise AppError('这张心得卡不存在。')
            if expected_updated!=old['updated']:raise AppError('心得卡刚刚有新修改，请重新打开后编辑。')
            conn.execute('UPDATE reflection_cards SET day=?,title=?,content=?,learned=?,next_step=?,category=?,source=?,updated=? WHERE id=?',
                         (day,*[fields[k] for k in ['title','content','learned','next_step','category']],source,stamp,card_id))
        else:
            card_id=db.uid()
            conn.execute('INSERT INTO reflection_cards VALUES(?,?,?,?,?,?,?,?,?,?)',
                         (card_id,day,*[fields[k] for k in ['title','content','learned','next_step','category']],source,stamp,stamp))
        db.audit(conn,'save_reflection_card',{'card_id':card_id,'day':day,'source':source})
    return get(card_id)


def open_editor(day,card_id=None):
    st.session_state.reflection_editor={'day':str(day),'card_id':card_id}


def close_editor():st.session_state.pop('reflection_editor',None)


@st.dialog('随手记一点',width='large',on_dismiss=close_editor)
def editor(day,card_id=None):
    card=get(card_id) if card_id else None
    if card_id and not card:st.error('这张心得卡不存在。');return
    card=card or {}
    with st.form('reflection-editor-'+(card_id or 'new')):
        content=st.text_area('写点什么',value=card.get('content',''),height=240,placeholder='一个念头、今天学到的东西，或者几句随想……',max_chars=12000,label_visibility='collapsed')
        with st.expander('日期、分类和补充（都可不改）'):
            left,right=st.columns([1,1])
            chosen_day=left.date_input('日期',value=date.fromisoformat(card.get('day',str(day))))
            category=right.selectbox('分类',CATEGORIES,index=CATEGORIES.index(card.get('category','综合')))
            title=st.text_input('标题（不填就用第一句）',value=card.get('title',''),max_chars=100)
            learned=st.text_area('想单独记住的知识点',value=card.get('learned',''),height=100,max_chars=12000)
            next_step=st.text_area('下次想试试',value=card.get('next_step',''),height=80,max_chars=12000)
        if st.form_submit_button('放进卡片墙',type='primary'):
            try:
                saved=save_card(dict(day=chosen_day,title=title,content=content,learned=learned,next_step=next_step,category=category),card_id,card.get('updated'))
                st.session_state.reflection_saved=saved['id']
                st.session_state.reflection_jump_day=chosen_day
                close_editor()
                st.rerun()
            except (AppError,ValueError) as error:st.error(str(error))


def render(cid):
    ensure_table()
    st.markdown('''<style>
    .block-container{max-width:none!important}
    .st-key-reflection-wall{display:grid!important;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:18px!important;align-items:start}
    .st-key-reflection-wall > div{min-width:0!important;width:100%!important}
    [class*="st-key-reflection-card-"]{padding:20px!important;border-radius:16px;background:#fbf6e9;border:1px solid #ede7da;gap:12px!important;min-height:220px}
    .st-key-reflection-wall > div:nth-child(4n+2) > div{background:#eef3ef;border-color:#e1e8e2}
    .st-key-reflection-wall > div:nth-child(4n+3) > div{background:#f2eef8;border-color:#e8e1ee}
    .st-key-reflection-wall > div:nth-child(4n+4) > div{background:#edf3fa;border-color:#e1e8ef}
    .st-key-reflection-wall button{background:transparent!important;border:0!important;color:#777f8c!important;font-size:12px!important;padding:3px!important;min-height:28px!important}
    .reflection-meta{display:flex;justify-content:space-between;color:#8d929b;font-size:12px;gap:12px}
    .reflection-title{font-size:18px;line-height:1.55;font-weight:550;color:#3a424e;margin:16px 0 10px;overflow-wrap:anywhere}
    .reflection-text{font-size:15px;line-height:1.8;color:#535a64;white-space:pre-wrap;overflow-wrap:anywhere}
    .reflection-label{font-size:12px;color:#8d929b;margin:18px 0 5px}
    .reflection-empty{max-width:320px;min-height:230px;padding:30px;background:#fbf6e9;border:1px dashed #e3d9c4;border-radius:16px;color:#8d8474;line-height:1.9}
    @media(max-width:600px){.st-key-reflection-wall{grid-template-columns:1fr}}
    </style>''',unsafe_allow_html=True)
    if st.session_state.pop('reflection_saved',None):st.toast('已放进卡片墙')
    st.session_state.pop('reflection_jump_day',None)
    hint,filtercol,new=st.columns([6,2,2])
    hint.caption('新的在前面 · 从左到右，慢慢积累')
    with filtercol.expander('筛选日期'):
        only_day=st.checkbox('只看某一天',key='reflection-filter-day')
        day=st.date_input('日期',value=db.now().date(),key='reflection-filter-date')
    new.button('＋ 写一张',type='primary',width='stretch',on_click=open_editor,args=(str(day if only_day else db.now().date()),))
    editing=st.session_state.get('reflection_editor')
    if editing:editor(editing['day'],editing['card_id'])
    limit=st.session_state.get('reflection-limit',60)
    cards=list_cards(day if only_day else None,limit+1)
    if not cards:
        st.markdown('<div class="reflection-empty"><div style="font-size:30px;margin-bottom:28px">＋</div>还没有卡片。<br>写下第一点，慢慢把这里填满。</div>',unsafe_allow_html=True)
        return
    with st.container(key='reflection-wall'):
        for card in cards[:limit]:
            with st.container(key='reflection-card-'+card['id']):
                def para(text):return escape(text[:420])+('…' if len(text)>420 else '')
                parts=[f'<article><div class="reflection-meta"><span>{card["day"]}</span><span>{escape(card["category"]) if card["category"]!="综合" else ""}</span></div><div class="reflection-title">{escape(card["title"])}</div>']
                # Avoid repeating a short note verbatim when its title is the first line.
                content=card['content']
                if content.startswith(card['title']):content=content[len(card['title']):].lstrip()
                if content:parts.append('<div class="reflection-text">'+para(content)+'</div>')
                if card['learned']:parts.append('<div class="reflection-label">记住这一点</div><div class="reflection-text">'+para(card['learned'])+'</div>')
                if card['next_step']:parts.append('<div class="reflection-label">下次试试</div><div class="reflection-text">'+para(card['next_step'])+'</div>')
                parts.append('</article>');st.markdown(''.join(parts),unsafe_allow_html=True)
                edit,discuss=st.columns(2)
                edit.button('打开',key='reflection-edit-'+card['id'],on_click=open_editor,args=(card['day'],card['id']))
                if discuss.button('一起聊聊',key='reflection-discuss-'+card['id']):
                    db.meta('reflection_selection:'+cid,card['id'])
                    st.session_state.ta_agent_open=True
                    st.session_state.ta_send='请根据我选中的心得卡，和我一起总结学到的东西、值得保留的做法，以及一个下次可以尝试的小行动。先讨论，不自动改写我的原文。'
                    st.rerun()
    if len(cards)>limit and st.button('再看一些',key='reflection-more'):
        st.session_state['reflection-limit']=limit+60;st.rerun()
