"""Сообщение об обновлении: отставание от удалённой ветки в data/update.json."""
from __future__ import annotations

import json
import os
import shutil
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
from brain import cli, update  # noqa: E402
from brain import sync as sync_mod  # noqa: E402

GIT = ["git", "-c", "user.name=test", "-c", "user.email=test@example.com", "-c", "commit.gpgsign=false"]


class UpdateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.origin = self.tmp / "origin"
        self.origin.mkdir()
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.origin)], check=True)
        self.commit("первый")
        # Как install.sh: неглубокая копия одной ветки. file:// — иначе git не сделает её неглубокой.
        self.root = self.tmp / "brain"
        subprocess.run(["git", "clone", "-q", "--depth", "1", "--branch", "main",
                        "file://" + str(self.origin), str(self.root)], check=True)
        self.cfg = {"db_path": str(self.tmp / "data" / "brain.db")}

    def commit(self, text: str) -> None:
        (self.origin / "file.txt").write_text(text)
        subprocess.run(GIT + ["-C", str(self.origin), "add", "."], check=True)
        subprocess.run(GIT + ["-C", str(self.origin), "commit", "-qm", text], check=True)

    def head(self) -> str:
        return subprocess.run(["git", "-C", str(self.root), "rev-parse", "HEAD"], capture_output=True,
                              text=True, check=True).stdout.strip()

    def test_before_the_first_check_state_is_unknown(self):
        self.assertEqual(update.state(self.cfg, self.root), {"mode": "unknown"})

    def test_fresh_copy_is_not_behind(self):
        self.assertEqual(update.refresh(self.cfg, self.root)["behind"], 0)
        state = update.state(self.cfg, self.root)
        self.assertEqual((state["mode"], state["behind"]), ("git", 0))
        self.assertTrue(state["checked_at"].endswith("Z"))

    def test_counts_new_commits_without_touching_the_working_copy(self):
        before = self.head()
        self.commit("второй")
        self.commit("третий")
        self.assertEqual(update.refresh(self.cfg, self.root)["behind"], 2)
        self.assertEqual(self.head(), before)
        self.assertEqual((self.root / "file.txt").read_text(), "первый")

    def test_folder_without_git_is_an_archive(self):
        plain = self.tmp / "plain"
        plain.mkdir()
        self.assertEqual(update.state(self.cfg, plain), {"mode": "archive"})
        self.assertIsNone(update.refresh(self.cfg, plain))
        self.assertIsNone(update.refresh_if_due(self.cfg, plain))
        self.assertFalse(update.path(self.cfg).exists())

    def test_failed_fetch_keeps_the_previous_state(self):
        self.commit("второй")
        update.refresh(self.cfg, self.root)
        saved = update.path(self.cfg).read_text()
        shutil.rmtree(self.origin)  # нет сети или закрыли доступ
        self.assertIsNone(update.refresh(self.cfg, self.root))
        self.assertEqual(update.path(self.cfg).read_text(), saved)
        self.assertEqual(update.state(self.cfg, self.root)["behind"], 1)

    def test_branch_without_upstream_is_not_checked(self):
        subprocess.run(["git", "-C", str(self.root), "checkout", "-q", "-b", "local"], check=True)
        self.assertIsNone(update.refresh(self.cfg, self.root))

    def test_refresh_if_due_runs_once_a_day(self):
        with mock.patch.dict(os.environ, {"BRAIN_NO_UPDATE_CHECK": ""}):
            self.assertIsNotNone(update.refresh_if_due(self.cfg, self.root))
            self.assertIsNone(update.refresh_if_due(self.cfg, self.root))  # сутки не прошли
            data = json.loads(update.path(self.cfg).read_text())
            data["checked_at"] = data["tried_at"] = "2026-01-01T00:00:00Z"
            update.path(self.cfg).write_text(json.dumps(data))
            self.assertIsNotNone(update.refresh_if_due(self.cfg, self.root))

    def test_failed_attempt_is_not_repeated_the_same_day(self):
        shutil.rmtree(self.origin)
        with mock.patch.dict(os.environ, {"BRAIN_NO_UPDATE_CHECK": ""}), \
                mock.patch.object(update, "refresh", wraps=update.refresh) as tried:
            for _ in range(3):
                self.assertIsNone(update.refresh_if_due(self.cfg, self.root))
        self.assertEqual(tried.call_count, 1)
        state = update.state(self.cfg, self.root)
        self.assertEqual(state["mode"], "unknown")
        self.assertTrue(state["tried_at"])

    def test_pull_past_brain_update_drops_the_old_count(self):
        # Повторный install.sh или git pull руками: прежнее отставание уже неправда, проверяем заново.
        self.commit("второй")
        with mock.patch.dict(os.environ, {"BRAIN_NO_UPDATE_CHECK": ""}):
            self.assertEqual(update.refresh_if_due(self.cfg, self.root)["behind"], 1)
            subprocess.run(["git", "-C", str(self.root), "pull", "-q", "--ff-only"], check=True)
            self.assertEqual(update.state(self.cfg, self.root), {"mode": "unknown"})
            self.assertEqual(update.refresh_if_due(self.cfg, self.root)["behind"], 0)

    def test_head_is_read_from_packed_refs_too(self):
        subprocess.run(["git", "-C", str(self.root), "pack-refs", "--all"], check=True)
        self.assertEqual(update._head(self.root), self.head())

    def test_timeout_stops_git_with_its_helpers(self):
        # git сам запускает git-remote-https: после тайм-аута не должен остаться никто из группы.
        fake = self.tmp / "bin"
        fake.mkdir()
        (fake / "git").write_text(f"#!/bin/sh\nsleep 30 &\necho $! > {self.tmp}/child\nwait\n")
        (fake / "git").chmod(0o755)
        with mock.patch.dict(os.environ, {"PATH": f"{fake}:{os.environ['PATH']}"}), \
                mock.patch.object(update, "FETCH_TIMEOUT", 0.5):
            self.assertIsNone(update.refresh(self.cfg, self.root))
        child = int((self.tmp / "child").read_text())
        for _ in range(20):
            if subprocess.run(["ps", "-p", str(child)], capture_output=True).returncode:
                break
            time.sleep(0.1)
        else:
            self.fail("помощник git остался жить")

    def test_refresh_if_due_can_be_switched_off(self):
        with mock.patch.dict(os.environ, {"BRAIN_NO_UPDATE_CHECK": "1"}):
            self.assertIsNone(update.refresh_if_due(self.cfg, self.root))
        self.assertFalse(update.path(self.cfg).exists())

    def test_mark_current_resets_the_count(self):
        self.commit("второй")
        update.refresh(self.cfg, self.root)
        update.mark_current(self.cfg, self.root)
        self.assertEqual(update.state(self.cfg, self.root)["behind"], 0)

    def test_broken_file_is_unknown(self):
        update.path(self.cfg).parent.mkdir(parents=True)
        update.path(self.cfg).write_text("{не json")
        self.assertEqual(update.state(self.cfg, self.root), {"mode": "unknown"})


class SyncChecksForUpdateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        (self.tmp / "config.json").write_text("{}")
        env = mock.patch.dict(os.environ, {"BRAIN_DB": str(self.tmp / "brain.db"),
                                           "BRAIN_CONFIG": str(self.tmp / "config.json")})
        env.start()
        self.addCleanup(env.stop)

    def sync(self, check) -> int:
        with mock.patch.object(sync_mod, "sync", return_value={}), \
                mock.patch.object(update, "refresh_if_due", check), \
                mock.patch("sys.stdout"):
            return cli.main(["sync", "--no-summarize"])

    def test_sync_asks_for_update_state_at_the_end(self):
        check = mock.Mock(return_value=None)
        self.assertEqual(self.sync(check), 0)
        self.assertEqual(check.call_count, 1)
        self.assertEqual(check.call_args[0][0]["db_path"], str(self.tmp / "brain.db"))

    def test_failed_check_does_not_fail_the_sync(self):
        self.assertEqual(self.sync(mock.Mock(side_effect=RuntimeError("git сломан"))), 0)


if __name__ == "__main__":
    unittest.main()
