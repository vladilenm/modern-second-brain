"""Тесты сводки: /usr/bin/python3 -m unittest tests.test_digest (из корня проекта)."""
from __future__ import annotations

import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _pin_security  # noqa: F401,E402 — BRAIN_SECURITY не указывает на настоящую связку ключей
from test_views import fresh_db, record  # noqa: E402
from brain import digest, facts, summarize  # noqa: E402

MSK = timezone(timedelta(hours=3))
NOW = datetime(2026, 11, 27, 6, 0, tzinfo=timezone.utc)   # пятница, 9 утра по Москве
Y = "2026-11-26T10:00:00Z"


class DigestCase(unittest.TestCase):
    def setUp(self):
        self.cfg, self.conn = fresh_db()
        self.cfg["llm"].update(base_url="http://x", model="m")
        self.club = facts.get_or_create_topic(self.conn, "Клуб", "project")

    def fact(self, text, at=Y, type_="state", topic=None, **kw):
        fid = facts.add_fact(self.conn, (topic or self.club)["id"], type_, text, at, "model", **kw)
        self.conn.commit()
        return fid

    def build(self, kind="day", day=None, now=NOW):
        return digest.build(self.conn, self.cfg, kind, day, now, MSK)

    def items(self, d):
        return [(t["name"], [(i["kind"], i["text"]) for i in t["items"]]) for t in d["topics"]]


class PeriodTests(DigestCase):
    def test_defaults_are_yesterday_and_the_week_it_belongs_to(self):
        self.assertEqual([x.isoformat() for x in digest.period("day", None, NOW, MSK)], ["2026-11-26"] * 2)
        self.assertEqual([x.isoformat() for x in digest.period("week", None, NOW, MSK)], ["2026-11-23", "2026-11-29"])
        monday = datetime(2026, 11, 30, 6, 0, tzinfo=timezone.utc)
        self.assertEqual(digest.period("week", None, monday, MSK)[0].isoformat(), "2026-11-23")

    def test_day_is_local_not_utc(self):
        self.fact("Записано в час ночи по Москве", "2026-11-25T22:00:00Z")
        self.fact("Записано в час ночи следующего дня", "2026-11-26T22:00:00Z")
        self.assertEqual(self.items(self.build()), [("Клуб", [("state", "Записано в час ночи по Москве")])])

    def test_bad_input(self):
        for kind, day in (("month", None), ("day", "вчера"), ("day", "2026-12-01")):
            with self.assertRaises(ValueError):
                self.build(kind, day)

    def test_titles_and_neighbours(self):
        d = self.build()
        self.assertEqual((d["title"], d["prev"], d["next"]), ("Вчера, 26 ноября", "2026-11-25", "2026-11-27"))
        self.assertIsNone(self.build(day="2026-11-27")["next"])
        self.assertEqual(self.build("week")["title"], "Неделя 23 – 29 ноября")
        self.assertEqual(self.build("week", "2026-10-28")["title"], "Неделя 26 октября – 1 ноября")


class BuildTests(DigestCase):
    def test_order_parts_done_and_changes(self):
        landing = facts.get_or_create_topic(self.conn, "Лендинг", "project", parent="Клуб")
        self.fact("Цена 990 ₽")
        self.fact("Пишем без ё", type_="decision", topic=landing)
        task = self.fact("Выложить пост", "2026-11-01T10:00:00Z", "task")
        facts.change_status(self.conn, task, "done", closed_at=Y)
        old, new = self.fact("Бот на Python", "2026-11-01T10:00:00Z"), self.fact("Бот на Go")
        facts.change_status(self.conn, old, "replaced", replaced_by=new, closed_at=Y)
        self.fact("Случилось раньше", "2026-11-20T10:00:00Z")
        d = self.build()
        self.assertEqual(self.items(d), [("Клуб", [("decision", "Пишем без ё"), ("done", "Выложить пост"),
                                                   ("changed", "Бот на Go"), ("state", "Цена 990 ₽")])])
        self.assertEqual([i["part"] for i in d["topics"][0]["items"]], ["Лендинг", None, None, None])
        text = digest.markdown(d)
        self.assertIn("- решено: Лендинг: Пишем без ё", text)
        self.assertIn("- изменилось: Бот на Go (было: Бот на Python)", text)
        self.assertNotIn("№", text)
        self.assertIn(f"[№{new}]", digest.markdown(d, ids=True))

    def test_replaced_within_the_period_shows_only_the_result(self):
        old, new = self.fact("Цена 900 ₽"), self.fact("Цена 990 ₽", "2026-11-26T12:00:00Z")
        facts.change_status(self.conn, old, "replaced", replaced_by=new, closed_at="2026-11-26T12:00:00Z")
        self.assertEqual([i["text"] for i in self.build()["topics"][0]["items"]], ["Цена 990 ₽"])

    def test_past_period_keeps_what_was_closed_later(self):
        task = self.fact("Снять урок", "2026-11-10T10:00:00Z", "task")
        facts.change_status(self.conn, task, "done", closed_at=Y)
        self.assertEqual(self.items(self.build(day="2026-11-10")), [("Клуб", [("task", "Снять урок")])])

    def test_limits(self):
        for i in range(6):
            self.fact(f"Факт номер {i}")
        for i in range(9):
            self.fact("Один факт", topic=facts.get_or_create_topic(self.conn, f"Проект {i}", "project"))
        d = self.build()
        self.assertEqual((len(d["topics"]), d["topics_more"], d["topics"][0]["more"]), (8, 2, 4))
        self.assertEqual(d["topics"][0]["name"], "Клуб")

    def test_rows_come_from_different_parts_and_do_not_repeat_part_name(self):
        for part in ("Бот", "Лендинг"):
            t = facts.get_or_create_topic(self.conn, part, "project", parent="Клуб")
            for i in range(3):
                self.fact(f"{part}: решение {i}", type_="decision", topic=t)
        shown = [(i["text"].split(":")[0], i["part"]) for i in self.build()["topics"][0]["items"]]
        self.assertEqual(sorted(shown), [("Бот", None)] * 2 + [("Лендинг", None)] * 2)

    def test_soon_only_in_fresh_digest_and_late_only_for_tasks(self):
        self.fact("Перевести в ООО", type_="decision", due="2026-12-01")
        self.fact("Акция закончилась", due="2026-11-20")
        late = self.fact("Сдать отчёт", "2026-11-01T10:00:00Z", "task", due="2026-11-20")
        self.fact("Далёкий срок", due="2026-12-20")
        self.assertEqual([(s["id"] == late, s["late"]) for s in self.build()["soon"]], [(True, True), (False, False)])
        self.assertEqual(self.build(day="2026-11-20")["soon"], [])

    def test_empty(self):
        self.assertIn("Записей за это время нет", digest.markdown(self.build()))
        record(self.conn, "a", Y)
        self.assertIn("Новых фактов", digest.markdown(self.build()))


class WriteTests(DigestCase):
    def write(self, *answers, now=NOW):
        with mock.patch.object(summarize, "chat", side_effect=list(answers)) as chat:
            return digest.write_due(self.conn, self.cfg, now, MSK, log=lambda _: None), chat

    def test_writes_once_per_period(self):
        self.fact("Цена 990 ₽", type_="decision")
        done, chat = self.write('{"text": "Главное —  цена."}')
        self.assertEqual((done, chat.call_count), (1, 1))     # прошлая неделя пустая: её не пишем
        self.assertIn("решено: Цена 990 ₽", chat.call_args[0][2])
        self.assertEqual(self.build()["text"], "Главное — цена.")
        self.assertEqual(self.write()[1].call_count, 0)

    def test_failure_is_retried_three_times_and_never_raises(self):
        self.fact("Цена 990 ₽")
        for _ in range(3):
            self.assertEqual(self.write(RuntimeError("HTTP 500"))[0], 0)
        self.assertEqual(self.write()[1].call_count, 0)
        self.assertIsNone(self.build()["text"])

    def test_success_after_failure(self):
        self.fact("Цена 990 ₽")
        self.write("не json")
        self.assertEqual(self.write('{"text": "Цена."}')[0], 1)

    def test_not_at_night_not_without_model_not_when_off(self):
        self.fact("Цена 990 ₽")
        night = datetime(2026, 11, 27, 0, 30, tzinfo=timezone.utc)   # 3:30 по Москве
        self.assertEqual(self.write(now=night)[1].call_count, 0)
        for section, key, value in (("knowledge", "digest", False), ("llm", "model", ""), ("knowledge", "enabled", False)):
            with mock.patch.dict(self.cfg[section], {key: value}):
                self.assertEqual(self.write()[1].call_count, 0)

    def test_monday_writes_day_and_week(self):
        self.fact("Цена 990 ₽"), self.fact("Воскресный факт", "2026-11-29T10:00:00Z")
        monday = datetime(2026, 11, 30, 6, 0, tzinfo=timezone.utc)
        self.assertEqual(self.write('{"text": "День."}', '{"text": "Неделя."}', now=monday)[0], 2)
        self.assertEqual(self.build("week", now=monday)["text"], "Неделя.")


if __name__ == "__main__":
    unittest.main()
