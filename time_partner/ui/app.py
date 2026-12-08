"""时间伙伴应用入口：计划表 / 心得卡为前台，配置与资料管理为后台。"""
import uuid
import streamlit as st

from time_partner.agent import time_dialogue as dialogue
from time_partner.shared import storage
from time_partner.shared.core import GPTClient
from time_partner.ui.model_settings import current_config, render_fields
from time_partner.ui.time_chat_page import render as render_workspace
from time_partner.ui.time_page import render as render_management
from time_partner.ui.usage_panel import render as render_usage


st.set_page_config(page_title='时间伙伴 · Time Partner Agent', page_icon='📅', layout='wide')
st.markdown('''<style>
.block-container{max-width:1200px;padding-top:2rem;padding-bottom:3rem}
h1{font-size:2rem!important;letter-spacing:-.035em}
[data-testid='stSidebar']{border-right:1px solid #e7e8ef}
.eyebrow{font-size:12px;color:#697082;letter-spacing:.14em}
</style>''', unsafe_allow_html=True)
st.session_state.nav = '时间管理'
st.session_state._workspace = '时间管理'

if st.session_state.get('ta_surface', 'chat') != 'admin':
    render_workspace(current_config())
    st.stop()

with st.sidebar:
    st.title('时间伙伴')
    st.caption('目标 · 计划 · 执行 · 复盘')
    with st.expander('统一模型设置'):
        config = render_fields()
    with st.expander('调用用量与费用'):
        usage_area = st.empty()


def refresh_usage():
    with usage_area.container():
        render_usage()


cid = dialogue.current_conversation()


def make_client(purpose='时间伙伴 · 后台'):
    action_id = uuid.uuid4().hex
    def record(event):
        event.update(purpose=purpose, action_id=action_id, chat_id=cid)
        storage.save_usage(event)
        refresh_usage()
    return GPTClient(config, on_usage=record)


refresh_usage()
render_management({'id': cid}, make_client, refresh_usage)
