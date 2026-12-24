"""Установка: install.sh во временную папку из локального репозитория и bin/brain через ссылку."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GIT = ["git", "-c", "user.name=test", "-c", "user.email=test@example.com"]


@unittest.skipUnless(sys.platform == "darwin", "установщик только для macOS")
class InstallTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.repo = self.tmp / "repo"
        (self.repo / "brain").mkdir(parents=True)
        (self.repo / "bin").mkdir()
        (self.repo / "brain" / "cli.py").write_text("# заглушка\n")
        (self.repo / "bin" / "brain").write_text("#!/bin/sh\necho brain\n")
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.repo)], check=True)
        subprocess.run(GIT + ["-C", str(self.repo), "add", "."], check=True)
        subprocess.run(GIT + ["-C", str(self.repo), "commit", "-qm", "init"], check=True)

    def install(self, target=None, open_panel=False):
        env = dict(os.environ, HOME=str(self.home), BRAIN_REPO=str(self.repo), BRAIN_NO_TTY="1",
                   BRAIN_HOME=str(target or self.home / "brain"), BRAIN_BIN_DIR=str(self.home / ".local" / "bin"))
        if not open_panel:
            env["BRAIN_NO_SETUP"] = "1"
        return subprocess.run(["sh", str(ROOT / "install.sh")], env=env, capture_output=True, text=True, timeout=60)

    def test_fresh_install_then_update(self):
        first = self.install()
        self.assertEqual(first.returncode, 0, first.stderr)
        target = self.home / "brain"
        self.assertTrue((target / "brain" / "cli.py").exists())
        link = self.home / ".local" / "bin" / "brain"
        self.assertEqual(os.readlink(link), str(target / "bin" / "brain"))
        self.assertIn("export PATH", first.stdout)  # без терминала профиль не правится, строка печатается
        self.assertFalse((self.home / ".zprofile").exists())
        self.assertEqual([p.name for p in self.home.iterdir() if p.name.startswith(".brain-install")], [])
        second = self.install()
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertIn("Обновляю", second.stdout)

    def test_last_step_builds_menubar_and_opens_setup_in_browser(self):
        # Заглушки: сборка значка отмечает себя, brain записывает свои аргументы — сервер панели в фоне.
        (self.repo / "menubar").mkdir()
        build = self.repo / "menubar" / "build.sh"
        build.write_text('#!/bin/sh\ntouch "$HOME/menubar-built"\n')
        build.chmod(0o755)
        (self.repo / "bin" / "brain").write_text('#!/bin/sh\necho "$@" > "$HOME/brain-args"\n')
        (self.repo / "bin" / "brain").chmod(0o755)
        subprocess.run(GIT + ["-C", str(self.repo), "add", "."], check=True)
        subprocess.run(GIT + ["-C", str(self.repo), "commit", "-qm", "stubs"], check=True)
        result = self.install(open_panel=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.home / "menubar-built").exists())
        args = self.home / "brain-args"
        for _ in range(50):  # сервер панели запускается в фоне
            if args.exists():
                break
            time.sleep(0.1)
        self.assertEqual(args.read_text().strip(), "serve --open")
        self.assertIn("настройку в браузере", result.stdout)

    def test_menubar_failure_does_not_stop_install(self):
        (self.repo / "menubar").mkdir()
        build = self.repo / "menubar" / "build.sh"
        build.write_text("#!/bin/sh\nexit 1\n")
        build.chmod(0o755)
        subprocess.run(GIT + ["-C", str(self.repo), "add", "."], check=True)
        subprocess.run(GIT + ["-C", str(self.repo), "commit", "-qm", "broken build"], check=True)
        result = self.install(open_panel=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Значок собрать не получилось", result.stdout)

    def test_refuses_foreign_folder(self):
        (self.home / "brain").mkdir()
        (self.home / "brain" / "мои-файлы.txt").write_text("не трогать")
        result = self.install()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("это не второй мозг", result.stderr)
        self.assertTrue((self.home / "brain" / "мои-файлы.txt").exists())

    def test_refuses_protected_folders(self):
        result = self.install(self.home / "Documents" / "brain")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Документы", result.stderr)

    def unpacked(self, where: Path) -> Path:
        """Папка с кодом как из архива: без .git, со своим install.sh."""
        folder = where / "second-brain"
        shutil.copytree(self.repo, folder, ignore=shutil.ignore_patterns(".git"))
        shutil.copy(ROOT / "install.sh", folder / "install.sh")
        return folder

    def install_here(self, folder: Path):
        env = {k: v for k, v in os.environ.items() if k not in ("BRAIN_HOME", "BRAIN_REPO")}
        env.update(HOME=str(self.home), BRAIN_NO_TTY="1", BRAIN_NO_SETUP="1",
                   BRAIN_REPO=str(self.tmp / "нет-такого-репозитория"), BRAIN_BIN_DIR=str(self.home / ".local" / "bin"))
        return subprocess.run(["sh", str(folder / "install.sh")], env=env, capture_output=True, text=True, timeout=60)

    def test_unpacked_folder_is_installed_in_place(self):
        folder = self.unpacked(self.home)
        result = self.install_here(folder)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Ставлю из этой папки", result.stdout)
        self.assertEqual(os.readlink(self.home / ".local" / "bin" / "brain"), str(folder / "bin" / "brain"))
        self.assertFalse((self.home / "brain").exists())  # ничего не скачивалось
        self.assertFalse((folder / ".git").exists())
        again = self.install_here(folder)  # повторный запуск из той же папки
        self.assertEqual(again.returncode, 0, again.stderr)

    def test_unpacked_folder_in_downloads_is_refused(self):
        (self.home / "Downloads").mkdir()
        result = self.install_here(self.unpacked(self.home / "Downloads"))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Перенеси её, например в ~/brain", result.stderr)
        self.assertFalse((self.home / ".local" / "bin" / "brain").exists())

    def test_link_to_the_script_still_installs_in_place(self):
        folder = self.unpacked(self.home)
        os.symlink(folder / "install.sh", self.home / "install.sh")
        (folder / "bin" / "brain").chmod(0o644)  # архив потерял права на запуск
        env = {k: v for k, v in os.environ.items() if k not in ("BRAIN_HOME", "BRAIN_REPO")}
        env.update(HOME=str(self.home), BRAIN_NO_TTY="1", BRAIN_NO_SETUP="1", CDPATH=str(self.tmp),
                   BRAIN_REPO=str(self.tmp / "нет-такого-репозитория"), BRAIN_BIN_DIR=str(self.home / "b"))
        result = subprocess.run(["sh", "install.sh"], cwd=self.home, env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Ставлю из этой папки", result.stdout)
        self.assertTrue(os.access(folder / "bin" / "brain", os.X_OK))

    def test_link_into_downloads_is_refused(self):
        (self.home / "Downloads").mkdir()
        folder = self.unpacked(self.home / "Downloads")
        os.symlink(folder, self.home / "brain-link")
        result = self.install_here(self.home / "brain-link")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Перенеси её", result.stderr)

    def test_explicit_target_still_downloads(self):
        # BRAIN_HOME задан — скрипт, запущенный из папки проекта, клонирует, как и раньше.
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Скачиваю", result.stdout)

    def test_script_runs_only_when_fully_downloaded(self):
        # curl | sh: оборванная загрузка не должна выполнить обрезанный скрипт — всё в main, вызов в последней строке.
        lines = [l for l in (ROOT / "install.sh").read_text(encoding="utf-8").splitlines() if l.strip()]
        self.assertEqual(lines[-1], 'main "$@"')
        self.assertIn("main() {", lines)

    def test_script_syntax(self):
        subprocess.run(["sh", "-n", str(ROOT / "install.sh")], check=True)
        if shutil.which("shellcheck"):
            subprocess.run(["shellcheck", "-s", "sh", str(ROOT / "install.sh")], check=True)


class RepoHygieneTests(unittest.TestCase):
    """В том, что ставится людям, нет путей и меток автора. Прежнюю метку знает только autostart.py — чтобы снять её."""
    PATTERNS = ("/Users/vladilen", "com.vladilen")
    DOCS = ("README.md", "SETUP.md", "docs/sources.md", "docs/development.md")

    def shipped(self):
        return subprocess.run(["git", "-C", str(ROOT), "ls-files", "bin", "brain", "menubar", "install.sh",
                               "config.example.json", *self.DOCS],
                              capture_output=True, text=True, check=True).stdout.split()

    def test_docs_point_to_panel_not_old_wizard(self):
        found = [name for name in self.DOCS if "brain setup" in (ROOT / name).read_text(encoding="utf-8")]
        self.assertEqual(found, [])
        self.assertIn("Никогда не проси ключи, пароли и токены в чате", (ROOT / "SETUP.md").read_text(encoding="utf-8"))

    def test_no_personal_paths(self):
        files = self.shipped()
        found = []
        for name in files:
            if name in ("brain/autostart.py", "brain/web/graph-vendor.js"):
                continue
            text = (ROOT / name).read_text(encoding="utf-8", errors="ignore")
            found += [f"{name}: {p}" for p in self.PATTERNS if p in text]
        self.assertEqual(found, [])


class LauncherTests(unittest.TestCase):
    def test_brain_works_through_symlink(self):
        tmp = Path(tempfile.mkdtemp())
        (tmp / "bin").mkdir()
        os.symlink(ROOT / "bin" / "brain", tmp / "bin" / "brain")
        # Из чужой папки: python -m ищет модули и в текущей, из корня проекта тест прошёл бы и без исправления.
        result = subprocess.run([str(tmp / "bin" / "brain"), "--help"], capture_output=True, text=True, timeout=30,
                                cwd=tmp)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("autostart", result.stdout)

    def test_brain_ignores_other_copy_in_current_folder(self):
        """Запуск из папки с другой копией проекта не должен брать её код и её config.json."""
        tmp = Path(tempfile.mkdtemp())
        (tmp / "brain").mkdir()
        (tmp / "brain" / "__init__.py").write_text("")
        (tmp / "brain" / "cli.py").write_text("print('ЧУЖАЯ КОПИЯ')\ndef main():\n    return 0\n")
        result = subprocess.run([str(ROOT / "bin" / "brain"), "--help"], capture_output=True, text=True, timeout=30,
                                cwd=tmp)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("ЧУЖАЯ КОПИЯ", result.stdout)
        self.assertIn("autostart", result.stdout)


if __name__ == "__main__":
    unittest.main()
