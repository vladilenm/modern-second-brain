"""Демо-база: собирается с нуля, показывает все экраны и не трогает настоящую установку."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _pin_security  # noqa: F401,E402 — BRAIN_SECURITY не указывает на настоящую связку ключей
from test_views import make_cfg  # noqa: E402
from brain import ask, db, demo, digest, review, server, topic_views, views  # noqa: E402


class DemoTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        env = mock.patch.dict(os.environ, {"BRAIN_CONFIG": str(self.tmp / "real.json")})
        env.start()
        self.addCleanup(env.stop)
        self.real = make_cfg(self.tmp)
        self.real["llm"].update(base_url="https://simple-claw.ru/v1", model="m", api_key="секрет")
        self.cfg = demo.settings(self.real, self.tmp / "demo")

    def test_every_screen_has_something_to_show_at_any_hour(self):
        for hour in (0, 5, 12, 23):
            now = datetime(2027, 1, 14, hour, 30, tzinfo=timezone.utc)
            demo.build(self.cfg, now)
            conn = db.connect(self.cfg["db_path"])
            att = views.attention(conn, self.cfg, now)
            self.assertTrue(all(att[k] for k in ("overdue", "open", "stale", "priorities")), (hour, att))
            day = digest.build(conn, self.cfg, now=now)
            self.assertTrue(day["text"] and day["topics"] and day["soon"] and day["conflicts"])
            self.assertIn("changed", [i["kind"] for t in day["topics"] for i in t["items"]])
            self.assertTrue(digest.build(conn, self.cfg, "week", now=now)["topics"])
            merges = [i["reason"] for g in review.state(conn, self.cfg, now)["merges"] for i in g["items"]]
            self.assertEqual(set(merges), {"same", "small"})
            [chat] = ask.state(conn, self.cfg)["chats"]
            self.assertEqual(len(ask.chat(conn, chat["id"])["messages"][1]["sources"]), 3)
            self.assertGreaterEqual(len(topic_views.topic_list(conn, self.cfg)["topics"]), 5)
            conn.close()

    def test_real_installation_is_untouched_and_key_is_not_copied(self):
        demo.build(self.cfg)
        self.assertFalse((self.tmp / "real.json").exists())
        self.assertFalse((self.tmp / "brain.db").exists())
        self.assertNotIn("секрет", (self.tmp / "demo" / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(ask.settings(self.cfg)["model"], "m")

    def test_settings_and_sync_are_closed(self):
        demo.build(self.cfg)
        handler = server.Handler.__new__(server.Handler)
        handler.app = server.App(self.cfg)
        for method, path in (("GET", "/api/setup"), ("POST", "/api/setup/autostart"), ("POST", "/api/sync"),
                             ("POST", "/api/check"), ("GET", "/api/setup/mcp")):
            with self.assertRaises(server.ApiError) as err:
                handler.api(method, path, {})
            self.assertEqual(err.exception.status, 409)
        status = handler.api("GET", "/api/status", {})
        self.assertTrue(status["demo"] and not status["setup_needed"])
        json.dumps(status)


if __name__ == "__main__":
    unittest.main()
