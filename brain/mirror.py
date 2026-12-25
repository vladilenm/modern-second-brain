"""Копия базы на сервере: что в неё входит (сторона Mac) и как она принимает разницу (сторона сервера).

Спека: docs/superpowers/specs/2026-12-25-remote-design.md.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import uuid
from typing import Dict, List, Optional, Tuple

from . import connectors, db, facts, projects, summarize
from .redact import MASK, redact
from .timeutil import now_iso

# Порядок важен: факт ссылается на тему, источник факта — на запись. Удаляем в обратном.
TABLES: Dict[str, Tuple[Tuple[str, ...], Tuple[str, ...]]] = {  # таблица: (ключ, столбцы)
    "topics": (("id",), ("id", "name", "kind", "created_at", "parent_id")),
    "topic_aliases": (("alias",), ("alias", "topic_id")),
    "topic_folders": (("project_key",), ("project_key", "topic_id", "updated_at")),
    "records": (("id",), ("id", "source", "external_id", "title", "body", "location", "project", "kind", "started_at",
                          "updated_at", "content_hash", "ingested_at", "ai_title", "summary", "questions", "keywords",
                          "atoms", "summarized_hash", "summarized_at")),
    "facts": (("id",), ("id", "topic_id", "type", "text", "status", "replaced_by", "valid_from", "closed_at",
                        "last_mentioned_at", "due", "author", "client", "conflict_note", "created_at", "updated_at",
                        "checked_at")),
    "fact_sources": (("fact_id", "record_id"), ("fact_id", "record_id")),
}
SECRETS = {"records": ("title", "body", "ai_title", "summary", "questions", "keywords", "atoms"),
           "facts": ("text", "conflict_note"), "topics": ("name",), "topic_aliases": ("alias",)}
# Строже, чем на Mac: копия стоит в интернете, лишняя маска дешевле утёкшего пароля. Значение — не просто слово.
PASSWORD = re.compile(r"(?i)\b(парол\w*|password|passwd|pwd|passphrase)(\s*[:=—–-]\s*|\s+)([`\"'«]?)(?=\S{0,64}[\d_\\@#$%^&*!])\S{6,200}")
MAIL = ("gmail", "yandex_mail")
MAX_TEXT = 1_500_000  # одна строка не должна не поместиться в пачку
NOTE_RECORD = re.compile(r"запись id (\d+)")

LOCAL_SCHEMA = """
CREATE TABLE IF NOT EXISTS remote_state (key TEXT PRIMARY KEY, value TEXT NOT NULL);
-- Операции, пришедшие с сервера: номер не даёт применить одну дважды.
CREATE TABLE IF NOT EXISTS remote_ops (id TEXT PRIMARY KEY, ok INTEGER NOT NULL, result TEXT NOT NULL, applied_at TEXT NOT NULL);
"""
SERVER_SCHEMA = """
CREATE TABLE IF NOT EXISTS mirror_rows (tbl TEXT NOT NULL, key TEXT NOT NULL, hash TEXT NOT NULL, PRIMARY KEY (tbl, key));
CREATE TABLE IF NOT EXISTS mirror_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS inbox (
    id TEXT PRIMARY KEY,
    tool TEXT NOT NULL,           -- remember или set_status
    args TEXT NOT NULL,           -- JSON
    client TEXT,
    created_at TEXT NOT NULL,
    ok INTEGER,                   -- NULL — Mac ещё не забрал
    result TEXT,
    settled_at TEXT
);
"""


class WrongBase(RuntimeError):
    """На сервере лежит копия другой базы."""


def row_key(table: str, row: dict) -> str:
    return "/".join(str(row[k]) for k in TABLES[table][0])


def row_hash(row: dict) -> str:
    return hashlib.sha256(json.dumps(row, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:20]


# ---- сторона Mac

def base_id(conn: sqlite3.Connection) -> str:
    conn.executescript(LOCAL_SCHEMA)
    conn.execute("INSERT OR IGNORE INTO remote_state (key, value) VALUES ('base', ?)", (uuid.uuid4().hex,))
    conn.commit()
    return conn.execute("SELECT value FROM remote_state WHERE key = 'base'").fetchone()[0]


def closed_sources(cfg: dict) -> set:
    """Почта закрыта всегда, пока её не открыли отдельно (remote.mail). Имя источника — как в sources или как у записей."""
    names = {c.name: c.source for c in connectors.ALL.values()}
    asked = cfg["remote"]["exclude_sources"]
    unknown = [n for n in asked if n not in names and n not in names.values()]
    if not isinstance(asked, list) or unknown:
        raise ValueError("remote.exclude_sources: нет такого источника — " + ", ".join(map(str, unknown or [asked])))
    return {names.get(n, n) for n in asked} | set(summarize.disabled_sources(cfg)) | (set() if cfg["remote"].get("mail") is True else set(MAIL))


def snapshot(conn: sqlite3.Connection, cfg: dict) -> Dict[str, Dict[str, dict]]:
    """Всё, что должно лежать на сервере: {таблица: {ключ: строка}}. Закрытого здесь нет ни прямо, ни через факты."""
    closed, bodies = closed_sources(cfg), bool(cfg["remote"]["bodies"])
    conn.execute("BEGIN")  # одно состояние базы на все таблицы: рядом может идти синхронизация
    try:
        def read(table: str) -> List[dict]:
            columns = ", ".join("'' AS body" if c == "body" and not bodies else c for c in TABLES[table][1])
            return [dict(r) for r in conn.execute(f"SELECT {columns} FROM {table}")]

        records = [r for r in read("records") if r["source"] not in closed]
        if not bodies:
            for r in records:  # название разговора — начало первого сообщения, то есть кусок полного текста
                if r["kind"] == "dialog":
                    r["title"] = r["ai_title"] or "Разговор без названия"
        known = {r["id"] for r in records}
        links, hidden = read("fact_sources"), set()
        sourced = {link["fact_id"] for link in links}
        for link in links:
            if link["record_id"] not in known:
                hidden.add(link["fact_id"])
        # Имя, которое встречалось только в закрытых записях, — тоже закрытое. Тему тогда показываем под её
        # открытым синонимом, а если такого нет — не показываем вовсе. Имя, данное человеком, открыто.
        seen: Dict[bool, Dict[str, str]] = {True: {}, False: {}}
        for c in conn.execute("SELECT record_id, topic, topic_parent FROM fact_candidates ORDER BY id"):
            for name in (c["topic"], c["topic_parent"]):
                if name:
                    seen[c["record_id"] in known].setdefault(facts.normalize(name), name)
        topics = {t["id"]: t for t in read("topics")}
        named = {facts.normalize(r[0]) for r in conn.execute("""SELECT t.name FROM topics t JOIN facts f ON f.topic_id = t.id
                                                                WHERE f.author = 'human' AND f.created_at = t.created_at
                                                                  AND f.id = (SELECT MIN(id) FROM facts WHERE topic_id = t.id)""")}
        secret = set(seen[False]) - set(seen[True]) - named
        aliases = [a for a in read("topic_aliases") if a["alias"] not in secret]
        closed_topics = set()
        for i, t in topics.items():
            if facts.normalize(t["name"]) in secret:
                other = sorted((a["alias"] not in seen[True], a["alias"]) for a in aliases if a["topic_id"] == i)
                if other:
                    t["name"] = seen[True].get(other[0][1], other[0][1])
                else:
                    closed_topics.add(i)
        kept = [f for f in read("facts") if f["topic_id"] not in closed_topics
                and (f["author"] == "human" or (f["id"] in sourced and f["id"] not in hidden))]
        for f in kept:  # «Имя части: текст» — так слияние с родителем подписывает факт
            head, colon, rest = f["text"].partition(": ")
            if colon and facts.normalize(head) in secret:
                f["text"] = rest
        fact_ids = {f["id"] for f in kept}
        for f in kept:
            if f["replaced_by"] not in fact_ids:
                f["replaced_by"] = None
            if f["conflict_note"] and any(int(n) not in known for n in NOTE_RECORD.findall(f["conflict_note"])):
                f["conflict_note"] = None
        for t in topics.values():
            if t["parent_id"] in closed_topics:
                t["parent_id"] = None
        shown, keys = set(), {projects.project_key(r["project"])[0] for r in records}
        for topic_id in {f["topic_id"] for f in kept}:
            while topic_id in topics and topic_id not in shown:
                shown.add(topic_id)
                topic_id = topics[topic_id]["parent_id"]
        rows = {
            "topics": [t for i, t in topics.items() if i in shown],
            "topic_aliases": [a for a in aliases if a["topic_id"] in shown],
            "topic_folders": [f for f in read("topic_folders") if f["topic_id"] in shown and f["project_key"] in keys],
            "records": records, "facts": kept,
            "fact_sources": [k for k in links if k["fact_id"] in fact_ids and k["record_id"] in known],
        }
    finally:
        conn.rollback()
    for table, columns in SECRETS.items():
        for row in rows[table]:
            for column in columns:
                if row[column]:
                    row[column] = row[column][:MAX_TEXT]
                    row[column] = PASSWORD.sub(r"\1\2" + MASK, redact(row[column]))
    return {table: {row_key(table, r): r for r in rows[table]} for table in TABLES}


def meta(cfg: dict) -> dict:
    """Настройки, от которых зависит вид страниц. Ключей и адресов здесь нет."""
    return {"knowledge": {k: cfg["knowledge"][k] for k in ("owner", "stale_days", "overview_limits")},
            "search": cfg["search"], "project_aliases": cfg.get("project_aliases") or {},
            "project_ignore": cfg.get("project_ignore") or []}


def apply_op(conn: sqlite3.Connection, op: dict) -> Tuple[bool, str]:
    """Операция с телефона — по тем же правилам, что и remember/set_status на Mac. Второй раз не применяется."""
    done = conn.execute("SELECT ok, result FROM remote_ops WHERE id = ?", (op["id"],)).fetchone()
    if done:
        return bool(done["ok"]), done["result"]
    mark = "INSERT INTO remote_ops (id, ok, result, applied_at) VALUES (?, ?, ?, ?)"
    args = op.get("args") or {}
    try:
        conn.execute(mark, (op["id"], 1, "применено", now_iso()))  # фиксируется вместе с фактом одним commit
        if op["tool"] == "remember":
            text = facts.remember(conn, args.get("text"), str(args.get("topic") or ""), str(args.get("type") or ""),
                                  topic_kind=args.get("topic_kind"), due=args.get("due"), parent=args.get("parent"),
                                  replaces=args.get("replaces") or [], closes=args.get("closes") or [],
                                  client=op.get("client"), now=op.get("created_at"))
        elif op["tool"] == "set_status":
            text = facts.set_status(conn, args.get("id"), str(args.get("status") or ""), now=op.get("created_at"))
        else:
            raise ValueError(f"неизвестная операция {op['tool']}")
        conn.execute("UPDATE remote_ops SET result = ? WHERE id = ?", (text, op["id"]))
        conn.commit()
        return True, text
    except (ValueError, TypeError) as exc:
        conn.rollback()
        conn.execute(mark, (op["id"], 0, str(exc), now_iso()))
        conn.commit()
        return False, str(exc)


# ---- сторона сервера

def open_copy(path: str) -> sqlite3.Connection:
    conn = db.connect(path)
    conn.executescript(SERVER_SCHEMA)
    conn.execute("PRAGMA secure_delete = ON")  # удалённое затираем, а не только помечаем свободным
    return conn


def prepare(path: str) -> None:
    """Один раз при старте сервера и после стирания: настройка хранится в самой базе, а каждая запись мешает чтению."""
    conn = open_copy(path)
    for table in ("records_fts", "facts_fts"):
        try:
            conn.execute(f"INSERT INTO {table} ({table}, rank) VALUES ('secure-delete', 1)")
        except sqlite3.OperationalError:  # SQLite старше 3.42 — так бывает только в тестах на Mac
            conn.rollback()
    conn.commit()
    conn.close()


def wipe(path: str) -> None:
    """Стереть копию целиком; главной базы это не касается."""
    conn = open_copy(path)
    try:
        for table in (*TABLES, "records_fts", "facts_fts", "mirror_rows", "mirror_meta", "inbox", "mcp_clients"):
            conn.execute(f"DROP TABLE IF EXISTS {table}")  # построчно полнотекстовый индекс затирается минутами
        conn.commit()
        conn.execute("VACUUM")
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        conn.close()
    prepare(path)


def get_meta(conn: sqlite3.Connection, key: str) -> Optional[str]:
    row = conn.execute("SELECT value FROM mirror_meta WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute("INSERT INTO mirror_meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                 (key, value))


def hashes(conn: sqlite3.Connection) -> Dict[str, Dict[str, str]]:
    out: Dict[str, Dict[str, str]] = {t: {} for t in TABLES}
    for r in conn.execute("SELECT tbl, key, hash FROM mirror_rows"):
        out.setdefault(r["tbl"], {})[r["key"]] = r["hash"]
    return out


def check_base(conn: sqlite3.Connection, base: str, replace: bool) -> None:
    current = get_meta(conn, "base")
    if current and current != base and not replace:
        raise WrongBase("на сервере лежит копия другой базы; заменить её — brain remote push --replace")


def apply_batch(conn: sqlite3.Connection, batch: dict) -> None:
    """Одна пачка разницы — одной транзакцией. Имена таблиц и столбцов берём только свои."""
    with db.writing(conn):
        check_base(conn, str(batch["base"]), bool(batch.get("replace")))
        set_meta(conn, "base", str(batch["base"]))
        for table, (key, columns) in TABLES.items():
            for row in (batch.get("upsert") or {}).get(table, []):
                row = {c: row.get(c) for c in columns}
                if table == "records":  # тот же разговор под другим номером (замена базы) — не дубль
                    conn.execute("DELETE FROM records WHERE source = ? AND external_id = ? AND id <> ?",
                                 (row["source"], row["external_id"], row["id"]))
                conn.execute(f"INSERT OR REPLACE INTO {table} ({', '.join(columns)}) VALUES ({', '.join('?' * len(columns))})",
                             [row[c] for c in columns])
                conn.execute("INSERT OR REPLACE INTO mirror_rows (tbl, key, hash) VALUES (?, ?, ?)",
                             (table, row_key(table, row), row_hash(row)))
                if table == "records":
                    db.reindex(conn, row["id"])
                elif table == "facts":
                    facts.reindex_fact(conn, row["id"])
                elif table == "topics":  # имя темы лежит и в поиске по фактам
                    for f in conn.execute("SELECT id FROM facts WHERE topic_id = ?", (row["id"],)).fetchall():
                        facts.reindex_fact(conn, f["id"])
        for table in reversed(list(TABLES)):
            key = TABLES[table][0]
            for value in (batch.get("delete") or {}).get(table, []):
                parts = str(value).split("/", len(key) - 1) if len(key) > 1 else [str(value)]
                conn.execute(f"DELETE FROM {table} WHERE {' AND '.join(k + ' = ?' for k in key)}", parts)
                conn.execute("DELETE FROM mirror_rows WHERE tbl = ? AND key = ?", (table, value))
                if table in ("records", "facts"):
                    conn.execute(f"DELETE FROM {table}_fts WHERE rowid = ?", (int(value),))
        if "meta" in batch:
            set_meta(conn, "settings", json.dumps(batch["meta"], ensure_ascii=False))
        if batch.get("final"):
            set_meta(conn, "synced_at", now_iso())
            conn.execute("DELETE FROM inbox WHERE settled_at < strftime('%Y-%m-%dT%H:%M:%SZ', 'now', '-1 day')")


def queue(conn: sqlite3.Connection, tool: str, args: dict, client: Optional[str]) -> str:
    """remember/set_status на сервере: очевидные ошибки — сразу, остальное проверит Mac."""
    lists = [args.get(k) or [] for k in ("replaces", "closes")] if tool == "remember" else [[args.get("id")]]
    if not all(isinstance(x, list) for x in lists):
        raise ValueError("replaces и closes — списки номеров: [12, 15]")
    for number in lists[0] + lists[-1] if tool == "remember" else lists[0]:
        row = facts.get_fact(conn, int(number)) if re.fullmatch(r"\d{1,15}", str(number)) else None
        if row is None or (tool == "remember" and row["status"] != "active"):
            raise ValueError(f"№{number} нет или он уже не актуален — открой topic и возьми номер оттуда")
    if tool == "set_status" and args.get("status") not in facts.STATUS_DONE_WORDS:
        raise ValueError("status: одно из " + ", ".join(facts.STATUS_DONE_WORDS))
    if tool == "remember":
        if len(str(args.get("text") or "").split()) < 2:
            raise ValueError("text: нужен факт целой фразой, хотя бы два слова")
        if not str(args.get("topic") or "").strip():
            raise ValueError("topic: нужна тема — проект, человек, область или «я»")
        if args.get("type") not in facts.TYPES:
            raise ValueError("type: одно из " + ", ".join(facts.TYPES))
        if args.get("due") and not facts.DATE.match(str(args["due"])):
            raise ValueError("due: дата в виде ГГГГ-ММ-ДД")
    body = json.dumps(args, ensure_ascii=False)
    if len(body) > 10000:
        raise ValueError("слишком длинно: факт — это одна фраза")
    if conn.execute("SELECT COUNT(*) FROM inbox WHERE ok IS NULL").fetchone()[0] >= 500:
        raise ValueError("очередь переполнена: Mac давно не забирал записи")
    conn.execute("INSERT INTO inbox (id, tool, args, client, created_at) VALUES (?, ?, ?, ?, ?)",
                 (uuid.uuid4().hex, tool, body, client, now_iso()))
    conn.commit()
    return "Принял. В главную базу запись попадёт, когда Mac в следующий раз выйдет на связь; до этого она видна в обзоре."


def waiting(conn: sqlite3.Connection) -> List[dict]:
    return [{"id": r["id"], "tool": r["tool"], "args": json.loads(r["args"]), "client": r["client"],
             "created_at": r["created_at"]}
            for r in conn.execute("SELECT * FROM inbox WHERE ok IS NULL ORDER BY created_at, rowid")]


def settle(conn: sqlite3.Connection, results: List[dict]) -> None:
    conn.executemany("UPDATE inbox SET ok = ?, result = ?, settled_at = ? WHERE id = ?",
                     [(int(bool(r["ok"])), str(r["result"]), now_iso(), str(r["id"])) for r in results])
    conn.commit()


def waiting_text(conn: sqlite3.Connection) -> str:
    """Приписка к обзору, теме и задачам: что записано отсюда и ещё не дошло, что Mac не принял за последние сутки."""
    lines = []
    for op in waiting(conn):
        a = op["args"]
        lines.append(f"- {a.get('topic')}: {a.get('text')} ({a.get('type')})" if op["tool"] == "remember"
                     else f"- №{a.get('id')} → {a.get('status')}")
    out = "\n\n## Записано отсюда, ждёт Mac\n" + "\n".join(lines) if lines else ""
    bad = conn.execute("SELECT args, result FROM inbox WHERE ok = 0 AND settled_at > strftime('%Y-%m-%dT%H:%M:%SZ', 'now', '-1 day')").fetchall()
    if bad:
        out += "\n\n## Mac не принял\n" + "\n".join(
            f"- {json.loads(r['args']).get('text') or '№' + str(json.loads(r['args']).get('id'))}: {r['result']}" for r in bad)
    return out
