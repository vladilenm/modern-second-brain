"""Есть ли новая версия: раз в сутки сверяемся с удалённой веткой и пишем data/update.json.

Обновляет код человек сам — командой brain update. Здесь только «на сколько коммитов мы отстали».
Установка из архива (без .git) не проверяется.
"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Optional

from . import config
from .timeutil import age_days, now_iso

FETCH_TIMEOUT = 30
EVERY_DAYS = 1.0


def path(cfg: dict) -> Path:
    return Path(cfg["db_path"]).expanduser().parent / "update.json"


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    # GIT_TERMINAL_PROMPT=0: закрытый репозиторий без доступа отвечает ошибкой, а не ждёт пароль.
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=FETCH_TIMEOUT,
                          env=dict(os.environ, GIT_TERMINAL_PROMPT="0"))


def _write(cfg: dict, behind: int) -> dict:
    data = {"checked_at": now_iso(), "behind": behind}
    target = path(cfg)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        os.replace(tmp, target)
    except OSError:
        pass
    return data


def refresh(cfg: dict, root: Path = config.ROOT) -> Optional[dict]:
    """Скачать сведения об удалённой ветке (рабочую папку не трогает) и посчитать отставание.
    None — проверить не получилось: нет .git, у ветки нет удалённой, нет сети или доступа."""
    if not (Path(root) / ".git").exists():
        return None
    try:
        upstream = _git(root, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
        if upstream.returncode != 0:
            return None
        remote, _, branch = upstream.stdout.strip().partition("/")
        if _git(root, "fetch", "--quiet", remote, branch).returncode != 0:
            return None
        count = _git(root, "rev-list", "--count", "HEAD..@{u}")
        if count.returncode != 0:
            return None
        behind = int(count.stdout.strip())
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None
    return _write(cfg, behind)


def state(cfg: dict, root: Path = config.ROOT) -> dict:
    """mode: git — проверяли (behind, checked_at); unknown — ещё нет; archive — поставлено без git."""
    if not (Path(root) / ".git").exists():
        return {"mode": "archive"}
    try:
        data = json.loads(path(cfg).read_text(encoding="utf-8"))
        return {"mode": "git", "behind": max(0, int(data["behind"])), "checked_at": str(data["checked_at"])}
    except (OSError, ValueError, KeyError, TypeError):
        return {"mode": "unknown"}


def refresh_if_due(cfg: dict, root: Path = config.ROOT) -> Optional[dict]:
    """Из brain sync: не чаще раза в сутки. BRAIN_NO_UPDATE_CHECK выключает проверку (тесты, свои сборки)."""
    if os.environ.get("BRAIN_NO_UPDATE_CHECK"):
        return None
    current = state(cfg, root)
    if current["mode"] == "archive":
        return None
    if current["mode"] == "git" and age_days(current["checked_at"]) < EVERY_DAYS:
        return None
    return refresh(cfg, root)


def mark_current(cfg: dict) -> None:
    """После успешного brain update: отставания нет."""
    _write(cfg, 0)
