"""Тесты «Разбора старого»: /usr/bin/python3 -m unittest tests.test_review (из корня проекта)."""
from __future__ import annotations

import random
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _pin_security  # noqa: F401,E402 — BRAIN_SECURITY не указывает на настоящую связку ключей
from test_views import NOW, fresh_db  # noqa: E402
from brain import consolidate, db, facts, pages, review, summarize, topic_views, views  # noqa: E402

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

    def ref(self, name):
        t = facts.find_topic(self.conn, name)
        return {"id": t["id"], "name": t["name"]}

    def merge(self, names, into):
        return review.merge(self.conn, [self.ref(n) for n in names], self.ref(into))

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
        done = review.apply(self.conn, [a, b], "outdated", TODAY)
        self.assertEqual(done["changed"], [a, b])
        self.assertEqual((self.status(a), self.state()["groups"]), ("outdated", []))
        self.assertNotIn("Настроить оплату", pages.open_items_page(self.conn, self.cfg, now=NOW))
        self.assertIn("устарело", pages.topic_page(self.conn, self.cfg, "Клуб", now=NOW))
        self.assertEqual(facts.search_facts(self.conn, "оплату"), [])
        self.assertEqual(review.undo(self.conn, done), {"changed": [a, b]})
        self.assertEqual((self.status(a), self.state()["facts_total"]), ("active", 2))
        self.assertEqual(len(facts.search_facts(self.conn, "оплату")), 1)

    def test_keep_restarts_the_count_and_does_not_touch_source_date(self):
        a = self.fact(self.club, "Настроить оплату")
        done = review.apply(self.conn, [a], "keep", TODAY)
        self.assertEqual(self.state()["groups"], [])
        self.assertEqual(facts.get_fact(self.conn, a)["last_mentioned_at"], OLD)
        self.assertEqual([f["id"] for f in views.attention(self.conn, self.cfg, NOW)["open"]], [a])
        review.undo(self.conn, done)
        self.assertEqual(self.state()["facts_total"], 1)

    def test_undo_keep_restores_earlier_keep(self):
        a = self.fact(self.club, "Настроить оплату")
        review.apply(self.conn, [a], "keep", "2026-11-10T00:00:00Z")
        review.undo(self.conn, review.apply(self.conn, [a], "keep", TODAY))
        self.assertEqual(facts.get_fact(self.conn, a)["checked_at"], "2026-11-10T00:00:00Z")

    def test_undo_does_not_reopen_what_someone_else_closed(self):
        a, b = self.fact(self.club, "Настроить оплату"), self.fact(self.club, "Снять урок")
        kept, closed = review.apply(self.conn, [a], "keep", TODAY), review.apply(self.conn, [b], "done", TODAY)
        facts.set_status(self.conn, a, "done")
        facts.change_status(self.conn, b, "done", closed_at="2026-11-29T00:00:00Z")
        self.assertEqual([review.undo(self.conn, x)["changed"] for x in (kept, closed)], [[], []])
        self.assertEqual((self.status(a), self.status(b)), ("done", "done"))

    def test_mass_action_skips_what_came_back_to_life(self):
        a, b, c = (self.fact(self.club, t) for t in ("Настроить оплату", "Снять урок", "Собрать отзывы"))
        self.conn.execute("UPDATE facts SET last_mentioned_at = ? WHERE id IN (?, ?)", (FRESH, b, c))
        self.conn.commit()
        self.assertEqual(review.apply(self.conn, [a, b], "outdated", TODAY, stale_days=14)["changed"], [a])
        self.assertEqual(review.apply(self.conn, [c], "done", TODAY, stale_days=14)["changed"], [c])

    def test_future_due_is_not_old(self):
        a = self.fact(self.club, "Сдать декларацию", due="2027-04-30")
        self.assertEqual(self.state()["groups"], [])
        self.assertEqual([f["id"] for f in views.attention(self.conn, self.cfg, NOW)["open"]], [a])

    def test_home_counts_the_same_as_review(self):
        self.fact(self.club, "Фокус на продлениях", type_="priority"), self.fact(self.club, "Снять урок")
        self.assertEqual(len(views.attention(self.conn, self.cfg, NOW)["stale"]), self.state()["facts_total"])

    def test_apply_skips_what_changed_meanwhile(self):
        a, b = self.fact(self.club, "Настроить оплату"), self.fact(self.club, "Снять урок")
        facts.set_status(self.conn, a, "done")
        self.assertEqual(review.apply(self.conn, [a, b, 999], "outdated", TODAY)["changed"], [b])
        self.assertEqual(self.status(a), "done")

    def test_bad_input(self):
        for ids, action in (([], "done"), ("1", "done"), ([True], "done"), ([1], "wrong")):
            with self.assertRaises(ValueError):
                review.apply(self.conn, ids, action)
        for done in (None, {}, {"changed": [1], "action": "wrong"}, {"changed": [], "action": "done"}):
            with self.assertRaises(ValueError):
                review.undo(self.conn, done)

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
                 ("Анимационные ролики", "Визуал"), ("Claude Code", "Claude Certification Guide"),
                 ("SimpleClaw", "Simpleflow"), ("Лендинг SimpleClaw", "Лендинг Simpleflow"), ("OpenClaw", "OpenClaude"),
                 ("Telegram", "TelegramBot"), ("C++", "C#"), ("Black Friday 2026", "Лендинг Black Friday 2026")]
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
        review.skip(self.conn, [self.ref("Акция")], self.ref("Клуб"))
        self.assertEqual(self.merges(), {("Кабинет", "Платформа", "small")})
        review.skip(self.conn, [self.ref("Акция")], self.ref("Клуб"), on=False)
        self.assertEqual(len(self.merges()), 2)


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
        merged = self.merge(["Акция"], "Клуб")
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
        merged = self.merge(["Клуб"], "Лендинг")
        self.assertIsNone(facts.get_topic(self.conn, part["id"])["parent_id"])
        review.unmerge(self.conn, merged["merges"])
        self.assertEqual(self.snapshot(), before)

    def test_several_at_once_undone_in_reverse(self):
        for name in ("Акция", "Письма", "Розыгрыш"):
            self.fact(self.topic(name, parent="Клуб"), f"Готово к {name.lower()}")
        before = self.snapshot()
        merged = self.merge(["Акция", "Письма", "Розыгрыш"], "Клуб")
        self.assertEqual(len(merged["merges"]), 3)
        review.unmerge(self.conn, merged["merges"])
        self.assertEqual(self.snapshot(), before)

    def test_merged_id_is_never_given_to_a_new_topic(self):
        promo = self.topic("Акция", parent="Клуб")
        a, b = self.fact(promo, "Скидка 20%"), self.fact(promo, "Только два дня")
        self.topic("Бизнес")
        first, second = self.merge(["Акция"], "Клуб"), self.merge(["Клуб"], "Бизнес")
        newcomer = self.topic("Новая тема")
        self.assertNotIn(newcomer["id"], (promo["id"], self.club["id"]))
        facts.move_fact(self.conn, b, "Новая тема")       # перенесённое позже остаётся на новом месте
        review.unmerge(self.conn, second["merges"])
        review.unmerge(self.conn, first["merges"])
        self.assertEqual(facts.get_topic(self.conn, promo["id"])["name"], "Акция")
        self.assertEqual([facts.get_fact(self.conn, x)["topic_id"] for x in (a, b)], [promo["id"], newcomer["id"]])

    def test_undo_when_old_code_took_the_id(self):
        promo = self.topic("Акция", parent="Клуб")
        merged = self.merge(["Акция"], "Клуб")
        self.conn.execute("INSERT INTO topics (id, name, kind, created_at) VALUES (?, 'Чужая', 'area', ?)", (promo["id"], OLD))
        self.conn.commit()
        review.unmerge(self.conn, merged["merges"])
        self.assertNotEqual(facts.find_topic(self.conn, "Акция")["id"], promo["id"])

    def test_batch_is_all_or_nothing(self):
        for name in ("Акция", "Письма"):
            self.fact(self.topic(name, parent="Клуб"), f"Готово к {name.lower()}")
        before = self.snapshot()
        with mock.patch.object(facts, "undo_merge", side_effect=[None, ValueError("занято")]):
            merged = self.merge(["Акция", "Письма"], "Клуб")
            after = self.snapshot()
            with self.assertRaises(ValueError):
                review.unmerge(self.conn, merged["merges"])
        self.assertEqual(self.snapshot(), after)
        review.unmerge(self.conn, merged["merges"])
        self.assertEqual(self.snapshot(), before)
        real, calls = facts.merge, []

        def second_fails(*args):
            calls.append(args)
            if len(calls) == 2:
                raise ValueError("занято")
            return real(*args)

        with mock.patch.object(facts, "merge", side_effect=second_fails), self.assertRaises(ValueError):
            self.merge(["Акция", "Письма"], "Клуб")
        self.assertEqual(self.snapshot(), before)

    def test_stale_tab_does_not_merge_the_receiver(self):
        self.topic("Orca"), self.topic("Рилс Orca"), self.topic("Контент")
        old = self.ref("Рилс Orca")
        self.merge(["Рилс Orca"], "Orca")
        with self.assertRaisesRegex(ValueError, "список устарел"):
            review.merge(self.conn, [old], self.ref("Контент"))
        self.assertEqual(facts.find_topic(self.conn, "Orca")["name"], "Orca")

    def test_into_grandchild_without_ring_and_back(self):
        self.topic("Платформа", parent="Клуб"), self.topic("Кабинет", parent="Платформа"), self.topic("Прочее")
        before = self.snapshot()
        first = self.merge(["Клуб"], "Кабинет")
        depth = {t["name"]: t["depth"] for t in facts.list_topics(self.conn)}
        self.assertEqual(depth, {"Кабинет": 0, "Платформа": 1, "Прочее": 0})
        second = self.merge(["Платформа"], "Прочее")
        review.unmerge(self.conn, second["merges"])
        review.unmerge(self.conn, first["merges"])
        self.assertEqual(self.snapshot(), before)

    def test_random_chains_undone_in_reverse_restore_everything(self):
        rnd = random.Random(7)
        for _ in range(40):
            self.setUp()
            names = ["Клуб"]
            for i in range(7):
                self.fact(self.topic(f"Тема {i}", parent=rnd.choice(names + [None])), f"Факт {i}")
                names.append(f"Тема {i}")
            before, done = self.snapshot(), []
            for _ in range(4):
                a, b = rnd.sample([t["name"] for t in facts.list_topics(self.conn)], 2)
                done += self.merge([a], b)["merges"]
                self.assertEqual({t["id"] for t in facts.list_topics(self.conn) if t["depth"] == 0},
                                 {r[0] for r in self.conn.execute("SELECT id FROM topics WHERE parent_id IS NULL")})
            for merge_id in reversed(done):
                facts.undo_merge(self.conn, merge_id)
            self.assertEqual(self.snapshot(), before)
            self.conn.close()

    def test_undo_refuses_when_receiver_took_the_old_name(self):
        self.topic("Клуб Незаменимые")
        merged = self.merge(["Клуб Незаменимые"], "Клуб")
        facts.rename_topic(self.conn, "Клуб", "Клуб Незаменимые")
        with self.assertRaisesRegex(ValueError, "переименуй"):
            review.unmerge(self.conn, merged["merges"])

    def test_part_name_is_matched_by_whole_words(self):
        for text, name, found in (("Закончить работу", "Бот", False), ("Бот отвечает", "Бот", True),
                                  ("Цена SimpleClaw", "Simple Claw", True), ("Правим club-landing", "Club Landing", True)):
            self.assertEqual(facts.names_topic(text, name), found, text)

    def test_undo_refuses_when_target_was_merged_further(self):
        self.topic("Акция", parent="Клуб"), self.topic("Бизнес")
        first = self.merge(["Акция"], "Клуб")
        second = self.merge(["Клуб"], "Бизнес")
        with self.assertRaisesRegex(ValueError, "сначала верни"):
            review.unmerge(self.conn, first["merges"])
        review.unmerge(self.conn, second["merges"])
        review.unmerge(self.conn, first["merges"])
        self.assertEqual(facts.find_topic(self.conn, "Акция")["name"], "Акция")

    def test_undo_does_not_make_a_ring_of_parents(self):
        self.topic("Акция", parent="Клуб"), self.topic("Письма", parent="Акция")
        merged = self.merge(["Акция"], "Клуб")
        facts.set_parent(self.conn, "Письма", None)
        facts.set_parent(self.conn, "Клуб", "Письма")
        review.unmerge(self.conn, merged["merges"])
        names = [t["name"] for t in facts.list_topics(self.conn)]
        self.assertEqual(sorted(names), ["Акция", "Клуб", "Письма"])


class MergeDuringSyncTests(ReviewCase):
    """Модель думает минутами, а человек в это время сливает темы."""

    def candidate(self, topic, text):
        self.conn.execute("""INSERT INTO fact_candidates (record_id, topic, topic_kind, type, text, valid_from)
                             VALUES (1, ?, 'project', 'state', ?, ?)""", (topic, text, FRESH))
        self.conn.commit()

    def test_fact_lands_in_the_receiver_and_merged_root_waits(self):
        self.cfg["llm"].update(base_url="http://x", model="m")
        self.topic("Акция", parent="Клуб"), self.topic("Архив"), self.topic("Прочее")
        self.candidate("Акция", "Скидка 20%"), self.candidate("Архив", "Архив переехал")
        other = db.connect(self.cfg["db_path"])

        def answer(*_):
            if facts.find_topic(other, "Акция")["name"] == "Акция":
                facts.merge(other, "Акция", "Клуб"), facts.merge(other, "Архив", "Прочее")
                facts.get_or_create_topic(other, "Здоровье"), other.commit()
            return '{"ops": [{"candidate": 1, "op": "add"}]}'

        for left in (1, 0):
            with mock.patch.object(summarize, "chat", side_effect=answer):
                consolidate.run(self.conn, self.cfg, log=lambda _: None)
            self.assertEqual(consolidate.pending_count(self.conn), left)
        found = {(f["text"], f["topic_name"]) for f in pages._facts(self.conn, "1")}
        self.assertEqual(found, {("Скидка 20%", "Клуб"), ("Архив переехал", "Прочее")})
        other.close()

    def test_next_batch_sees_the_tree_as_it_is_now(self):
        self.cfg["llm"].update(base_url="http://x", model="m")
        self.cfg["knowledge"]["batch_size"] = 1
        self.topic("Бизнес")
        self.fact(self.club, "Цена 990 ₽", FRESH, "state")
        self.candidate("Клуб", "Скидка 20%"), self.candidate("Клуб", "Цена 990 ₽")
        other, asked = db.connect(self.cfg["db_path"]), []

        def answer(llm, system, user):
            asked.append(user)
            if len(asked) == 1:
                facts.merge(other, "Клуб", "Бизнес")
            return '{"ops": [{"candidate": 1, "op": "add"}]}'

        with mock.patch.object(summarize, "chat", side_effect=answer):
            consolidate.run(self.conn, self.cfg, log=lambda _: None)
            self.assertEqual((len(asked), consolidate.pending_count(self.conn)), (1, 1))
            consolidate.run(self.conn, self.cfg, log=lambda _: None)
        self.assertIn("Цена 990 ₽", asked[1].split("Кандидаты")[0])
        other.close()


if __name__ == "__main__":
    unittest.main()
