"""brain check: пункты проверки, быстрый режим без сети, ошибки пунктов, команда."""
from __future__ import annotations

import contextlib
import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import pathlib as _pathlib, sys as _sys  # noqa: E401
_sys.path.insert(0, str(_pathlib.Path(__file__).resolve().parent))  # и для `-m unittest tests.test_X`
import _pin_security  # noqa: F401,E402 — BRAIN_SECURITY не указывает на настоящую связку ключей
from brain import check, cli, clients, config, connectors, db, llm_settings, update  # noqa: E402
from brain import status as status_mod  # noqa: E402
from brain.timeutil import now_iso  # noqa: E402

KEY = "sk-abcdefghijklmnopqrstuvwxyz123456"


class FakeSource:
    name, source, title = "notion", "notion", "Notion"

    def __init__(self, answer="3 страницы"):
        self.answer = answer

    def check(self):
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


class CheckTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.path = self.tmp / "config.json"
        env = mock.patch.dict(os.environ, {"BRAIN_CONFIG": str(self.path), "BRAIN_DB": str(self.tmp / "brain.db"),
                                           "BRAIN_LLM_API_KEY": "", "HOME": str(self.tmp)})
        env.start()
        self.addCleanup(env.stop)
        self.source = FakeSource()
        self.autostart_on = True
        self.models = mock.Mock(return_value={"models": ["gpt-6-luna"]})
        self.update = {"mode": "git", "behind": 0, "checked_at": now_iso()}
        for patcher in (
            mock.patch.object(connectors, "enabled", lambda cfg, only=None: [self.source]),
            mock.patch.object(check.autostart, "enabled", lambda: self.autostart_on),
            mock.patch.object(llm_settings, "models", self.models),
            mock.patch.object(update, "state", lambda cfg, root=None: self.update),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def configure(self, **extra):
        raw = {"setup": {"done": True},
               "llm": {"base_url": "https://simple-claw.ru/v1", "model": "gpt-6-luna", "api_key": KEY}}
        raw.update(extra)
        self.path.write_text(json.dumps(raw), encoding="utf-8")

    def healthy(self):
        """Настроенная установка: записи есть, синхронизация только что прошла, нейронка подключалась."""
        self.configure()
        cfg = config.load()
        conn = db.connect(cfg["db_path"])
        conn.execute("INSERT INTO records (source, external_id, title, body, content_hash, updated_at, ingested_at) "
                     "VALUES ('notion', 'n1', 'Страница', 'Текст', 'h', ?, ?)", (now_iso(), now_iso()))
        db.record_run(conn, "notion", None, 1, 0)
        conn.commit()
        conn.close()
        status_mod.status_path(cfg).write_text(json.dumps({"state": "idle", "finished_at": now_iso()}))
        clients.connected(cfg["db_path"], "claude-code", "2.1.0")

    def by_key(self, result: dict) -> dict:
        return {item["key"]: item for item in result["items"]}

    def test_healthy_install_lists_every_item_in_order(self):
        self.healthy()
        result = check.report()
        self.assertEqual([i["key"] for i in result["items"]],
                         ["setup", "model", "source:notion", "sync", "data", "mcp", "update"])
        self.assertEqual({i["state"] for i in result["items"]}, {"ok"}, result["items"])
        self.assertTrue(result["ok"])
        items = self.by_key(result)
        self.assertIn("ключ работает", items["model"]["text"])
        self.assertEqual(items["source:notion"]["text"], "3 страницы")
        self.assertEqual((items["data"]["records"], items["data"]["pending"]), (1, 1))
        self.assertIn("Claude Code", items["mcp"]["text"])
        self.assertFalse(items["sync"]["running"])

    def test_fast_does_not_touch_the_network(self):
        self.healthy()
        self.models.side_effect = AssertionError("быстрая проверка пошла за списком моделей")
        self.source.answer = AssertionError("быстрая проверка пошла в источник")
        result = check.report(fast=True)
        self.assertTrue(result["ok"], result["items"])
        items = self.by_key(result)
        self.assertEqual(items["model"]["text"], "gpt-6-luna через SimpleClaw")
        self.assertIn("последняя синхронизация", items["source:notion"]["text"])

    def test_empty_install_answers_without_creating_anything(self):
        result = check.report(fast=True)
        items = self.by_key(result)
        self.assertFalse(result["ok"])
        self.assertEqual(items["setup"]["state"], "fail")
        self.assertEqual(items["setup"]["fix"]["command"], "brain serve --open")
        self.assertEqual((items["model"]["state"], items["model"]["fix"]["step"]), ("warn", "s-model"))
        self.assertEqual((items["data"]["state"], items["data"]["records"]), ("warn", 0))
        self.assertEqual(items["mcp"]["state"], "warn")
        self.assertIn("mcp add", items["mcp"]["fix"]["command"])
        self.assertFalse((self.tmp / "brain.db").exists())
        self.assertFalse(self.path.exists())

    def test_broken_config_is_one_failed_item(self):
        self.path.write_text("{не json")
        result = check.report()
        self.assertFalse(result["ok"])
        self.assertEqual([(i["key"], i["state"]) for i in result["items"]], [("setup", "fail")])
        self.assertIn("config.json не читается", result["items"][0]["text"])

    def test_failing_source_and_rejected_key(self):
        self.healthy()
        self.source.answer = RuntimeError("Notion вернул 401: токен не подходит")
        self.models.side_effect = RuntimeError("Провайдер вернул HTTP 401. Проверь API-ключ.")
        result = check.report()
        items = self.by_key(result)
        self.assertFalse(result["ok"])
        self.assertEqual((items["source:notion"]["state"], items["source:notion"]["fix"]["step"]), ("fail", "s-src"))
        self.assertIn("токен не подходит", items["source:notion"]["text"])
        self.assertEqual((items["model"]["state"], items["model"]["fix"]["step"]), ("fail", "s-model"))
        self.assertEqual(items["sync"]["state"], "ok")  # остальные пункты выполнены

    def test_unexpected_error_in_one_item_does_not_drop_the_rest(self):
        self.healthy()
        with mock.patch.object(check, "_data", side_effect=ZeroDivisionError("деление на ноль")):
            result = check.report(fast=True)
        items = self.by_key(result)
        self.assertEqual(items["data"]["state"], "fail")
        self.assertIn("деление на ноль", items["data"]["text"])
        self.assertEqual(len(result["items"]), 7)

    def test_secret_in_an_error_is_masked(self):
        self.healthy()
        self.source.answer = RuntimeError(f"отказ: token={KEY}")
        text = self.by_key(check.report())["source:notion"]["text"]
        self.assertNotIn(KEY, text)
        self.assertIn("отказ", text)

    def test_last_sync_error_shows_in_fast_mode(self):
        self.healthy()
        conn = db.connect(config.load()["db_path"])
        db.record_run(conn, "notion", "нет сети", 0, 0)
        conn.commit()
        conn.close()
        item = self.by_key(check.report(fast=True))["source:notion"]
        self.assertEqual(item["state"], "fail")
        self.assertIn("нет сети", item["text"])

    def test_sync_states(self):
        self.healthy()
        path = status_mod.status_path(config.load())
        sync = lambda: self.by_key(check.report(fast=True))["sync"]
        path.write_text(json.dumps({"state": "idle", "finished_at": "2026-01-01T00:00:00Z"}))
        self.assertEqual((sync()["state"], sync()["fix"]["command"]), ("warn", "brain sync"))
        path.write_text(json.dumps({"state": "summarize", "pid": os.getpid(), "progress": {"done": 3, "total": 9}}))
        running = sync()
        self.assertEqual((running["state"], running["running"]), ("ok", True))
        self.assertIn("пересказано 3 из 9", running["text"])
        path.write_text(json.dumps({"state": "error", "error": "диск переполнен", "finished_at": now_iso()}))
        self.assertEqual(sync()["state"], "fail")
        path.write_text(json.dumps({"state": "idle", "finished_at": now_iso()}))
        self.autostart_on = False
        off = sync()
        self.assertEqual((off["state"], off["fix"]["step"], off["autostart"]), ("warn", "s-auto", False))

    def test_update_states(self):
        self.healthy()
        version = lambda: self.by_key(check.report(fast=True))["update"]
        self.update = {"mode": "git", "behind": 3, "checked_at": now_iso()}
        self.assertEqual((version()["state"], version()["behind"], version()["fix"]["command"]),
                         ("warn", 3, "brain update"))
        self.update = {"mode": "archive"}
        self.assertEqual(version()["state"], "off")
        self.assertIn("из архива", version()["text"])
        self.update = {"mode": "unknown"}
        self.assertEqual(version()["state"], "off")

    def test_slow_item_gets_a_warning_instead_of_hanging(self):
        import threading
        self.healthy()
        release = threading.Event()
        self.addCleanup(release.set)
        self.source.check = lambda: release.wait(5) and "готово"
        with mock.patch.object(check, "NET_TIMEOUT", 0.2):
            item = self.by_key(check.report())["source:notion"]
        self.assertEqual(item["state"], "warn")
        self.assertIn("не ответил", item["text"])

    def test_hung_source_does_not_hold_the_process(self):
        # Отдельный процесс: зависший поток не должен держать ни вывод, ни выход.
        self.healthy()
        script = ("import sys, time; sys.path[:0] = [%r]\n"
                  "from brain import autostart, check, cli, connectors, llm_settings\n"
                  "class S:\n    name = source = 'notion'; title = 'Notion'\n    def check(self): time.sleep(30)\n"
                  "connectors.enabled = lambda cfg, only=None: [S()]\n"
                  "llm_settings.models = lambda p: {'models': ['gpt-6-luna']}\n"
                  "autostart.enabled = lambda: True\n"
                  "check.NET_TIMEOUT = 0.3\n"
                  "sys.exit(cli.main(['check']))") % str(ROOT)
        started = time.monotonic()
        done = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=20)
        self.assertLess(time.monotonic() - started, 10)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("! Notion: не ответил", done.stdout)

    def test_config_of_a_wrong_shape_is_one_failed_item(self):
        for text in ("[]", '{"sources": {"kimi": null}}', '{"llm": []}'):
            self.path.write_text(text)
            result = check.report(fast=True)
            self.assertEqual([(i["key"], i["state"]) for i in result["items"]], [("setup", "fail")], text)

    def test_panel_notices_config_broken_after_start(self):
        self.healthy()
        cfg = config.load()
        self.path.write_text("{не json")
        conn = db.connect(cfg["db_path"])
        self.addCleanup(conn.close)
        self.assertEqual([(i["key"], i["state"]) for i in check.panel(cfg, conn)["items"]], [("setup", "fail")])

    def test_broken_or_busy_database_is_a_failed_item(self):
        self.healthy()
        Path(config.load()["db_path"]).write_bytes(b"not a database at all" * 100)
        for suffix in ("-wal", "-shm"):
            Path(config.load()["db_path"] + suffix).unlink() if Path(config.load()["db_path"] + suffix).exists() else None
        items = self.by_key(check.report(fast=True))
        self.assertEqual(items["data"]["state"], "fail")
        self.assertIn("не открывается", items["data"]["text"])
        self.assertIn("Не удаляй", items["data"]["fix"]["text"])
        self.assertEqual((items["mcp"]["state"], items["sync"]["state"]), ("off", "ok"))
        with mock.patch.object(db, "connect", side_effect=sqlite3.OperationalError("database is locked")):
            self.assertIn("занята", self.by_key(check.report(fast=True))["data"]["text"])

    def test_provider_without_a_model_list_is_not_a_failure(self):
        self.healthy()
        self.models.side_effect = llm_settings.NoModelList("Провайдер вернул HTTP 404.")
        result = check.report()
        self.assertEqual(self.by_key(result)["model"]["state"], "warn")
        self.assertTrue(result["ok"])

    def test_default_source_nobody_chose_is_off(self):
        self.configure()
        self.source.answer = RuntimeError("ничего не найдено в ~/.kimi")
        self.assertEqual(self.by_key(check.report())["source:notion"]["state"], "off")
        self.configure(sources={"notion": {"enabled": True}})
        self.assertEqual(self.by_key(check.report())["source:notion"]["state"], "fail")

    def test_interrupted_sync_is_named(self):
        self.healthy()
        status_mod.status_path(config.load()).write_text(json.dumps({"state": "sync", "pid": 999999}))
        item = self.by_key(check.report(fast=True))["sync"]
        self.assertEqual((item["state"], item["running"]), ("warn", False))
        self.assertIn("прервалась", item["text"])

    def test_failed_update_check_is_named(self):
        self.healthy()
        self.update = {"mode": "unknown", "tried_at": now_iso()}
        self.assertIn("проверить не вышло", self.by_key(check.report(fast=True))["update"]["text"])

    def run_cli(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli.main(["check", *argv])
        return code, out.getvalue()

    def test_command_prints_lines_and_returns_code(self):
        self.healthy()
        code, text = self.run_cli()
        self.assertEqual(code, 0)
        self.assertIn("✓ Notion: 3 страницы", text)
        self.assertTrue(text.rstrip().endswith("Всё работает."))
        self.autostart_on = False
        code, text = self.run_cli("--fast")
        self.assertEqual(code, 0)  # предупреждение — не отказ
        self.assertIn("! Синхронизация", text)
        self.assertIn("    команда: brain autostart on", text)
        self.assertTrue(text.rstrip().endswith("Работает, но есть на что посмотреть."))

    def test_command_json_and_failure_code(self):
        code, text = self.run_cli("--fast", "--json")
        self.assertEqual(code, 1)
        data = json.loads(text)
        self.assertFalse(data["ok"])
        self.assertEqual(data["items"][0]["key"], "setup")

    def test_command_survives_broken_config(self):
        self.path.write_text("{не json")
        code, text = self.run_cli()
        self.assertEqual(code, 1)
        self.assertIn("✗ Настройка: config.json не читается", text)


if __name__ == "__main__":
    unittest.main()
