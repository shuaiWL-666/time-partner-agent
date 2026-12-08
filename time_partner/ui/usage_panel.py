"""后台用量面板：沿用实际 API 回执，不推算账户余额。"""
from datetime import datetime
import json
import streamlit as st

from time_partner.shared import storage
from time_partner.shared.usage import summarize, money


def render():
    events = storage.list_usage()
    today = datetime.now().astimezone().date().isoformat()
    total = summarize([e for e in events if e['created'].startswith(today)])
    st.markdown('**今日用量 · 仅此应用**')
    st.caption(f"{total['calls']} 次调用 · 已知 {total['input_tokens'] + total['output_tokens']:,} token")
    st.write('已知费用估算 ' + money(total['estimated_usd']))
    if total['unknown_costs']:
        st.caption(f"另有 {total['unknown_costs']} 次费用待核对；未返回用量不代表免费。")
    if events:
        st.caption('最近模型：' + str(events[0]['model']))
        st.download_button('导出用量记录', json.dumps(events, ensure_ascii=False, indent=2),
                           'time-partner-usage.json', 'application/json')
    st.link_button('账户账单 / 剩余额度', 'https://platform.openai.com/settings/organization/billing/overview')
    st.caption('费用为估算；实际余额与结算以服务商账单为准。')
