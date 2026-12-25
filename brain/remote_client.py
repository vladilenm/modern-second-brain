"""Копия базы на своём сервере, сторона Mac: подготовка (setup) и отправка разницы (push).

Все соединения начинает Mac. Спека: docs/superpowers/specs/2026-12-25-remote-design.md.
"""
from __future__ import annotations

import fcntl
import gzip
import json
import os
import secrets
import sqlite3
import time
from contextlib import contextmanager
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable, Dict, List, Optional
from urllib.parse import urlsplit

from . import config, mirror, oauth, secret_store
from .timeutil import now_iso

SERVICE = "brain-remote"
BATCH_CHARS = 1_000_000
DELETE_AT_ONCE = 200  # удаление с затиранием медленное: пачка должна успеть за TIMEOUT и на слабом сервере
TIMEOUT = 180
MIN_PASSWORD = 12
REFUSED = "номер факта или тема не подошли; причина — в журнале синхронизации на Mac"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):  # ключ уходит только на тот адрес, который назвал человек
        return None


def clean_url(url: str) -> str:
    parts = urlsplit((url or "").strip().rstrip("/"))
    local = parts.scheme == "http" and parts.hostname in oauth.LOOPBACK
    if not (parts.scheme == "https" or local) or not parts.hostname or parts.path or parts.query or parts.username:
        raise ValueError("нужен адрес вида https://brain.example.ru, без пути")
    if parts.scheme == "https" and parts.port not in (None, 443):
        raise ValueError("нужен обычный адрес без порта: Claude подключается только к 443")
    return f"{parts.scheme}://{parts.netloc}"


def folder(cfg: dict) -> Path:
    return Path(cfg["db_path"]).expanduser().parent / "remote"


def server_env(url: str, password: str, key: str) -> str:
    """Настройки сервера: только отпечатки, самих секретов здесь нет."""
    minutes = -(time.altzone if time.localtime().tm_isdst > 0 else time.timezone) // 60
    sign, hours, rest = ("+" if minutes >= 0 else "-"), abs(minutes) // 60, abs(minutes) % 60
    tz = f"<{sign}{hours:02d}{rest:02d}>{'-' if minutes >= 0 else '+'}{hours}:{rest:02d}"
    return (f"BRAIN_DOMAIN={urlsplit(url).hostname}\nBRAIN_URL={url}\nBRAIN_PASSWORD_HASH={oauth.hash_password(password)}\n"
            f"BRAIN_SYNC_KEY_HASH={oauth.sha(key)}\nTZ={tz}\n")


def setup(cfg: dict, url: str, password: str) -> Path:
    url = clean_url(url)
    if len(password) < MIN_PASSWORD:
        raise ValueError(f"пароль короче {MIN_PASSWORD} знаков: он защищает всю базу, возьми фразу из нескольких слов")
    account = urlsplit(url).netloc
    try:
        key = secret_store.get(SERVICE, account)
    except RuntimeError:
        key = secrets.token_urlsafe(32)
        secret_store.put(SERVICE, account, key)
    path = folder(cfg) / "server.env"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as out:
        out.write(server_env(url, password, key))
    raw = config.read_raw()
    raw.setdefault("remote", {})["url"] = url
    config.write_raw(raw)
    return path


def enable(on: bool) -> None:
    raw = config.read_raw()
    raw.setdefault("remote", {})["enabled"] = on
    config.write_raw(raw)


class Server:
    def __init__(self, url: str, key: Optional[str] = None):
        self.url = clean_url(url)
        self.key = key or secret_store.get(SERVICE, urlsplit(self.url).netloc)
        self.open = urllib.request.build_opener(_NoRedirect).open

    def post(self, path: str, body: dict) -> dict:
        req = urllib.request.Request(self.url + path, gzip.compress(json.dumps(body, ensure_ascii=False).encode("utf-8"), 6), {
            "Authorization": "Bearer " + self.key, "Content-Type": "application/json", "Content-Encoding": "gzip", "User-Agent": "brain"})
        try:
            with self.open(req, timeout=TIMEOUT) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            try:
                reason = json.loads(exc.read().decode("utf-8"))["error"]
            except (ValueError, KeyError, TypeError):
                reason = "неожиданный ответ"
            if exc.code == 409:
                raise mirror.WrongBase(reason) from None
            raise RuntimeError(f"сервер с копией: {exc.code}, {reason}") from None
        except (OSError, ValueError) as exc:
            raise RuntimeError(f"сервер с копией не отвечает: {getattr(exc, 'reason', exc)}") from None


@contextmanager
def alone(cfg: dict, wait: float = 60):
    """Одна отправка за раз: launchd и ручная вместе вернули бы на сервер только что закрытое."""
    path = folder(cfg) / "push.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as lock:
        until = time.monotonic() + wait
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() > until:
                    raise RuntimeError("другая отправка ещё идёт") from None
                time.sleep(0.2)
        yield


def fresh(cfg: dict) -> dict:
    """Что закрыто, решает config.json на сейчас: синхронизация могла начаться до того, как источник закрыли."""
    now = config.load()
    return dict(cfg, remote=now["remote"], sources=now["sources"])


def take(conn: sqlite3.Connection, state: dict, log: Callable[[str], None]) -> List[dict]:
    """Применить записанное с телефона. Подробности остаются здесь: в них бывают тексты и темы, которых на сервере быть не должно."""
    results = []
    for op in state["inbox"]:
        ok, text = mirror.apply_op(conn, op)
        results.append({"id": op["id"], "ok": ok, "result": "применено" if ok else REFUSED})
        log(("с телефона: " if ok else "с телефона, не принято: ") + text)
    return results


def wipe(conn: sqlite3.Connection, cfg: dict, server: "Server", log: Callable[[str], None] = print) -> None:
    """Стереть копию. Сначала выключаем отправку, иначе следующая синхронизация залила бы всё обратно."""
    enable(False)
    with alone(cfg):  # идущая отправка закончится раньше, чем мы сотрём
        take(conn, server.post("/sync/state", {"base": mirror.base_id(conn), "replace": True}), log)
        server.post("/sync/wipe", {})


def push(conn: sqlite3.Connection, cfg: dict, server: Server, replace: bool = False, log: Callable[[str], None] = print) -> dict:
    """Забрать записанное с телефона, применить, отправить разницу. Оборвалось посередине — следующий раз продолжит."""
    base = mirror.base_id(conn)
    state = server.post("/sync/state", {"base": base, "replace": replace})
    results = take(conn, state, log)
    rows, there = mirror.snapshot(conn, cfg), state["hashes"]
    head = {"base": base, "replace": replace}
    gone = {t: [k for k in keys if k not in rows.get(t, {})] for t, keys in there.items()}
    removed = sum(map(len, gone.values()))
    for table in reversed(list(gone)):  # сначала убрать закрытое: оборвётся дальше — лишнего там уже нет
        for i in range(0, len(gone[table]), DELETE_AT_ONCE):
            server.post("/sync/apply", dict(head, delete={table: gone[table][i:i + DELETE_AT_ONCE]}))
    batch: Dict[str, List[dict]] = {}
    size = sent = 0
    for table, items in rows.items():
        for key, row in items.items():
            if there.get(table, {}).get(key) == mirror.row_hash(row):
                continue
            batch.setdefault(table, []).append(row)
            size += sum(len(v) for v in row.values() if isinstance(v, str)) + 200
            sent += 1
            if size > BATCH_CHARS:
                server.post("/sync/apply", dict(head, upsert=batch))
                batch, size = {}, 0
    server.post("/sync/apply", dict(head, upsert=batch, meta=mirror.meta(cfg), final=True))
    if results:  # после фактов: иначе при обрыве запись с телефона на время пропала бы из обзора
        server.post("/sync/settle", {"results": results})
    return {"sent": sent, "removed": removed, "applied": sum(r["ok"] for r in results), "refused": sum(not r["ok"] for r in results),
            "records": len(rows["records"]), "facts": len(rows["facts"]),
            "kept_here": conn.execute("SELECT COUNT(*) FROM facts").fetchone()[0] - len(rows["facts"])}


def after_sync(conn: sqlite3.Connection, cfg: dict, log: Callable[[str], None] = print) -> None:
    """В конце brain sync. Сервер недоступен — не ошибка синхронизации: отметка для brain remote status."""
    if not (cfg["remote"]["enabled"] and cfg["remote"]["url"]) or cfg.get("demo"):
        return
    try:
        with alone(cfg):
            cfg = fresh(cfg)
            if not cfg["remote"]["enabled"]:
                return
            result = push(conn, cfg, Server(cfg["remote"]["url"]), log=log)
        note(cfg, None, result)
        log(f"копия на сервере: отправлено {result['sent']}, удалено {result['removed']}")
    except Exception as exc:  # noqa: BLE001 — копия не должна мешать главной базе
        if conn.in_transaction:
            conn.rollback()
        note(cfg, str(exc), None)
        log(f"копия на сервере не обновилась: {exc}")


def note(cfg: dict, error: Optional[str], result: Optional[dict]) -> None:
    path = folder(cfg) / "status.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    old = last(cfg)
    now = now_iso()
    path.write_text(json.dumps({"tried_at": now, "ok_at": old.get("ok_at") if error else now, "error": error,
                                "last": result or old.get("last")}, ensure_ascii=False), encoding="utf-8")


def last(cfg: dict) -> dict:
    try:
        return json.loads((folder(cfg) / "status.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
