"""Кто подключался по MCP: отметки initialize и tools/call в таблице mcp_clients."""
from __future__ import annotations

import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import pathlib as _pathlib, sys as _sys  # noqa: E401
_sys.path.insert(0, str(_pathlib.Path(__file__).resolve().parent))  # и для `-m unittest tests.test_X`
import _pin_security  # noqa: F401,E402 — BRAIN_SECURITY не указывает на настоящую связку ключей
from brain import clients, db, mcp_server  # noqa: E402
from test_views import make_cfg  # noqa: E402


class ClientsTests(unittest.TestCase):
    def setUp(self):
        self.cfg = make_cfg(Path(tempfile.mkdtemp()))
        db.connect(self.cfg["db_path"]).close()
        self.addCleanup(mcp_server.CLIENT.update, name=None)

    def rows(self) -> list:
        conn = db.connect(self.cfg["db_path"])
        try:
            return clients.listing(conn)
        finally:
            conn.close()

    def init(self, name="claude-code", version="2.1.0"):
        info = {"name": name, "version": version} if name else {}
        return mcp_server.handle({"method": "initialize", "params": {"clientInfo": info}}, self.cfg)

    def test_initialize_records_the_client(self):
        self.init()
        [row] = self.rows()
        self.assertEqual((row["name"], row["title"], row["version"], row["calls"]),
                         ("claude-code", "Claude Code", "2.1.0", 0))
        self.assertTrue(row["connected_at"].endswith("Z"))
        self.assertIsNone(row["last_call_at"])

    def test_tool_call_counts_and_reconnect_keeps_the_count(self):
        self.init()
        for _ in range(2):
            mcp_server.handle({"method": "tools/call", "params": {"name": "recent", "arguments": {}}}, self.cfg)
        self.init(version="2.2.0")
        [row] = self.rows()
        self.assertEqual((row["calls"], row["version"]), (2, "2.2.0"))
        self.assertIsNotNone(row["last_call_at"])

    def test_client_without_a_name_and_unfamiliar_client(self):
        self.init(name=None)
        self.init(name="cursor-vscode")
        self.assertEqual(sorted((r["name"], r["title"]) for r in self.rows()),
                         [("cursor-vscode", "cursor-vscode"), ("unknown", "unknown")])

    def test_locked_database_does_not_break_the_tool(self):
        self.init()
        lock = sqlite3.connect(self.cfg["db_path"])
        lock.execute("BEGIN IMMEDIATE")  # идёт запись синхронизации
        try:
            reply = mcp_server.handle({"method": "tools/call", "params": {"name": "recent", "arguments": {}}},
                                      self.cfg)
        finally:
            lock.rollback()
            lock.close()
        self.assertFalse(reply["isError"])
        self.assertEqual(self.rows()[0]["calls"], 0)  # отметка пропущена, ответ есть

    def test_missing_database_is_not_created(self):
        self.cfg["db_path"] = str(Path(self.cfg["db_path"]).parent / "moved" / "brain.db")
        self.init()
        clients.called(self.cfg["db_path"], "claude-code")
        self.assertFalse(Path(self.cfg["db_path"]).parent.exists())

    def test_database_from_before_the_table(self):
        conn = sqlite3.connect(self.cfg["db_path"])
        conn.execute("DROP TABLE mcp_clients")
        conn.commit()
        conn.close()
        self.init()
        self.assertEqual(len(self.rows()), 1)

    def test_strange_client_name_does_not_break_the_answer(self):
        clients.connected(self.cfg["db_path"], "\ud83d", "1")  # одиночный суррогат не кодируется в UTF-8


if __name__ == "__main__":
    unittest.main()
