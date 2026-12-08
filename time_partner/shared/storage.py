"""模型用量持久化；沿用原有数据库路径与表结构，不删除历史数据。"""
from time_partner.paths import PROJECT_ROOT
import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path

ROOT = PROJECT_ROOT / ".local"


@contextmanager
def connect():
    ROOT.mkdir(exist_ok=True)
    db = sqlite3.connect(ROOT / "chatbox.sqlite3", timeout=10)
    db.execute("CREATE TABLE IF NOT EXISTS chats (id TEXT PRIMARY KEY, title TEXT, mode TEXT, body TEXT, updated TEXT DEFAULT CURRENT_TIMESTAMP)")
    db.execute("CREATE TABLE IF NOT EXISTS docs (id TEXT PRIMARY KEY, body TEXT)")
    db.execute("CREATE TABLE IF NOT EXISTS usage_events (id TEXT PRIMARY KEY, chat_id TEXT, action_id TEXT, body TEXT)")
    try:
        with db:
            yield db
    finally:
        db.close()


def save_usage(event):
    fields = ("id", "chat_id", "action_id", "created", "purpose", "model", "requested_model", "service", "official", "operation", "status",
              "input_tokens", "output_tokens", "total_tokens", "cached_tokens", "reasoning_tokens", "cache_write_tokens",
              "cache_write_30m_tokens", "cache_write_12h_tokens", "service_tier", "elapsed_seconds", "price_date", "estimated_usd", "cost_note")
    safe = {k: event.get(k) for k in fields}
    with connect() as db:
        db.execute("INSERT OR IGNORE INTO usage_events VALUES (?, ?, ?, ?)",
                   (safe["id"], safe["chat_id"], safe["action_id"], json.dumps(safe, ensure_ascii=False)))


def list_usage(chat_id=None):
    with connect() as db:
        if chat_id is None:
            rows = db.execute("SELECT body FROM usage_events ORDER BY rowid DESC")
        else:
            rows = db.execute("SELECT body FROM usage_events WHERE chat_id=? ORDER BY rowid DESC", (chat_id,))
        return [json.loads(row[0]) for row in rows]
