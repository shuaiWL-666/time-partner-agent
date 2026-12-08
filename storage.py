"""仅在本机保存聊天与资料，不保存模型密钥。"""
import json
import sqlite3
import uuid
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).parent / ".local"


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


def save_chat(chat):
    # Whitelist fields: configuration and API keys must never reach the archive.
    safe = {k: chat[k] for k in ("id", "mode", "title", "messages", "state", "demo")}
    with connect() as db:
        db.execute("INSERT OR REPLACE INTO chats VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)", (safe["id"], safe["title"], safe["mode"], json.dumps(safe, ensure_ascii=False)))


def new_chat(mode, demo=False):
    from core import new_state
    return {"id": uuid.uuid4().hex, "mode": mode, "title": "新对话", "messages": [], "state": new_state(), "demo": demo}


def list_chats():
    with connect() as db:
        return db.execute("SELECT id, title, mode FROM chats ORDER BY updated DESC, rowid DESC LIMIT 30").fetchall()


def get_chat(chat_id):
    with connect() as db:
        row = db.execute("SELECT body FROM chats WHERE id=?", (chat_id,)).fetchone()
    return json.loads(row[0]) if row else None


def documents():
    with connect() as db:
        return [json.loads(row[0]) for row in db.execute("SELECT body FROM docs ORDER BY rowid")]


def add_documents(chunks):
    with connect() as db:
        for chunk in chunks:
            db.execute("INSERT OR REPLACE INTO docs VALUES (?, ?)", (chunk["id"], json.dumps(chunk, ensure_ascii=False)))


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
