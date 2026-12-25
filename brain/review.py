"""«Разбор старого»: залежавшиеся задачи и темы, которые просятся слиться. База предлагает — решает человек.

Само ничего не закрывается; любое действие отменяется (apply с action «undo», facts.undo_merge).
Спека: docs/superpowers/specs/2026-12-25-clean-picture-design.md.
"""
from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timezone
from typing import Dict, Iterable, List, Optional, Set

from . import facts, pages
from .timeutil import age_days, now_iso
from .views import fact_json

ACTIONS = ("done", "outdated", "keep", "undo")
SMALL_FACTS = 5     # в теме-части столько актуальных фактов или меньше — она мелкая
SAME_NAMES = 0.75   # доля общих слов, с которой имена тем считаются одним и тем же
# Слова формата: «Рилс о RSA-2048» и «Визуал RSA-2048» — об одном. Сравниваются по началу слова.
FORMAT = ("ролик", "рилс", "видео", "анимацион", "визуал", "reel", "video", "shorts")
SMALL_WORDS = {"о", "об", "про", "с", "со", "и", "в", "во", "на", "для", "из", "за", "к", "по", "от", "до", "не",
               "a", "the", "of", "to", "in", "for", "and", "on", "how"}


def _now(now: Optional[datetime]) -> datetime:
    return now or datetime.now(timezone.utc)


def _seen(f) -> str:
    return max(f["last_mentioned_at"], f["checked_at"] or "")


def name_words(name: str) -> Set[str]:
    """Значимые слова имени темы: без слов формата и предлогов, начала слов вместо окончаний."""
    words = re.findall(r"[^\W_]+", name.lower().replace("ё", "е"))
    return {w[:6] for w in words if w not in SMALL_WORDS and not w.startswith(FORMAT)}


def _plain(name: str) -> bool:
    """Имя самого предмета, а не ролика о нём: «Orca», а не «Видеообзор Orca»."""
    return not any(w.startswith(FORMAT) for w in re.findall(r"[^\W_]+", name.lower()))


def same_name(a: Set[str], b: Set[str]) -> bool:
    shared, every = a & b, a | b
    if not shared or len(shared) / len(every) < SAME_NAMES:
        return False
    # Разные числа — разные вещи: «Black Friday 2026» и «Black Friday 2027».
    if {w for w in a if w.isdigit()} != {w for w in b if w.isdigit()}:
        return False
    # Одно общее русское слово («Студия», «Лендинг») ещё ничего не значит; имя продукта — значит.
    return len(shared) > 1 or bool(re.search(r"[a-z]", next(iter(shared))))


def _groups(conn: sqlite3.Connection, stale_days: int, now: datetime) -> List[dict]:
    rows = [f for f in pages._facts(conn, "f.status = 'active' AND f.type IN ('task', 'agreement', 'priority')")
            if pages.is_stale(f, now, stale_days)]
    parents = dict(conn.execute(
        "SELECT t.id, p.name FROM topics t JOIN topics p ON p.id = t.parent_id").fetchall())
    groups: Dict[int, dict] = {}
    for f in sorted(rows, key=_seen):
        group = groups.setdefault(f["topic_id"], {"topic": f["topic_name"], "parent": parents.get(f["topic_id"]),
                                                  "facts": []})
        group["facts"].append(dict(fact_json(conn, f, now), silent_days=int(age_days(_seen(f), now))))
    return sorted(groups.values(), key=lambda g: (-len(g["facts"]), g["topic"]))


def _merges(conn: sqlite3.Connection, stale_days: int, now: datetime) -> List[dict]:
    """Предложения слить темы, собранные по теме-приёмнику. Одну тему предлагаем слить один раз."""
    tree = facts.list_topics(conn)
    by_id = {t["id"]: t for t in tree}
    with_parts = {t["parent_id"] for t in tree}
    skips = {tuple(r) for r in conn.execute("SELECT topic_id, into_id FROM topic_merge_skips")}
    seen = dict(conn.execute("SELECT topic_id, MAX(MAX(last_mentioned_at, COALESCE(checked_at, ''))) FROM facts "
                             "GROUP BY topic_id").fetchall())
    created = dict(conn.execute("SELECT id, created_at FROM topics").fetchall())

    def last(tid: int) -> str:
        return seen.get(tid) or created[tid]

    found: Dict[int, dict] = {}   # что влить → предложение
    targets: Set[int] = set()

    def propose(tid: int, into: int, reason: str) -> None:
        # Без цепочек: приёмника никуда не вливаем, а то, что вливаем, не бывает приёмником.
        if tid not in found and into not in found and tid not in targets and (tid, into) not in skips:
            targets.add(into)
            found[tid] = {"topic": by_id[tid]["name"], "into": by_id[into]["name"], "reason": reason,
                          "facts": by_id[tid]["active"], "last": last(tid)}

    # Человека и тему «я» по имени не сливаем: тёзки — разные люди.
    named = [(t, name_words(t["name"])) for t in tree if t["kind"] in ("project", "area")]
    for i, (a, words) in enumerate(named):
        for b, other in named[i + 1:]:
            if same_name(words, other):
                small, big = sorted((a, b), key=lambda t: (t["id"] in with_parts, t["active"], _plain(t["name"]), -t["id"]))
                propose(small["id"], big["id"], "same")
    for t in tree:
        if (t["parent_id"] in by_id and t["id"] not in with_parts and t["kind"] == "project"
                and t["active"] <= SMALL_FACTS and age_days(last(t["id"]), now) > stale_days):
            propose(t["id"], t["parent_id"], "small")
    groups: Dict[str, dict] = {}
    for item in sorted(found.values(), key=lambda x: (x["reason"] != "same", x["last"])):
        into = item.pop("into")
        groups.setdefault(into, {"into": into, "items": []})["items"].append(item)
    return sorted(groups.values(), key=lambda g: (g["items"][0]["reason"] != "same", -len(g["items"]), g["into"]))


def state(conn: sqlite3.Connection, cfg: dict, now: Optional[datetime] = None) -> dict:
    now, stale_days = _now(now), int(cfg["knowledge"]["stale_days"])
    groups, merges = _groups(conn, stale_days, now), _merges(conn, stale_days, now)
    return {"stale_days": stale_days, "groups": groups, "merges": merges,
            "facts_total": sum(len(g["facts"]) for g in groups),
            "merges_total": sum(len(g["items"]) for g in merges)}


def _ids(raw) -> List[int]:
    if not isinstance(raw, list) or not raw or any(isinstance(x, bool) or not isinstance(x, int) for x in raw):
        raise ValueError("ids — непустой список номеров")
    return list(dict.fromkeys(raw))


def apply(conn: sqlite3.Connection, ids, action: str, now: Optional[str] = None) -> dict:
    """Одно действие сразу над несколькими фактами. Что успел изменить кто-то другой (синхронизация, другой
    вкладкой) — пропускаем; changed — номера изменённых: «Вернуть» отправляет обратно только их."""
    if action not in ACTIONS:
        raise ValueError("action: одно из " + ", ".join(ACTIONS))
    now, changed = now or now_iso(), []
    for fact_id in _ids(ids):
        f = facts.get_fact(conn, fact_id)
        if f is None:
            continue
        if action == "undo":
            if f["status"] in ("done", "outdated"):
                conn.execute("UPDATE facts SET status = 'active', closed_at = NULL, updated_at = ? WHERE id = ?",
                             (now, fact_id))
                facts.reindex_fact(conn, fact_id)
            elif f["status"] == "active" and f["checked_at"]:
                conn.execute("UPDATE facts SET checked_at = NULL WHERE id = ?", (fact_id,))
            else:
                continue
        elif f["status"] != "active":
            continue
        elif action == "keep":
            conn.execute("UPDATE facts SET checked_at = ? WHERE id = ?", (now, fact_id))
        else:
            facts.change_status(conn, fact_id, action, closed_at=now, now=now)
        changed.append(fact_id)
    conn.commit()
    return {"changed": changed}


def merge(conn: sqlite3.Connection, topics, into) -> dict:
    """Влить несколько тем в одну. merges — номера слияний для unmerge."""
    if not isinstance(topics, list) or not topics:
        raise ValueError("topics — непустой список имён")
    target = facts.find_topic(conn, str(into or ""))
    missing = [str(t) for t in topics if facts.find_topic(conn, str(t)) is None]
    if target is None or missing:
        raise ValueError(f"тема не найдена: {into if target is None else missing[0]}")
    out = []
    for name in topics:
        if facts.find_topic(conn, str(name))["id"] != target["id"]:
            out.append(facts.merge(conn, str(name), target["name"])[1])
    return {"merges": out, "into": target["name"]}


def unmerge(conn: sqlite3.Connection, ids) -> dict:
    for merge_id in sorted(_ids(ids), reverse=True):  # последнее слияние отменяется первым
        facts.undo_merge(conn, merge_id)
    return {"ok": True}


def skip(conn: sqlite3.Connection, topics: Iterable[str], into: str) -> dict:
    """«Не предлагать»: пара больше не появится в списке."""
    target = facts.find_topic(conn, str(into or ""))
    rows = [facts.find_topic(conn, str(t)) for t in (topics if isinstance(topics, list) else [])]
    if target is None or not rows or None in rows:
        raise ValueError("тема не найдена")
    conn.executemany("INSERT OR IGNORE INTO topic_merge_skips (topic_id, into_id) VALUES (?, ?)",
                     [(t["id"], target["id"]) for t in rows])
    conn.commit()
    return {"ok": True}
