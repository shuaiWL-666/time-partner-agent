"""Shared model settings, with endpoint-scoped credentials in Mac Keychain."""
import streamlit as st
from time_partner.shared.core import ModelConfig, DEFAULT_MODEL, AppError
from time_partner.shared.usage import MODELS, official_endpoint
from time_partner.shared import model_credentials as credentials


def restored_key(base):
    try:return credentials.load(base)
    except AppError as error:
        st.session_state['_credential_error']=str(error)
        return ''


def current_config():
    if '_time_connection' in st.session_state:
        return st.session_state._time_connection
    values = {**credentials.read_preferences(),**st.session_state.get('_connection_widgets', {})}
    values.update({k: st.session_state[k] for k in st.session_state if k in {
        'provider_choice','model_choice','custom_model_id','model_effort'
    } or k.startswith(('key_','base_','protocol_'))})
    provider = values.get('provider_choice', 'OpenAI 官方')
    model = values.get('model_choice', DEFAULT_MODEL)
    if model == '自定义模型': model = values.get('custom_model_id', DEFAULT_MODEL)
    base=values.get('base_'+provider, 'https://api.openai.com/v1')
    config = ModelConfig(key=values.get('key_'+provider, '') or restored_key(base),
        base_url=base, model=model,
        api_style='responses' if values.get('protocol_'+provider, 'Responses')=='Responses' else 'chat',
        reasoning=values.get('model_effort', 'low'))
    st.session_state._time_connection = config
    return config


def provider_label(config):
    return 'OpenAI 官方' if official_endpoint(config.base_url) else '兼容接口'


def remember(config, provider):
    st.session_state._time_connection = config
    keys=['provider_choice','model_choice','custom_model_id','model_effort',
          'key_'+provider,'base_'+provider,'protocol_'+provider]
    snapshot = dict(st.session_state.get('_connection_widgets', {}))
    snapshot.update({k:st.session_state[k] for k in keys if k in st.session_state})
    st.session_state._connection_widgets = snapshot
    credentials.save_preferences({**credentials.read_preferences(),**snapshot})


def key_edited(provider):
    """Only explicit edits may replace (or clear) the in-memory credential.

    Mounting a widget in a dialog versus a sidebar can reset its UI state.
    That must not silently erase the shared connection.
    """
    saved=dict(st.session_state.get('_connection_widgets', {}))
    key=st.session_state.get('key_'+provider, '').strip()
    base=st.session_state.get('base_'+provider, 'https://api.openai.com/v1')
    try:
        if key:credentials.save(base,key)
        else:credentials.forget(base)
    except Exception as error:
        st.session_state['_credential_error']=str(error)
        return
    st.session_state.setdefault('_endpoint_keys',{})[credentials.endpoint(base)]=key
    saved['key_'+provider]=key
    st.session_state._connection_widgets=saved


def forget_key(provider):
    st.session_state['key_'+provider]=''
    key_edited(provider)


def render_fields():
    config = current_config()
    snapshot = {**credentials.read_preferences(),**st.session_state.get('_connection_widgets', {})}
    for key,value in snapshot.items(): st.session_state.setdefault(key,value)
    saved_provider=snapshot.get('provider_choice', 'OpenAI 官方' if official_endpoint(config.base_url) else '自定义兼容接口')
    provider=st.session_state.get('provider_choice', saved_provider)
    st.session_state.setdefault('provider_choice', provider)
    if provider == saved_provider:
        st.session_state.setdefault('key_'+provider, config.key)
        st.session_state.setdefault('base_'+provider, config.base_url)
        st.session_state.setdefault('protocol_'+provider, 'Responses' if config.api_style=='responses' else 'Chat Completions')
    st.session_state.setdefault('model_choice', config.model if config.model in MODELS else '自定义模型')
    st.session_state.setdefault('custom_model_id', config.model)
    st.session_state.setdefault('model_effort', config.reasoning)
    st.caption('时间伙伴统一配置：浮动对话、后台分析与复盘使用同一模型服务。')
    provider = st.selectbox("服务", ["OpenAI 官方", "课程代理（源码地址）", "自定义兼容接口"], key="provider_choice")
    defaults = {"OpenAI 官方": "https://api.openai.com/v1", "课程代理（源码地址）": "https://api.openai-proxy.org/v1", "自定义兼容接口": "https://api.openai.com/v1"}
    base = st.text_input("接口地址", value=defaults[provider], key=f"base_{provider}", disabled=provider == "OpenAI 官方")
    key_name='key_'+provider
    cache=st.session_state.setdefault('_endpoint_keys',{})
    cache.setdefault(credentials.endpoint(config.base_url),config.key)
    try:address=credentials.endpoint(base)
    except AppError as error:
        st.error(str(error));return ModelConfig(key='',base_url=base,model=config.model)
    if address not in cache:cache[address]=restored_key(base)
    saved_key=cache[address]
    st.session_state[key_name]=saved_key
    st.text_input("API Key", type="password", key=key_name, placeholder="输入后保存到本机系统密钥服务",
                  on_change=key_edited,args=(provider,))
    key=saved_key
    if error:=st.session_state.pop('_credential_error',None):st.error(error)
    if key:st.caption('已连接密钥。已保存的密钥会在刷新或重启后自动读取。')
    st.caption('密钥保存在本机系统密钥服务（Mac 钥匙串 / Linux Secret Service）；修改接口不会把原密钥发给新服务。')
    st.button('清除当前接口的已保存密钥',key='forget_model_key',on_click=forget_key,args=(provider,),disabled=not key)
    model = st.selectbox("模型", list(MODELS) + ["自定义模型"], index=list(MODELS).index(DEFAULT_MODEL), format_func=lambda v: MODELS[v][0] if v in MODELS else v, key="model_choice")
    if model == "自定义模型":
        model = st.text_input("模型 ID", value=DEFAULT_MODEL, key="custom_model_id")
    if model in MODELS:
        _, (input_price, cached_price, output_price), _ = MODELS[model]
        st.caption(f"官方参考 / 百万 token：输入 ${input_price:g} · 缓存读取 ${cached_price:g} · 输出 ${output_price:g}。Standard，≤272K 输入；缓存写入另计。")
    st.caption("模型是否可用取决于当前服务和账号权限；兼容服务按其自己的价格计费。")
    effort = st.selectbox("推理强度", ["medium", "high", "low"], index=2, key="model_effort", format_func=lambda x: {"medium": "标准", "high": "深入", "low": "快速"}[x], disabled=not model.startswith(("gpt-5", "gpt-6", "o3", "o4")))
    api_label = st.selectbox("接口协议", ["Responses", "Chat Completions"], index=0 if provider == "OpenAI 官方" else 1, key=f"protocol_{provider}")
    config = ModelConfig(key=key, base_url=base, model=model, api_style="responses" if api_label == "Responses" else "chat", reasoning=effort)
    remember(config, provider)
    # A fresh widget mount is not a credential edit.
    st.session_state._connection_widgets[key_name]=saved_key
    return config
