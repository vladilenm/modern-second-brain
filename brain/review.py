"""«Разбор старого»: залежавшиеся задачи и темы, которые просятся слиться. База предлагает — решает человек.

Само ничего не закрывается; любое действие отменяется (undo, unmerge, unskip).
Спека: docs/superpowers/specs/2026-12-25-clean-picture-design.md.
"""
from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timezone
from typing import Dict, List, Optional, Set

from . import facts, pages
from .db import writing
from .timeutil import age_days, now_iso, parse
from .views import fact_json

ACTIONS = ("done", "outdated", "keep")
SMALL_FACTS = 5     # в теме-части столько актуальных фактов или меньше — она мелкая
# Слова формата: «Рилс о RSA-2048» и «Визуал RSA-2048» — об одном. Сравниваются по началу слова.
FORMAT = ("ролик", "рилс", "видео", "анимацион", "визуал", "reel", "video", "shorts")
SMALL_WORDS = {"о", "об", "про", "с", "со", "и", "в", "во", "на", "для", "из", "за", "к", "по", "от", "до", "не",
               "a", "the", "of", "to", "in", "for", "and", "on", "how"}


def _now(now: Optional[datetime]) -> datetime:
    return now or datetime.now(timezone.utc)


def _seen(f) -> str:
    return max(f["last_mentioned_at"], f["checked_at"] or "")


# Окончания русских слов: «алгоритме» и «алгоритмах» — одно слово. Латиница сравнивается целиком: SimpleClaw — не Simpleflow.
ENDINGS = re.compile(r"(иями|ями|ами|ого|его|ому|ему|ыми|ими|иях|ах|ях|ов|ев|ей|ой|ый|ий|ых|их|ым|им|ом|ем|ам|ям|ую|юю|ая|яя|"
                     r"ое|ее|ые|ие|ия|ии|ию|а|я|о|е|у|ю|ы|и|ь|й)$")


def name_words(name: str) -> Set[str]:
    """Значимые слова имени темы: без слов формата, предлогов и окончаний."""
    words = re.findall(r"[^\W_]+[+#]*", name.lower().replace("ё", "е"))
    return {ENDINGS.sub("", w) if len(w) > 4 else w
            for w in words if w not in SMALL_WORDS and not w.startswith(FORMAT)}


def _plain(name: str) -> bool:
    """Имя самого предмета, а не ролика о нём: «Orca», а не «Видеообзор Orca»."""
    return not any(w.startswith(FORMAT) for w in re.findall(r"[^\W_]+", name.lower()))


def same_name(a: Set[str], b: Set[str]) -> bool:
    """Одни и те же значимые слова. Лишнее слово («лендинг», «бот», другой год) — уже другая тема,
    а одно общее русское слово («Студия») ещё ничего не значит: нужно два или имя продукта."""
    return a == b and (len(a) > 1 or any(re.match(r"[a-z][a-z0-9]{2,}", w) for w in a))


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
            found[tid] = {"id": tid, "topic": by_id[tid]["name"], "into": into, "reason": reason,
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
    groups: Dict[int, dict] = {}
    for item in sorted(found.values(), key=lambda x: (x["reason"] != "same", x["last"])):
        into = item.pop("into")
        groups.setdefault(into, {"id": into, "into": by_id[into]["name"], "items": []})["items"].append(item)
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


def apply(conn: sqlite3.Connection, ids, action: str, now: Optional[str] = None, stale_days: int = 0) -> dict:
    """Одно действие сразу над несколькими фактами. Что успел изменить кто-то другой (синхронизация, другая
    вкладка) — пропускаем; «Устарело» и «Оставить» — ещё и то, о чём с тех пор появились свежие записи. Ответ целиком возвращается в undo: по нему видно, что именно отменять."""
    if action not in ACTIONS:
        raise ValueError("action: одно из " + ", ".join(ACTIONS))
    ids, now, changed, before = _ids(ids), now or now_iso(), [], {}
    with writing(conn):
        for fact_id in ids:
            f = facts.get_fact(conn, fact_id)
            if f is None or f["status"] != "active":
                continue
            if stale_days and action != "done" and not pages.is_stale(f, parse(now), stale_days):
                continue
            if action == "keep":
                if f["checked_at"]:
                    before[str(fact_id)] = f["checked_at"]
                conn.execute("UPDATE facts SET checked_at = ? WHERE id = ?", (now, fact_id))
            else:
                facts.change_status(conn, fact_id, action, closed_at=now, now=now)
            changed.append(fact_id)
    return {"changed": changed, "action": action, "at": now, "before": before}


def undo(conn: sqlite3.Connection, done, now: Optional[str] = None) -> dict:
    """Вернуть, что сделал apply. Факт, который с тех пор закрыл или изменил кто-то другой, не трогаем."""
    if not isinstance(done, dict) or done.get("action") not in ACTIONS or not isinstance(done.get("before", {}), dict):
        raise ValueError("нужен ответ прошлого действия")
    ids, action, at, before, changed = _ids(done.get("changed")), done["action"], done.get("at"), done.get("before", {}), []
    with writing(conn):
        for fact_id in ids:
            f = facts.get_fact(conn, fact_id)
            if f is None:
                continue
            if action == "keep" and f["status"] == "active" and f["checked_at"] == at:
                conn.execute("UPDATE facts SET checked_at = ? WHERE id = ?", (before.get(str(fact_id)), fact_id))
            elif action != "keep" and f["status"] == action and f["closed_at"] == at:
                conn.execute("UPDATE facts SET status = 'active', closed_at = NULL, updated_at = ? WHERE id = ?",
                             (now or now_iso(), fact_id))
                facts.reindex_fact(conn, fact_id)
            else:
                continue
            changed.append(fact_id)
    return {"changed": changed}


def _topic(conn: sqlite3.Connection, ref) -> sqlite3.Row:
    """Тема по номеру и имени из списка. По одному имени нельзя: у влитой темы оно ведёт в приёмник,
    и устаревшая вкладка слила бы не то."""
    row = facts.get_topic(conn, ref.get("id")) if isinstance(ref, dict) else None
    if row is None or row["name"] != ref.get("name"):
        raise ValueError("список устарел: темы с тех пор изменились")
    return row


def _pairs(conn: sqlite3.Connection, topics, into) -> tuple:
    if not isinstance(topics, list) or not topics:
        raise ValueError("topics — непустой список тем")
    return [_topic(conn, t) for t in topics], _topic(conn, into)


def merge(conn: sqlite3.Connection, topics, into) -> dict:
    """Влить несколько тем в одну: все или ни одной. merges — номера слияний для unmerge."""
    with writing(conn):
        rows, target = _pairs(conn, topics, into)
        merges = [facts.merge(conn, t["name"], target["name"])[1] for t in rows]
    return {"merges": merges, "into": target["name"]}


def unmerge(conn: sqlite3.Connection, ids) -> dict:
    ids = _ids(ids)
    with writing(conn):
        for merge_id in sorted(ids, reverse=True):  # последнее слияние отменяется первым
            facts.undo_merge(conn, merge_id)
    return {"ok": True}


def skip(conn: sqlite3.Connection, topics, into, on: bool = True) -> dict:
    """«Не предлагать»: пара больше не появится в списке; on=False — снова предлагать."""
    sql = ("INSERT OR IGNORE INTO topic_merge_skips (topic_id, into_id) VALUES (?, ?)" if on
           else "DELETE FROM topic_merge_skips WHERE topic_id = ? AND into_id = ?")
    with writing(conn):
        rows, target = _pairs(conn, topics, into)
        conn.executemany(sql, [(t["id"], target["id"]) for t in rows])
    return {"ok": True}
