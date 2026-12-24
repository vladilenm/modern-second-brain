"""Есть ли новая версия: раз в сутки сверяемся с удалённой веткой и пишем data/update.json.

Обновляет код человек сам — командой brain update. Здесь только «на сколько коммитов мы отстали».
Установка из архива (без .git) не проверяется.
"""
from __future__ import annotations

import json
import os
import signal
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
    """Закрытый репозиторий без доступа отвечает ошибкой, а не спрашивает пароль: ни в терминале, ни окном.
    Своя группа процессов — чтобы по тайм-ауту завершить и git-remote-https, а не только сам git."""
    cmd = ["git", "-C", str(root), *args]
    proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            start_new_session=True, env=dict(os.environ, GIT_TERMINAL_PROMPT="0",
                                                             GIT_ASKPASS="/usr/bin/false",
                                                             SSH_ASKPASS="/usr/bin/false"))
    try:
        out, err = proc.communicate(timeout=FETCH_TIMEOUT)
    except subprocess.TimeoutExpired:
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(proc.pid, sig)
                proc.communicate(timeout=2)
                break
            except subprocess.TimeoutExpired:
                continue
            except OSError:
                break
        raise
    return subprocess.CompletedProcess(cmd, proc.returncode, out, err)


def _head(root: Path) -> Optional[str]:
    """Коммит рабочей копии — чтением файлов, без процесса: state() зовёт каждый /api/status."""
    git = Path(root) / ".git"
    try:
        head = (git / "HEAD").read_text(encoding="utf-8").strip()
        if not head.startswith("ref: "):
            return head or None
        ref = head[len("ref: "):]
        if (git / ref).is_file():
            return (git / ref).read_text(encoding="utf-8").strip() or None
        for line in (git / "packed-refs").read_text(encoding="utf-8").splitlines():
            if line.endswith(" " + ref):
                return line.split(" ", 1)[0]
    except (OSError, UnicodeError):
        pass
    return None


def _read(cfg: dict) -> dict:
    try:
        data = json.loads(path(cfg).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write(cfg: dict, **fields) -> dict:
    """Дописать поля: checked_at, behind, head — удачная проверка; tried_at, tried_head — последняя попытка."""
    data = dict(_read(cfg), **fields)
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
    return _write(cfg, checked_at=now_iso(), behind=behind, head=_head(root))


def state(cfg: dict, root: Path = config.ROOT) -> dict:
    """mode: git — проверяли (behind, checked_at); archive — поставлено без git; unknown — ещё не проверяли,
    проверить не вышло (есть tried_at) или код с тех пор обновили в обход brain update."""
    if not (Path(root) / ".git").exists():
        return {"mode": "archive"}
    data = _read(cfg)
    try:
        if data.get("head") == _head(root):
            return {"mode": "git", "behind": max(0, int(data["behind"])), "checked_at": str(data["checked_at"])}
    except (ValueError, KeyError, TypeError):
        pass
    tried = data.get("tried_at")
    return {"mode": "unknown", "tried_at": tried} if tried and data.get("tried_head") == _head(root) else {"mode": "unknown"}


def refresh_if_due(cfg: dict, root: Path = config.ROOT) -> Optional[dict]:
    """Из brain sync: не чаще раза в сутки, считая и неудачные попытки (сменился код — можно сразу).
    BRAIN_NO_UPDATE_CHECK выключает проверку (тесты, свои сборки)."""
    if os.environ.get("BRAIN_NO_UPDATE_CHECK"):
        return None
    if not (Path(root) / ".git").exists():
        return None
    data = _read(cfg)
    head = _head(root)
    if data.get("tried_at") and data.get("tried_head") == head and age_days(str(data["tried_at"])) < EVERY_DAYS:
        return None
    _write(cfg, tried_at=now_iso(), tried_head=head)
    return refresh(cfg, root)


def mark_current(cfg: dict, root: Path = config.ROOT) -> None:
    """После успешного brain update: отставания нет."""
    _write(cfg, checked_at=now_iso(), behind=0, head=_head(root))
