"""Кто подключался ко второму мозгу по MCP: строка на программу в таблице mcp_clients.

Отметку ставит MCP-сервер (initialize и каждый tools/call), читают экран «Настройка» и brain check.
Процессов `brain mcp` одновременно бывает несколько — их записи разводит SQLite.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import List, Optional

from . import db
from .timeutil import now_iso

UNKNOWN = "unknown"
# clientInfo.name → как программу называет человек. Незнакомое имя показываем как есть.
TITLES = {
    "claude-code": "Claude Code",
    "codex-mcp-client": "Codex",
    "claude-ai": "Claude Desktop",
}


def title(name: str) -> str:
    return TITLES.get(name, name)


def _mark(db_path: str, sql: str, params: tuple) -> None:
    """Отметка не должна ни создавать базу, ни задерживать ответ клиенту: ждём блокировку не дольше секунды."""
    path = Path(db_path).expanduser()
    if not path.exists():
        return
    try:
        conn = sqlite3.connect(str(path), timeout=1)
        try:
            conn.executescript(db.MCP_CLIENTS)
            conn.execute(sql, params)
            conn.commit()
        finally:
            conn.close()
    except Exception:  # noqa: BLE001 — база занята, только для чтения, странное имя: ответ инструмента важнее отметки
        pass


def connected(db_path: str, name: Optional[str], version: Optional[str] = None) -> None:
    """initialize: программа подключилась."""
    now = now_iso()
    _mark(db_path,
          "INSERT INTO mcp_clients (name, version, connected_at) VALUES (?, ?, ?) "
          "ON CONFLICT(name) DO UPDATE SET version = excluded.version, connected_at = excluded.connected_at",
          (name or UNKNOWN, version, now))


def called(db_path: str, name: Optional[str]) -> None:
    """tools/call: программа что-то спросила у базы."""
    now = now_iso()
    _mark(db_path,
          "INSERT INTO mcp_clients (name, connected_at, last_call_at, calls) VALUES (?, ?, ?, 1) "
          "ON CONFLICT(name) DO UPDATE SET last_call_at = excluded.last_call_at, calls = calls + 1",
          (name or UNKNOWN, now, now))


def listing(conn: sqlite3.Connection) -> List[dict]:
    """Программы от последней подключавшейся; для экрана и проверки."""
    rows = conn.execute("SELECT name, version, connected_at, last_call_at, calls FROM mcp_clients "
                        "ORDER BY COALESCE(last_call_at, connected_at) DESC, name")
    return [{"name": r["name"], "title": title(r["name"]), "version": r["version"],
             "connected_at": r["connected_at"], "last_call_at": r["last_call_at"], "calls": r["calls"]}
            for r in rows]
