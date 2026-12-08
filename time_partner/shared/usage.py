"""API 用量归一化与公开单价估算；不读取账户余额。"""
from datetime import datetime
import re
import uuid
from urllib.parse import urlparse

PRICE_DATE = "2026-11-30"
PRICE_URL = "https://developers.openai.com/api/docs/pricing"
# USD / 1M tokens: ordinary input, cached input, output.
MODELS = {
    "gpt-6.2-astra": ("GPT-6.2 Astra · 高能力", (8, .4, 40), True),
    "gpt-6.2-sol": ("GPT-6.2 Sol · 日常均衡", (2, .1, 10), True),
    "gpt-6.1-sol": ("GPT-6.1 Sol · 均衡", (2, .1, 10), True),
    "gpt-6.1-terra": ("GPT-6.1 Terra · 高效", (1, .05, 5), True),
    "gpt-6-luna": ("GPT-6 Luna · 低成本", (.1, .01, .5), True),
    "gpt-6-astra": ("GPT-6 Astra · 上一代高能力", (10, 1, 50), True),
    "gpt-5.5": ("GPT-5.5 · 复杂任务", (5, .5, 30), False),
    "gpt-5.4": ("GPT-5.4 · 通用", (2.5, .25, 15), False),
    "gpt-5.4-mini": ("GPT-5.4 mini · 轻量", (.75, .075, 4.5), False),
    "gpt-5.4-nano": ("GPT-5.4 nano · 低成本", (.2, .02, 1.25), False),
}
EMBEDDING_PRICES = {"text-embedding-3-small": (.02, 0, 0), "text-embedding-3-large": (.13, 0, 0), "text-embedding-ada-002": (.1, 0, 0)}


def official_endpoint(url):
    p = urlparse(url)
    return p.scheme == "https" and p.netloc == "api.openai.com" and p.path.rstrip("/") == "/v1"


def model_id(model):
    # Resolve only documented date-style snapshots, never arbitrary suffixes.
    return re.sub(r"-\d{4}-\d{2}-\d{2}$", "", model)


def value(obj, name, default=None):
    return obj.get(name, default) if isinstance(obj, dict) else getattr(obj, name, default)


def count(obj, name, default=None):
    n = value(obj, name, default)
    return n if isinstance(n, int) and not isinstance(n, bool) and n >= 0 else None


def estimate(event):
    if not event["official"]:
        return None, "兼容服务价格未知"
    if event["input_tokens"] is None or event["output_tokens"] is None:
        return None, "服务未返回完整用量"
    if event["service_tier"] not in {None, "default", "standard"}:
        return None, "该服务档位未配置价格"
    name = model_id(event["model"])
    if name in MODELS:
        _, rates, writes_supported = MODELS[name]
    elif name in EMBEDDING_PRICES:
        rates, writes_supported = EMBEDDING_PRICES[name], False
    else:
        return None, "该模型未配置价格"
    inp, cached, out = rates
    total_in = event["input_tokens"]
    if total_in > 272_000 and (name.startswith("gpt-6") or name in {"gpt-5.4", "gpt-5.5"}):
        inp, cached, out = inp * 2, cached * 2, out * 1.5
    read = event["cached_tokens"] or 0
    write = event["cache_write_tokens"] or 0
    write_30 = event["cache_write_30m_tokens"]
    write_12 = event["cache_write_12h_tokens"]
    if read + write > total_in:
        return None, "用量字段不一致"
    if write and (not writes_supported or write_30 is None or write_12 is None or write_30 + write_12 != write):
        return None, "缓存写入计价信息不完整"
    # Reasoning is already part of output_tokens; do not charge it twice.
    cost = ((total_in - read - write) * inp + read * cached +
            (write_30 or 0) * inp * 1.25 + (write_12 or 0) * inp * 2.5 + event["output_tokens"] * out) / 1_000_000
    return round(cost, 10), f"官方 Standard 单价 · {PRICE_DATE}"


def make_event(response, *, model, endpoint, operation, elapsed, error=False):
    u = value(response, "usage")
    embedding = operation == "embeddings"
    inp = count(u, "input_tokens", count(u, "prompt_tokens"))
    out = 0 if embedding and u is not None else count(u, "output_tokens", count(u, "completion_tokens"))
    details = value(u, "input_tokens_details", value(u, "prompt_tokens_details"))
    output_details = value(u, "output_tokens_details", value(u, "completion_tokens_details"))
    write = count(details, "cache_write_tokens", 0 if u is not None else None)
    write_details = value(details, "cache_write_tokens_details")
    choices = value(response, "choices", []) or []
    status = "未收到结果" if error else value(response, "status", "completed")
    if choices and value(choices[0], "finish_reason") != "stop":
        status = "incomplete"
    event = {
        "id": uuid.uuid4().hex, "created": datetime.now().astimezone().isoformat(timespec="seconds"),
        "model": value(response, "model") or model, "requested_model": model,
        "service": "OpenAI 官方" if official_endpoint(endpoint) else (urlparse(endpoint).hostname or "兼容服务"),
        "official": official_endpoint(endpoint), "operation": operation, "status": status,
        "input_tokens": inp, "output_tokens": out,
        "total_tokens": count(u, "total_tokens", inp + out if inp is not None and out is not None else None),
        "cached_tokens": count(details, "cached_tokens", 0 if u is not None else None),
        "reasoning_tokens": count(output_details, "reasoning_tokens", 0 if u is not None else None),
        "cache_write_tokens": write,
        "cache_write_30m_tokens": count(write_details, "ttl_30m_tokens", 0 if not write else None),
        "cache_write_12h_tokens": count(write_details, "ttl_12h_tokens", 0 if not write else None),
        "service_tier": value(response, "service_tier"), "elapsed_seconds": round(elapsed, 2),
        "price_date": PRICE_DATE,
    }
    event["estimated_usd"], event["cost_note"] = estimate(event)
    return event


def summarize(events):
    return {
        "calls": len(events),
        "input_tokens": sum(e.get("input_tokens") or 0 for e in events),
        "output_tokens": sum(e.get("output_tokens") or 0 for e in events),
        "estimated_usd": sum(e["estimated_usd"] for e in events if e.get("estimated_usd") is not None),
        "unknown_costs": sum(e.get("estimated_usd") is None for e in events),
        "unknown_usage": sum(e.get("input_tokens") is None or e.get("output_tokens") is None for e in events),
    }


def money(n):
    return "待核对" if n is None else f"US$ {n:.6f}"
