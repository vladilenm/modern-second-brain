"""«Всё ли работает»: одна проверка для команды brain check, кнопки «Проверить всё» в панели и агента.

Каждый пункт — словарь {key, title, state, text, fix?}. state: ok — работает, warn — работает, но стоит
посмотреть, fail — не работает, off — выключено или не применимо. fix — что сделать: text, а к нему
step (шаг экрана «Настройка») и command (строка для терминала), если они есть.
Спека: docs/superpowers/specs/2026-12-24-entry-design.md.
"""
from __future__ import annotations

import sqlite3
from concurrent.futures import ThreadPoolExecutor, wait
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from . import autostart, base_views, clients, config, connectors, db, health, llm_settings, redact, setup_views
from . import status as status_mod
from . import summarize
from . import update as update_mod
from .timeutil import age_days, parse

NET_TIMEOUT = 30.0  # общий предел на пункты, которые ходят в сеть
STALE_HOURS = 1.0   # автозапуск раз в 15 минут: час тишины — уже повод посмотреть
MARKS = {"ok": "✓", "warn": "!", "fail": "✗", "off": "–"}


def _item(key: str, title: str, state: str, text: str, fix: Optional[dict] = None, **extra) -> dict:
    item = {"key": key, "title": title, "state": state, "text": text}
    if fix:
        item["fix"] = fix
    item.update(extra)
    return item


def _fix(text: str, step: Optional[str] = None, command: Optional[str] = None) -> dict:
    fix = {"text": text}
    if step:
        fix["step"] = step
    if command:
        fix["command"] = command
    return fix


def _when(iso: Optional[str]) -> str:
    """Время по часам компьютера: «24.12 в 12:40»."""
    dt = parse(iso)
    return dt.astimezone().strftime("%d.%m в %H:%M") if dt else "неизвестно когда"


def _setup() -> dict:
    title = "Настройка"
    if setup_views.needed():
        return _item("setup", title, "fail", "настройка не закончена — открой панель и нажми «Готово — забрать данные»",
                     _fix("Открой панель", command="brain serve --open"))
    return _item("setup", title, "ok", "настройка пройдена")


def _model(cfg: dict, fast: bool) -> dict:
    title = "Модель для пересказов"
    llm = cfg["llm"]
    fix = _fix("Вставь ключ и выбери модель в «Настройках»", step="s-model")
    if not summarize.configured(llm):
        return _item("model", title, "warn", "модель не настроена: поиск идёт по сырому тексту", fix)
    name = f"{llm['model']} через {llm_settings.provider_name(llm['base_url'])}"
    if fast:
        return _item("model", title, "ok", name)
    try:
        found = llm_settings.models({"base_url": llm["base_url"]})["models"]
    except (RuntimeError, ValueError) as exc:
        return _item("model", title, "fail", str(exc), fix)
    if llm["model"] not in found:
        return _item("model", title, "warn", f"ключ работает, но модели {llm['model']} нет в списке провайдера", fix)
    return _item("model", title, "ok", f"{name}: ключ работает")


def _source(connector, row: Optional[dict], quiet: Optional[dict], fast: bool) -> dict:
    key = "source:" + connector.name
    fix = _fix("Открой источник в «Настройках» и нажми «Проверить»", step="s-src")
    found = None
    if not fast:
        try:
            found = connector.check()
        except Exception as exc:  # noqa: BLE001 — причину называет коннектор
            return _item(key, connector.title, "fail", str(exc), fix)
    if row and row["last_error"]:
        return _item(key, connector.title, "fail", "последняя синхронизация: " + row["last_error"], fix)
    if quiet:
        return _item(key, connector.title, "warn",
                     f"новых записей нет {quiet['silent_days']} дн., обычная пауза до {quiet['usual_days']} дн.", fix)
    if not row or not row["last_success_at"]:
        return _item(key, connector.title, "ok", found or "ждёт первой синхронизации")
    return _item(key, connector.title, "ok", found or "последняя синхронизация " + _when(row["last_success_at"]))


def _sync(cfg: dict) -> dict:
    title = "Синхронизация"
    st = status_mod.read(status_mod.status_path(cfg))
    running = base_views.sync_running(cfg)
    finished = st.get("finished_at")
    try:
        auto = autostart.enabled()
    except (OSError, RuntimeError):
        auto = False
    extra = {"running": running, "finished_at": finished, "autostart": auto}
    if running:
        progress = st.get("progress") or {}
        text = "идёт синхронизация"
        if progress.get("total"):
            text += f": пересказано {progress.get('done', 0)} из {progress['total']}"
        return _item("sync", title, "ok", text, **extra)
    if st.get("state") == "error" and st.get("error"):
        return _item("sync", title, "fail", "последняя синхронизация упала: " + str(st["error"]),
                     _fix(f"Запусти ещё раз и посмотри журнал {autostart.LOG}", command="brain sync"), **extra)
    if not auto:
        return _item("sync", title, "warn", "автозапуск выключен: новое забирается только по кнопке «Синхронизировать»",
                     _fix("Включи автозапуск в «Настройках»", step="s-auto", command="brain autostart on"), **extra)
    if not finished:
        return _item("sync", title, "warn", "автозапуск включён, первая синхронизация ещё не закончилась", **extra)
    if age_days(finished) * 24 > STALE_HOURS:
        return _item("sync", title, "warn",
                     f"последняя синхронизация {_when(finished)} — больше часа назад (Mac спал?)",
                     _fix("Забери новое сейчас", command="brain sync"), **extra)
    return _item("sync", title, "ok", "автозапуск включён, последняя синхронизация " + _when(finished), **extra)


def _data(conn: Optional[sqlite3.Connection]) -> dict:
    title = "Записи"
    counts = {"records": 0, "summarized": 0, "pending": 0}
    if conn is not None:
        row = conn.execute("SELECT COUNT(*) AS n, SUM(summarized_hash IS NOT NULL AND summarized_hash = content_hash)"
                           " AS done FROM records").fetchone()
        counts = {"records": row["n"], "summarized": row["done"] or 0, "pending": summarize.pending_count(conn)}
    if not counts["records"]:
        return _item("data", title, "warn", "записей пока нет", **counts)
    return _item("data", title, "ok", f"записей {counts['records']}, с пересказом {counts['summarized']}, "
                                      f"в очереди на пересказ {counts['pending']}", **counts)


def _mcp(conn: Optional[sqlite3.Connection]) -> dict:
    title = "Подключение к нейронкам"
    rows = clients.listing(conn) if conn is not None else []
    if not rows:
        return _item("mcp", title, "warn", "ни одна нейронка ещё не подключалась",
                     _fix("Выполни команду и перезапусти программу", step="s-mcp",
                          command=setup_views.mcp_commands()["claude_code"]), clients=[])
    parts = []
    for r in rows:
        if r["last_call_at"]:
            parts.append(f"{r['title']} — последний запрос {_when(r['last_call_at'])}")
        else:
            parts.append(f"{r['title']} — подключён {_when(r['connected_at'])}, запросов ещё не было")
    return _item("mcp", title, "ok", "; ".join(parts), clients=rows)


def _update(cfg: dict) -> dict:
    title = "Версия"
    st = update_mod.state(cfg)
    if st["mode"] == "archive":
        return _item("update", title, "off", "установлено из архива: новую версию скачай там же, где брал")
    if st["mode"] == "unknown":
        return _item("update", title, "off", "ещё не проверялось: проверка идёт раз в сутки вместе с синхронизацией")
    if st["behind"]:
        return _item("update", title, "warn", "вышло обновление",
                     _fix("Выполни команду или скажи агенту «Обнови второй мозг»", command="brain update"),
                     behind=st["behind"])
    return _item("update", title, "ok", "версия свежая, проверено " + _when(st["checked_at"]), behind=0)


def _safe(key: str, title: str, job: Callable[[], dict]) -> dict:
    """Ошибка в одном пункте — его fail, а не падение всей проверки."""
    try:
        return job()
    except Exception as exc:  # noqa: BLE001
        return _item(key, title, "fail", f"проверка не выполнилась: {exc}")


def _network(jobs: List[Tuple[str, str, Callable[[], dict]]], fast: bool) -> List[dict]:
    """Пункты с сетью — параллельно и не дольше NET_TIMEOUT на всех; в быстром режиме сети нет, считаем по очереди."""
    if fast:
        return [_safe(key, title, job) for key, title, job in jobs]
    pool = ThreadPoolExecutor(max_workers=max(1, len(jobs)))
    futures = [(key, title, pool.submit(_safe, key, title, job)) for key, title, job in jobs]
    wait([f for _, _, f in futures], timeout=NET_TIMEOUT)
    pool.shutdown(wait=False)
    return [f.result() if f.done() else _item(key, title, "warn", f"не ответил за {int(NET_TIMEOUT)} секунд")
            for key, title, f in futures]


def run(cfg: dict, conn: Optional[sqlite3.Connection], fast: bool = False) -> dict:
    """conn — открытая база или None, если её ещё нет. fast — только пункты без сети."""
    rows = {r["source"]: dict(r) for r in conn.execute("SELECT * FROM sync_state")} if conn is not None else {}
    quiet = {q["source"]: q for q in health.quiet(conn)} if conn is not None else {}
    jobs = [("model", "Модель для пересказов", lambda: _model(cfg, fast))]
    for c in connectors.enabled(cfg):
        jobs.append(("source:" + c.name, c.title,
                     lambda c=c: _source(c, rows.get(c.name), quiet.get(c.source), fast)))
    items = [_safe("setup", "Настройка", _setup)]
    items += _network(jobs, fast)
    items += [_safe("sync", "Синхронизация", lambda: _sync(cfg)),
              _safe("data", "Записи", lambda: _data(conn)),
              _safe("mcp", "Подключение к нейронкам", lambda: _mcp(conn)),
              _safe("update", "Версия", lambda: _update(cfg))]
    for item in items:
        item["text"] = redact.redact(item["text"])
    return {"ok": all(item["state"] != "fail" for item in items), "items": items}


def report(fast: bool = False) -> dict:
    """Проверка этой установки: сама читает настройки и открывает базу, если она есть. Базу не создаёт."""
    try:
        cfg = config.load()
    except (OSError, ValueError) as exc:
        return {"ok": False, "items": [_item(
            "setup", "Настройка", "fail", f"config.json не читается: {exc}",
            _fix(f"Исправь файл {config.config_path()} или удали его и пройди настройку заново"))]}
    conn = db.connect(cfg["db_path"]) if Path(cfg["db_path"]).expanduser().exists() else None
    try:
        return run(cfg, conn, fast)
    finally:
        if conn is not None:
            conn.close()


def render(result: dict) -> str:
    """Текст для терминала: строка на пункт, под ней — что сделать."""
    lines = []
    for item in result["items"]:
        lines.append(f"{MARKS[item['state']]} {item['title']}: {item['text']}")
        fix = item.get("fix")
        if fix:
            lines.append("    что сделать: " + fix["text"])
            if fix.get("command"):
                lines.append("    команда: " + fix["command"])
    if not result["ok"]:
        lines.append("Есть что починить.")
    elif any(item["state"] == "warn" for item in result["items"]):
        lines.append("Работает, но есть на что посмотреть.")
    else:
        lines.append("Всё работает.")
    return "\n".join(lines)
