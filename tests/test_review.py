"""Тесты «Разбора старого»: /usr/bin/python3 -m unittest tests.test_review (из корня проекта)."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _pin_security  # noqa: F401,E402 — BRAIN_SECURITY не указывает на настоящую связку ключей
from test_views import NOW, fresh_db  # noqa: E402
from brain import facts, folders, pages, review, topic_views, views  # noqa: E402

OLD, FRESH = "2026-11-01T10:00:00Z", "2026-11-26T10:00:00Z"
TODAY = "2026-11-28T12:00:00Z"


class ReviewCase(unittest.TestCase):
    def setUp(self):
        self.cfg, self.conn = fresh_db()
        self.club = self.topic("Клуб")

    def topic(self, name, kind="project", parent=None, created=OLD):
        return facts.get_or_create_topic(self.conn, name, kind, now=created, parent=parent)

    def fact(self, topic, text, at=OLD, type_="task", **kw):
        fid = facts.add_fact(self.conn, topic["id"], type_, text, at, "model", **kw)
        self.conn.commit()
        return fid

    def state(self):
        return review.state(self.conn, self.cfg, NOW)

    def status(self, fid):
        return facts.get_fact(self.conn, fid)["status"]


class StaleFactsTests(ReviewCase):
    def test_only_silent_items_grouped_by_topic_bigger_first(self):
        video = self.topic("Контент")
        a, b = self.fact(video, "Проверить звук"), self.fact(video, "Держим фокус на рилсах", type_="priority")
        c = self.fact(self.club, "Настроить оплату")
        self.fact(self.club, "Свежая задача", FRESH)
        self.fact(self.club, "Просроченная задача", due="2026-11-10")   # просроченное всегда на виду, не здесь
        self.fact(self.club, "Старое решение", type_="decision")
        state = self.state()
        self.assertEqual([(g["topic"], [f["id"] for f in g["facts"]]) for g in state["groups"]],
                         [("Контент", [a, b]), ("Клуб", [c])])
        self.assertEqual((state["facts_total"], state["stale_days"]), (3, 14))
        self.assertEqual(state["groups"][0]["facts"][0]["silent_days"], 27)

    def test_outdated_leaves_everywhere_and_undo_returns_it(self):
        a, b = self.fact(self.club, "Настроить оплату"), self.fact(self.club, "Снять урок")
        self.assertEqual(review.apply(self.conn, [a, b], "outdated", TODAY), {"changed": [a, b]})
        self.assertEqual((self.status(a), self.state()["groups"]), ("outdated", []))
        self.assertNotIn("Настроить оплату", pages.open_items_page(self.conn, self.cfg, now=NOW))
        self.assertIn("устарело", pages.topic_page(self.conn, self.cfg, "Клуб", now=NOW))
        self.assertEqual(facts.search_facts(self.conn, "оплату"), [])
        review.apply(self.conn, [a, b], "undo", TODAY)
        self.assertEqual((self.status(a), self.state()["facts_total"]), ("active", 2))
        self.assertEqual(len(facts.search_facts(self.conn, "оплату")), 1)

    def test_keep_restarts_the_count_and_does_not_touch_source_date(self):
        a = self.fact(self.club, "Настроить оплату")
        review.apply(self.conn, [a], "keep", TODAY)
        self.assertEqual(self.state()["groups"], [])
        self.assertEqual(facts.get_fact(self.conn, a)["last_mentioned_at"], OLD)
        self.assertEqual([f["id"] for f in views.attention(self.conn, self.cfg, NOW)["open"]], [a])
        review.apply(self.conn, [a], "undo", TODAY)
        self.assertEqual(self.state()["facts_total"], 1)

    def test_apply_skips_what_changed_meanwhile(self):
        a, b = self.fact(self.club, "Настроить оплату"), self.fact(self.club, "Снять урок")
        facts.set_status(self.conn, a, "done")
        self.assertEqual(review.apply(self.conn, [a, b, 999], "outdated", TODAY), {"changed": [b]})
        self.assertEqual(self.status(a), "done")

    def test_bad_input(self):
        for ids, action in (([], "done"), ("1", "done"), ([True], "done"), ([1], "wrong")):
            with self.assertRaises(ValueError):
                review.apply(self.conn, ids, action)

    def test_topic_card_counts_only_live_work(self):
        self.fact(self.club, "Старая задача")
        self.fact(self.club, "Свежая задача", FRESH)
        card = topic_views.topic_list(self.conn, self.cfg, NOW)["topics"][0]
        self.assertEqual((card["facts"], card["open"]), (2, 1))


class MergeSuggestionTests(ReviewCase):
    def merges(self):
        return {(i["topic"], g["into"], i["reason"]) for g in self.state()["merges"] for i in g["items"]}

    def test_same_names_without_format_words(self):
        same = [("Рилс о RSA-2048", "Визуал RSA-2048"), ("Видеообзор Orca", "Orca"), ("Видеообзор Коворк/Код", "Коворк/Код"),
                ("Рилс о квантовом алгоритме", "Анимационный ролик о квантовых алгоритмах")]
        other = [("Black Friday 2026", "Black Friday 2027"), ("Бот клуба", "Лендинг клуба"), ("Студия рилсов", "Студия роликов"),
                 ("Анимационные ролики", "Визуал"), ("Claude Code", "Claude Certification Guide")]
        for a, b in same:
            self.assertTrue(review.same_name(review.name_words(a), review.name_words(b)), (a, b))
        for a, b in other:
            self.assertFalse(review.same_name(review.name_words(a), review.name_words(b)), (a, b))

    def test_smaller_goes_into_bigger_and_people_are_never_proposed(self):
        big, small = self.topic("Визуал RSA-2048"), self.topic("Рилс о RSA-2048")
        self.fact(big, "Собран", FRESH, "state"), self.fact(big, "Выложен", FRESH, "state")
        self.fact(small, "Снят", FRESH, "state")
        self.topic("Orca"), self.topic("Видеообзор Orca")   # поровну фактов: остаётся сам предмет
        self.topic("Ivan Petrov", "person"), self.topic("Petrov Ivan", "person")
        self.assertEqual(self.merges(), {("Рилс о RSA-2048", "Визуал RSA-2048", "same"), ("Видеообзор Orca", "Orca", "same")})

    def test_small_quiet_part_goes_to_parent(self):
        quiet, live = self.topic("Акция", parent="Клуб"), self.topic("Лендинг", parent="Клуб")
        whole = self.topic("Платформа", parent="Клуб")
        self.topic("Кабинет", parent="Платформа")
        self.fact(quiet, "Скидка 20%", type_="state")
        self.fact(live, "Лендинг на Next.js", FRESH, "state")
        for i in range(review.SMALL_FACTS + 1):
            self.fact(whole, f"Факт номер {i}", type_="state")
        self.assertEqual(self.merges(), {("Акция", "Клуб", "small"), ("Кабинет", "Платформа", "small")})
        review.skip(self.conn, ["Акция"], "Клуб")
        self.assertEqual(self.merges(), {("Кабинет", "Платформа", "small")})


class UndoMergeTests(ReviewCase):
    def snapshot(self):
        tables = {"topics": "id, name, kind, parent_id", "facts": "id, topic_id, text", "topic_aliases": "alias, topic_id",
                  "topic_folders": "project_key, topic_id", "facts_fts": "rowid, text, topic"}
        return {t: sorted(map(tuple, self.conn.execute(f"SELECT {cols} FROM {t}"))) for t, cols in tables.items()}

    def test_part_name_is_added_to_facts_and_undo_restores_everything(self):
        promo, sub = self.topic("Акция", parent="Клуб"), self.topic("Письма", parent="Акция")
        a, b = self.fact(promo, "Сценарий ещё не утверждён"), self.fact(promo, "Акция идёт до 30 ноября")
        self.fact(sub, "Три письма")
        self.conn.execute("INSERT INTO topic_folders VALUES ('promo', ?, ?)", (promo["id"], OLD))
        self.conn.commit()
        before = self.snapshot()
        merged = review.merge(self.conn, ["Акция"], "Клуб")
        self.assertEqual(facts.get_fact(self.conn, a)["text"], "Акция: Сценарий ещё не утверждён")
        self.assertEqual(facts.get_fact(self.conn, b)["text"], "Акция идёт до 30 ноября")
        self.assertEqual(facts.find_topic(self.conn, "Акция")["id"], self.club["id"])
        self.assertEqual(facts.get_topic(self.conn, sub["id"])["parent_id"], self.club["id"])
        review.unmerge(self.conn, merged["merges"])
        self.assertEqual(self.snapshot(), before)
        with self.assertRaises(ValueError):
            review.unmerge(self.conn, merged["merges"])

    def test_parent_into_its_own_part_and_back(self):
        part = self.topic("Лендинг", parent="Клуб")
        self.topic("Бот", parent="Клуб")
        self.fact(self.club, "Цена 3000", type_="state")
        before = self.snapshot()
        merged = review.merge(self.conn, ["Клуб"], "Лендинг")
        self.assertIsNone(facts.get_topic(self.conn, part["id"])["parent_id"])
        review.unmerge(self.conn, merged["merges"])
        self.assertEqual(self.snapshot(), before)

    def test_several_at_once_undone_in_reverse(self):
        for name in ("Акция", "Письма", "Розыгрыш"):
            self.fact(self.topic(name, parent="Клуб"), f"Готово к {name.lower()}")
        before = self.snapshot()
        merged = review.merge(self.conn, ["Акция", "Письма", "Розыгрыш"], "Клуб")
        self.assertEqual(len(merged["merges"]), 3)
        review.unmerge(self.conn, merged["merges"])
        self.assertEqual(self.snapshot(), before)

    def test_undo_when_id_was_taken_and_fact_moved_on(self):
        promo = self.topic("Акция", parent="Клуб")
        a, b = self.fact(promo, "Скидка 20%"), self.fact(promo, "Только два дня")
        merged = review.merge(self.conn, ["Акция"], "Клуб")
        newcomer = self.topic("Новая тема")            # SQLite отдал освободившийся номер
        self.assertEqual(newcomer["id"], promo["id"])
        facts.move_fact(self.conn, b, "Новая тема")
        review.unmerge(self.conn, merged["merges"])
        back = facts.find_topic(self.conn, "Акция")
        self.assertNotEqual(back["id"], newcomer["id"])
        self.assertEqual(facts.get_fact(self.conn, a)["topic_id"], back["id"])
        self.assertEqual(facts.get_fact(self.conn, b)["topic_id"], newcomer["id"])
        self.assertEqual(facts.get_topic(self.conn, newcomer["id"])["name"], "Новая тема")

    def test_undo_refuses_when_target_was_merged_further(self):
        self.topic("Акция", parent="Клуб"), self.topic("Бизнес")
        first = review.merge(self.conn, ["Акция"], "Клуб")
        second = review.merge(self.conn, ["Клуб"], "Бизнес")
        with self.assertRaisesRegex(ValueError, "сначала верни"):
            review.unmerge(self.conn, first["merges"])
        review.unmerge(self.conn, second["merges"])
        review.unmerge(self.conn, first["merges"])
        self.assertEqual(facts.find_topic(self.conn, "Акция")["name"], "Акция")

    def test_undo_does_not_make_a_ring_of_parents(self):
        self.topic("Акция", parent="Клуб"), self.topic("Письма", parent="Акция")
        merged = review.merge(self.conn, ["Акция"], "Клуб")
        facts.set_parent(self.conn, "Письма", None)
        facts.set_parent(self.conn, "Клуб", "Письма")
        review.unmerge(self.conn, merged["merges"])
        names = [t["name"] for t in facts.list_topics(self.conn)]
        self.assertEqual(sorted(names), ["Акция", "Клуб", "Письма"])


if __name__ == "__main__":
    unittest.main()
