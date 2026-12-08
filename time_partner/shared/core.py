"""时间管理共用的模型接口、错误处理与资料解析/检索。无界面副作用。"""
from __future__ import annotations
from time_partner.paths import PROJECT_ROOT

import hashlib
import io
import json
import math
import re
import ssl
import time
import urllib.request
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from time_partner.shared.usage import make_event, official_endpoint


DEFAULT_MODEL = "gpt-6-luna"
MAX_TEXT = 400_000


class AppError(Exception):
    """可直接展示给用户的错误，不携带服务返回中的密钥或原始正文。"""


@dataclass
class ModelConfig:
    key: str = ""
    base_url: str = "https://api.openai.com/v1"
    model: str = DEFAULT_MODEL
    api_style: str = "responses"
    reasoning: str = "low"

    def validate(self):
        if not self.key.strip():
            raise AppError("请在「统一模型设置」填写对应服务的 API Key。")
        if any(c.isspace() for c in self.key.strip()) or self.key.strip().startswith(('Bearer ', '"', "'")):
            raise AppError("请只粘贴完整 API Key，不要带 Bearer、引号或中间的空格 / 换行。首尾空格会自动去掉。")
        p = urlparse(self.base_url)
        if not p.hostname or p.username or p.password or p.query or p.fragment:
            raise AppError("接口地址应是基础 URL，例如 https://api.openai.com/v1。")
        if p.scheme != "https" and not (p.scheme == "http" and p.hostname in {"localhost", "127.0.0.1"}):
            raise AppError("远端接口请使用 HTTPS；HTTP 仅用于本机服务。")
        if not self.model.strip():
            raise AppError("请填写模型名称。")


def public_error(err):
    if isinstance(err, AppError):
        return str(err)
    status = getattr(err, "status_code", None)
    code = getattr(err, "code", None)
    if status == 401:
        return "HTTP 401：密钥未通过验证。官方 Key 请使用 OpenAI 官方接口，并重新粘贴创建时保存的完整密钥（不能用列表里的省略显示）。若仍失败，请检查密钥是否已撤销、项目 / 组织权限或 IP 限制；必要时在官方密钥页创建新 Key。这个错误不是余额不足。"
    if status in {403, 404}:
        return "服务拒绝访问，或该账号 / 接口不支持所选模型。请检查模型名称与权限。"
    if status == 429:
        if code in {"insufficient_quota", "credit_balance_exhausted", "organization_spend_limit_exceeded", "project_spend_limit_exceeded", "organization_usage_limit_exceeded"}:
            return "HTTP 429：API 账户额度或消费上限不足。请到官方账单查看 API 额度是否到账、是否过期和项目限额；创建 Key 本身不会自动开通额度。"
        return "服务额度不足或请求过于频繁。请查看 API 账户额度后重试。"
    if status == 400:
        return "接口不支持本次请求。课程代理可尝试切换 Chat Completions 协议，并核对模型名称。"
    return "请求未完成。请检查网络和接口设置后重试；本次没有推进任务阶段。"


class GPTClient:
    def __init__(self, config, client=None, on_usage=None):
        config.validate()
        self.config = config
        self.on_usage = on_usage
        if client is None:
            import httpx
            from openai import OpenAI
            # Respect the Mac's existing proxy and trusted system certificates.
            ca = PROJECT_ROOT / ".local" / "system-ca.pem"
            context = ssl.create_default_context(cafile=str(ca)) if ca.exists() else ssl.create_default_context()
            proxy = None
            if urlparse(config.base_url).hostname not in {"localhost", "127.0.0.1"}:
                proxy = urllib.request.getproxies().get("https")
            http = httpx.Client(proxy=proxy, verify=context, timeout=120)
            client = OpenAI(api_key=config.key.strip(), base_url=config.base_url.rstrip("/"), http_client=http, timeout=120, max_retries=0)
        self.client = client

    def check_access(self):
        """Read model metadata only; no generation tokens or balance claims."""
        models = self.client.models.list()
        names = sorted(item.id for item in models.data)
        return {"model_list_readable": True, "selected_model_listed": self.config.model in names, "models": names}

    def _request(self, method, operation, **args):
        start = time.monotonic()
        response = None
        failed = False
        try:
            response = method(**args)
            return response
        except Exception:
            failed = True
            raise
        finally:
            if self.on_usage:
                self.on_usage(make_event(response, model=args["model"], endpoint=self.config.base_url,
                                         operation=operation, elapsed=time.monotonic() - start, error=failed))

    def complete(self, messages, system, schema=None):
        c = self.config
        if c.api_style == "responses":
            args = dict(model=c.model, input=[{"role": "developer", "content": system}, *messages], store=False, max_output_tokens=6000)
            if official_endpoint(c.base_url):
                args["service_tier"] = "default"
            if c.model.startswith(("gpt-5", "gpt-6", "o3", "o4")):
                args["reasoning"] = {"effort": c.reasoning}
            if schema:
                args["text"] = {"format": {"type": "json_schema", "name": "collected_fields", "schema": schema, "strict": True}}
            response = self._request(self.client.responses.create, "responses", **args)
            if getattr(response, "status", "completed") != "completed":
                raise AppError("模型没有完成这次回答，请重试或降低推理强度。")
            answer = response.output_text
        else:
            args = dict(model=c.model, messages=[{"role": "system", "content": system}, *messages])
            if official_endpoint(c.base_url):
                args["service_tier"] = "default"
            if c.model.startswith(("gpt-5", "gpt-6", "o3", "o4")):
                args.update(reasoning_effort=c.reasoning, max_completion_tokens=6000)
            else:
                args["max_tokens"] = 3000
            if schema:
                args["response_format"] = {"type": "json_object"}
            response = self._request(self.client.chat.completions.create, "chat", **args)
            if response.choices[0].finish_reason != "stop":
                raise AppError("模型输出被截断或未完成，请重试。")
            answer = response.choices[0].message.content
        if not isinstance(answer, str) or not answer.strip():
            raise AppError("模型没有返回可显示的文字。请检查模型权限后重试。")
        return answer.strip()

    def embeddings(self, texts, model):
        result = []
        for start in range(0, len(texts), 32):
            batch = texts[start:start + 32]
            response = self._request(self.client.embeddings.create, "embeddings", model=model, input=batch)
            vectors = [item.embedding for item in sorted(response.data, key=lambda x: x.index)]
            if len(vectors) != len(batch):
                raise AppError("向量接口返回数量不完整，请重新建立索引。")
            result.extend(vectors)
        return result

    def agent_reply(self, messages, system, tools, execute, max_rounds=20, max_tool_calls=60):
        """Model decides tools; real results return to the model before it answers."""
        c=self.config
        history=[{'role':'developer' if c.api_style=='responses' else 'system','content':system},*messages]
        calls_used=0;seen=set();repeated_rounds=0;finish_only=False
        for round_index in range(max_rounds+1):
            closing=finish_only or calls_used>=max_tool_calls or round_index==max_rounds
            if closing:
                history.append({'role':'developer' if c.api_style=='responses' else 'system','content':
                    '现在结束本轮工具执行。仅根据已有工具回执说明哪些已保存、哪些仍是草案、哪些未完成及原因。不要再次请求工具，不要声称未执行操作已经完成。'})
            if c.api_style=='responses':
                args=dict(model=c.model,input=history,store=False,max_output_tokens=6000,
                    tools=[{'type':'function','strict':True,**t} for t in tools])
                if official_endpoint(c.base_url):args['service_tier']='default'
                if c.model.startswith(('gpt-5','gpt-6','o3','o4')):args['reasoning']={'effort':c.reasoning}
                if closing:args['tool_choice']='none'
                response=self._request(self.client.responses.create,'responses',**args)
                if getattr(response,'status','completed')!='completed':raise AppError('模型本轮未完成，原消息和已执行操作会保留。')
                history.extend(response.output)
                calls=[r for r in response.output if r.type=='function_call']
                if not calls:return response.output_text
                pending=[(call.name,call.arguments,call.call_id) for call in calls]
            else:
                args=dict(model=c.model,messages=history,tools=[{'type':'function','function':{'strict':True,**t}} for t in tools])
                if official_endpoint(c.base_url):args['service_tier']='default'
                if c.model.startswith(('gpt-5','gpt-6','o3','o4')):args.update(reasoning_effort=c.reasoning,max_completion_tokens=6000)
                else:args['max_tokens']=6000
                if closing:args['tool_choice']='none'
                response=self._request(self.client.chat.completions.create,'chat',**args)
                choice=response.choices[0];message=choice.message
                if choice.finish_reason not in {'stop','tool_calls'}:raise AppError('模型输出未完成，请重试。')
                history.append(message.model_dump(exclude_none=True))
                if not message.tool_calls:return message.content or ''
                pending=[(call.function.name,call.function.arguments,call.id) for call in message.tool_calls]
            if closing:break
            new_calls=0
            for name,arguments,call_id in pending:
                signature=(name,arguments)
                if signature not in seen:new_calls+=1;seen.add(signature)
                try:
                    if calls_used>=max_tool_calls:
                        result={'ok':False,'error':'本轮执行额度已用完，此操作未执行。请汇报已有结果。'}
                    else:
                        calls_used+=1
                        result=execute(name,json.loads(arguments or '{}'))
                except (TypeError,ValueError):result={'ok':False,'error':'工具参数不是有效 JSON；没有执行。'}
                output=json.dumps(result,ensure_ascii=False)
                if c.api_style=='responses':history.append({'type':'function_call_output','call_id':call_id,'output':output})
                else:history.append({'role':'tool','tool_call_id':call_id,'content':output})
            repeated_rounds=repeated_rounds+1 if new_calls==0 else 0
            finish_only=repeated_rounds>=2
        return '本轮执行已停止。请查看下方操作回执：已经保存的结果保留，未执行的部分尚未完成。'


def load_pages(name, data):
    if len(data) > 10 * 1024 * 1024:
        raise AppError("单份资料最多 10 MB。")
    suffix = Path(name).suffix.lower()
    if suffix == ".pdf":
        from pypdf import PdfReader
        try:
            reader = PdfReader(io.BytesIO(data))
            if len(reader.pages) > 200:
                raise AppError("请先将 PDF 拆分到 200 页以内。")
            pages = [(f"第 {i + 1} 页", p.extract_text() or "") for i, p in enumerate(reader.pages)]
        except AppError:
            raise
        except Exception:
            raise AppError("无法读取这份 PDF，请检查文件是否损坏或加密。") from None
    elif suffix in {".txt", ".md"}:
        try:
            pages = [("文本", data.decode("utf-8-sig"))]
        except UnicodeDecodeError:
            raise AppError("文本请保存为 UTF-8 编码后再上传。") from None
    else:
        raise AppError("目前支持 PDF、TXT 和 Markdown。")
    if sum(len(text) for _, text in pages) > MAX_TEXT:
        raise AppError("单份资料文字过多，请拆分到 40 万字符以内。")
    if not any(text.strip() for _, text in pages):
        raise AppError("没有读取到文字。扫描图片 PDF 需要先进行 OCR。")
    return pages


def load_upload(name, data):
    pages = load_pages(name, data)
    fingerprint = hashlib.sha256(data).hexdigest()[:16]
    chunks = []
    for location, text in pages:
        text = text.strip()
        for offset in range(0, len(text), 600):
            piece = text[offset:offset + 720].strip()
            if piece:
                chunks.append({"id": f"{fingerprint}-{location}-{offset}", "source": Path(name).name, "location": location, "text": piece, "url": ""})
    if not chunks:
        raise AppError("没有读取到文字。扫描图片 PDF 需要先进行 OCR。")
    return chunks


def corpus_id(chunks):
    return hashlib.sha256(json.dumps(chunks, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def terms(text):
    result = re.findall(r"[a-z0-9_]+", text.lower())
    for run in re.findall(r"[\u4e00-\u9fff]+", text):
        result.extend(run[i:i + 2] for i in range(len(run) - 1))
        if len(run) == 1:
            result.append(run)
    return result


def retrieve(query, chunks, limit=4, semantic=None, client=None):
    if not chunks:
        return []
    if semantic is not None:
        if semantic["corpus"] != corpus_id(chunks):
            raise AppError("资料库已经变化，请重新建立语义索引。")
        if client is None:
            raise AppError("语义检索需要模型连接。")
        q = client.embeddings([query], semantic["model"])[0]
        scored = []
        for chunk, vector in zip(chunks, semantic["vectors"], strict=True):
            if len(q) != len(vector):
                raise AppError("向量维度发生变化，请重新建立索引。")
            den = math.sqrt(sum(v*v for v in q) * sum(v*v for v in vector))
            score = sum(a*b for a, b in zip(q, vector)) / den if den else 0
            scored.append((score, chunk))
    else:
        docs = [Counter(terms(c["source"] + " " + c["text"])) for c in chunks]
        query_terms = set(terms(query))
        average = sum(sum(d.values()) for d in docs) / len(docs) or 1
        freq = Counter(t for d in docs for t in d)
        scored = []
        for chunk, doc in zip(chunks, docs):
            score = 0.0
            for term in query_terms:
                tf = doc[term]
                if tf:
                    idf = math.log(1 + (len(docs) - freq[term] + .5) / (freq[term] + .5))
                    score += idf * tf * 2.2 / (tf + 1.2 * (.25 + .75 * sum(doc.values()) / average))
            if score > 0:
                scored.append((score, chunk))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [{**chunk, "score": round(score, 4), "citation": i + 1} for i, (score, chunk) in enumerate(scored[:limit])]
