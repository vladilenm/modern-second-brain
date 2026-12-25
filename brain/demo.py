"""`brain demo`: панель с выдуманным бизнесом — посмотреть, снять ролик, показать на лендинге.

Все люди, компании и цифры придуманы. Даты считаются от сегодняшнего дня. Спека:
docs/superpowers/specs/2026-12-25-demo-design.md.
"""
from __future__ import annotations

import copy
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, Optional

from . import config, db, facts, projects
from .connectors.base import Record

STUDIO, COURSE, CORP, SITE = "Глина и свет", "Курс «Первая чашка»", "Корпоративные мастер-классы", "Сайт студии"
ME, MARINA, IGOR = "Анна Соколова", "Марина, реклама", "Игорь, аренда"

# (имя, вид, часть чего, синонимы)
TOPICS = (
    (ME, "self", None, ()), (STUDIO, "project", None, ("студия",)), (COURSE, "project", STUDIO, ("курс",)),
    (SITE, "project", STUDIO, ("glina-site",)), ("Осенний набор", "project", STUDIO, ()),
    (CORP, "project", None, ("корпоративы",)), ("Контент", "area", None, ()),
    ("Видео про первый обжиг", "project", "Контент", ()), ("Рилс про первый обжиг", "project", "Контент", ()),
    (MARINA, "person", None, ()), (IGOR, "person", None, ()),
)

# ключ: (источник, дней назад, папка, название, кратко, ключевые слова, знания, текст)
RECORDS = {
    "price": ("claude_code", 1, "~/dev/glina-site", "Цена курса и тарифы",
              "Сравнили три варианта цены курса «Первая чашка» и остановились на двух тарифах: 4 900 ₽ без проверки работ и "
              "9 900 ₽ с проверкой.", "цена, тарифы, курс",
              "[decision] Два тарифа курса: 4 900 ₽ и 9 900 ₽ с проверкой работ\n[decision] Скидок на старте нет — вместо них бонусный урок\n"
              "[todo] Поменять цены на странице курса",
              "Анна: Три тарифа путают людей, на созвоне все спрашивали, чем отличается средний.\n"
              "Ассистент: Тогда оставь два: самостоятельно и с проверкой. Разница понятна без таблицы.\n"
              "Анна: Да. 4 900 и 9 900. И никаких скидок на старте, лучше подарю урок про глазурь."),
    "vector": ("gmail", 1, None, "Мастер-класс для «Вектора»: дата и состав",
               "Компания «Вектор» подтвердила мастер-класс на 24 человека и просит договор до конца недели.",
               "вектор, договор, корпоратив", "[decision] Мастер-класс для «Вектора» — 24 человека, выезд к ним в офис\n"
               "[todo] Отправить договор «Вектору»",
               "Здравствуйте, Анна! Подтверждаем 24 человека, проводим у нас в офисе. Пришлите, пожалуйста, договор до конца "
               "недели, чтобы бухгалтерия успела оплатить. Ольга, «Вектор»."),
    "ads": ("chatgpt_export", 1, None, "Разбор рекламы за неделю",
            "Реклама курса привела 38 заявок по 412 ₽; лучшим оказалось видео с первой чашкой дочери.", "реклама, заявки, видео",
            "[fact] 38 заявок по 412 ₽ за неделю\n[decision] Бюджет оставляем на видео с дочерью",
            "Анна: Вот выгрузка от Марины, что здесь важно?\nАссистент: 38 заявок, в среднем 412 ₽. Видео с дочерью даёт заявку "
            "за 290 ₽, картинки — за 700 ₽. Я бы оставил бюджет на видео."),
    "page": ("claude_code", 2, "~/dev/glina-site", "Страница курса: первый экран",
             "Переписали первый экран страницы курса и убрали форму из пяти полей.", "страница, форма, курс",
             "[decision] В форме заявки только имя и телефон\n[fix] Кнопка оплаты снова видна на телефоне",
             "Анна: На телефоне кнопку оплаты закрывает чат.\nАссистент: Поднял кнопку выше и спрятал чат на странице оплаты. "
             "Форму сократил до имени и телефона."),
    "rent": ("gmail", 3, None, "Аренда: новые условия",
             "Арендодатель поднимает аренду до 95 000 ₽ и ждёт ответа.", "аренда, договор",
             "[fact] Аренда с нового месяца — 95 000 ₽\n[todo] Ответить Игорю про продление",
             "Анна, добрый день. С нового месяца аренда 95 000 рублей. Если подписываем на год, оставлю 88 000. "
             "Жду ответа до пятницы. Игорь."),
    "plan": ("notion", 4, None, "План на квартал",
             "Главный фокус квартала — запуск курса; корпоративы берём не больше двух в месяц.", "план, фокус, квартал",
             "[decision] Не больше двух корпоративов в месяц\n[decision] Фокус квартала — запуск курса",
             "Главное: запустить «Первую чашку» и набрать 60 учеников. Корпоративы — не больше двух в месяц, иначе курс "
             "не допишу. Открытие второй студии не обсуждаем до лета."),
    "lessons": ("claude_code", 5, "~/dev/glina-course", "Программа курса: 8 уроков",
                "Собрали программу курса из восьми уроков; урок про глазурь стал бонусом.", "программа, уроки",
                "[decision] В курсе 8 уроков, глазурь — бонус\n[todo] Записать уроки 6–8",
                "Анна: Двенадцать уроков никто не досмотрит.\nАссистент: Тогда восемь: от куска глины до обжига. Глазурь вынесем в бонус."),
    "chat": ("telegram", 6, None, "Пост: почему первая чашка всегда кривая",
             "Пост собрал рекордные 214 сохранений: людям близка история про неидеальную чашку.", "пост, сохранения",
             "[fact] 214 сохранений — рекорд канала",
             "Моя первая чашка протекала. Я храню её на полке над раковиной и показываю каждому, кто говорит «у меня руки не "
             "оттуда». Кривая чашка — это не провал, это первая чашка."),
    "marina": ("chatgpt_export", 8, None, "Договорённости с Мариной",
               "Марина ведёт рекламу до конца набора, отчёт присылает по понедельникам.", "марина, реклама, отчёт",
               "[decision] Отчёт по рекламе — каждый понедельник\n[fact] Оплата Марине — 35 000 ₽ в месяц",
               "Анна: Помоги зафиксировать договорённости с таргетологом.\nАссистент: Марина ведёт рекламу до конца набора, "
               "35 000 ₽ в месяц, отчёт по понедельникам, бюджет выше 50 000 ₽ согласует с тобой."),
    "firing": ("claude_code", 10, "~/dev/glina-site", "Калькулятор обжига на сайте",
               "Сделали калькулятор стоимости обжига; считает по объёму изделия.", "калькулятор, обжиг",
               "[decision] Стоимость обжига считаем по объёму, а не по весу",
               "Анна: Люди пишут в личку, сколько стоит обжечь вазу.\nАссистент: Добавил калькулятор: высота, ширина, цена сразу."),
    "team": ("notion", 13, None, "Кто что делает в студии",
             "Два преподавателя закрывают будни, выходные ведёт Анна.", "преподаватели, расписание",
             "[fact] В студии два преподавателя", "Лиза — вторник и четверг, Павел — среда и пятница, выходные — я."),
    "old_price": ("claude_code", 26, "~/dev/glina-site", "Первая версия тарифов курса",
                  "Тогда выбрали три тарифа: 3 900, 6 900 и 12 900 ₽.", "цена, тарифы",
                  "[decision] Три тарифа курса: 3 900, 6 900 и 12 900 ₽",
                  "Анна: Давай сделаем три тарифа, как у всех.\nАссистент: 3 900, 6 900 и 12 900 ₽."),
    "autumn": ("notion", 48, None, "Осенний набор: итоги",
               "Осенний набор закрыт: 31 ученик, лучше всего сработал разбор работ в прямом эфире.", "набор, итоги",
               "[fact] 31 ученик осенью", "31 ученик. Лучше всего сработал эфир с разбором работ. Рассылка дала всего 2 заявки."),
    "gift": ("chatgpt_export", 40, None, "Подарочные сертификаты",
             "Обсудили сертификаты на занятие; решили вернуться к ним позже.", "сертификаты",
             "[todo] Сверстать подарочный сертификат", "Анна: Хочу сертификаты.\nАссистент: Начни с одного номинала — занятие на двоих."),
}

# (ключ, тема, вид факта, дней назад, текст, запись, что ещё: due — срок в днях от сегодня, done — закрыт N дней назад,
#  replaces — ключ прежнего факта, conflict — пометка расхождения)
FACTS = (
    ("tariffs3", COURSE, "state", 26, "Три тарифа: 3 900, 6 900 и 12 900 ₽", "old_price", {}),
    (None, COURSE, "state", 1, "Два тарифа: 4 900 ₽ без проверки работ и 9 900 ₽ с проверкой", "price", {"replaces": "tariffs3"}),
    (None, COURSE, "decision", 1, "Скидок на старте нет — вместо них бонусный урок про глазурь", "price", {}),
    (None, COURSE, "task", 1, "Поменять цены на странице курса", "price", {"due": 1}),
    (None, COURSE, "task", 5, "Записать уроки 6–8", "lessons", {"due": 6}),
    (None, COURSE, "decision", 5, "В курсе 8 уроков, глазурь — бонус", "lessons", {}),
    (None, COURSE, "state", 1, "Заявка с рекламы стоит 412 ₽, за неделю их 38", "ads", {}),
    (None, COURSE, "priority", 4, "Набрать 60 учеников на первый поток", "plan", {"due": 30}),
    (None, COURSE, "task", 9, "Дописать сценарий пятого урока", "lessons", {"done": 1}),
    (None, STUDIO, "state", 13, "В студии два преподавателя: Лиза и Павел", "team", {}),
    (None, STUDIO, "decision", 4, "Вторую студию не обсуждаем до лета", "plan", {}),
    (None, STUDIO, "decision", 10, "Стоимость обжига считаем по объёму, а не по весу", "firing", {}),
    (None, STUDIO, "task", 40, "Сверстать подарочный сертификат", "gift", {}),
    (None, STUDIO, "idea", 6, "Полка «первых кривых чашек» в студии — фотозона для учеников", "chat", {}),
    (None, SITE, "decision", 2, "В форме заявки только имя и телефон", "page", {}),
    (None, SITE, "task", 3, "Поднять кнопку оплаты на телефоне", "page", {"done": 2}),
    (None, SITE, "task", 33, "Добавить отзывы осенних учеников", "autumn", {}),
    (None, "Осенний набор", "state", 48, "31 ученик", "autumn", {}),
    (None, "Осенний набор", "task", 47, "Собрать отзывы у тех, кто дошёл до конца", "autumn", {}),
    (None, "Осенний набор", "task", 45, "Разослать записи эфиров", "autumn", {}),
    (None, CORP, "decision", 1, "Для «Вектора» — выездной мастер-класс на 24 человека", "vector", {}),
    (None, CORP, "agreement", 1, "Отправить «Вектору» договор до конца недели", "vector", {"due": 2}),
    (None, CORP, "decision", 4, "Не больше двух корпоративов в месяц", "plan", {}),
    (None, CORP, "state", 20, "Корпоративный мастер-класс стоит 3 500 ₽ с человека", None,
     {"conflict": "в письме «Вектору» указано 3 900 ₽ с человека"}),
    (None, "Контент", "state", 6, "Рекорд канала — 214 сохранений у поста про кривую чашку", "chat", {}),
    (None, "Контент", "idea", 6, "Серия «Моя первая чашка»: истории учеников", "chat", {}),
    (None, "Видео про первый обжиг", "task", 21, "Снять открытие печи одним кадром", None, {}),
    (None, "Рилс про первый обжиг", "idea", 19, "Начать со звука, с которым остывает глазурь", None, {}),
    (None, MARINA, "agreement", 8, "Марина присылает отчёт по рекламе каждый понедельник", "marina", {}),
    (None, MARINA, "state", 8, "Оплата Марине — 35 000 ₽ в месяц", "marina", {}),
    (None, IGOR, "state", 3, "Аренда 95 000 ₽ в месяц, при договоре на год — 88 000 ₽", "rent", {}),
    (None, IGOR, "agreement", 3, "Ответить Игорю про договор на год", "rent", {"due": -2}),
    (None, ME, "priority", 4, "Главное в этом квартале — запуск курса «Первая чашка»", "plan", {}),
    (None, ME, "state", 13, "Выходные занятия Анна ведёт сама", "team", {}),
)

DAY_TEXT = ("Главное вчера — определились с ценой курса: два тарифа, 4 900 и 9 900 ₽, без стартовых скидок. «Вектор» "
            "подтвердил мастер-класс на 24 человека и ждёт договор до конца недели. Осталось поменять цены на странице курса.")
QUESTION = "Собери короткий статус по курсу для Марины"
ANSWER = """**Курс «Первая чашка»: где мы сейчас**

- Тарифов теперь два: 4 900 ₽ без проверки работ и 9 900 ₽ с проверкой {price}
- Скидок на старте не будет, вместо них — бонусный урок про глазурь {price}
- За неделю пришло 38 заявок по 412 ₽, лучше всего работает видео с дочерью {ads}
- В программе 8 уроков, осталось записать 6–8 {lessons}

Цены на странице ещё старые. До обновления страницы рекламу лучше не усиливать."""


def build(cfg: dict, now: Optional[datetime] = None) -> None:
    """Собрать демо-базу с нуля по адресу cfg["db_path"]."""
    now = (now or datetime.now(timezone.utc)).replace(microsecond=0)
    path = Path(cfg["db_path"])
    path.parent.mkdir(parents=True, exist_ok=True)
    for old in (path, Path(f"{path}-wal"), Path(f"{path}-shm")):
        if old.exists():
            old.unlink()

    local = now.astimezone()

    def at(days: int, hour: int = 12) -> str:
        """Столько дней назад, днём по местному времени; сегодняшнее — не позже текущего часа."""
        when = local.replace(hour=hour, minute=0, second=0) - timedelta(days=days)
        return min(when, local).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    conn = db.connect(str(path))
    try:
        ids: Dict[str, int] = {}
        for n, (key, (source, days, project, title, summary, words, atoms, body)) in enumerate(RECORDS.items()):
            when = at(days, 10 + n % 8)
            db.upsert(conn, Record(source, f"demo-{key}", title, body, when, started_at=when, project=project,
                                   kind="document" if source in ("notion", "telegram") else "dialog"))
            rid = conn.execute("SELECT id FROM records WHERE external_id = ?", (f"demo-{key}",)).fetchone()[0]
            conn.execute("""UPDATE records SET summary = ?, keywords = ?, atoms = ?, summarized_hash = content_hash,
                                summarized_at = ? WHERE id = ?""", (summary, words, atoms, when, rid))
            db.reindex(conn, rid)
            ids[key] = rid
        for name, kind, parent, aliases in TOPICS:
            topic = facts.get_or_create_topic(conn, name, kind, now=at(60), parent=parent)
            for alias in aliases:
                facts.add_alias(conn, topic["id"], alias)
        made: Dict[str, int] = {}
        for key, topic, type_, days, text, rec, more in FACTS:
            due = (local.date() + timedelta(days=more["due"])).isoformat() if "due" in more else None
            fid = facts.add_fact(conn, facts.find_topic(conn, topic)["id"], type_, text, at(days), "model", due=due,
                                 record_id=ids.get(rec), now=at(days))
            if key:
                made[key] = fid
            if "replaces" in more:
                facts.change_status(conn, made[more["replaces"]], "replaced", replaced_by=fid, closed_at=at(days), now=at(days))
            if "done" in more:
                facts.add_source(conn, fid, ids[rec], at(more["done"]))
                facts.change_status(conn, fid, "done", closed_at=at(more["done"]), now=at(more["done"]))
            if "conflict" in more:
                facts.set_conflict(conn, fid, more["conflict"], now=at(1))
        conn.execute("INSERT INTO digests (kind, start, text, tries, created_at) VALUES ('day', ?, ?, 1, ?)",
                     ((local.date() - timedelta(days=1)).isoformat(), DAY_TEXT, at(0, 7)))
        _chat(conn, ids, at(0, 9))
        conn.commit()
    finally:
        conn.close()
    path.with_name("status.json").write_text(json.dumps({"state": "idle", "finished_at": at(0, local.hour)}), encoding="utf-8")


def _chat(conn, ids: Dict[str, int], when: str) -> None:
    from . import ask
    text = ANSWER.format(**{k: f"[id {v}]" for k, v in ids.items()})
    topic = facts.find_topic(conn, COURSE)["id"]
    chat = conn.execute("INSERT INTO chats (title, topic_id, created_at, updated_at) VALUES (?, ?, ?, ?)",
                        (QUESTION, topic, when, when)).lastrowid
    meta = json.dumps({"sources": ask.sources(conn, text, text)}, ensure_ascii=False)
    conn.executemany("INSERT INTO chat_messages (chat_id, role, text, meta, created_at) VALUES (?, ?, ?, ?, ?)",
                     [(chat, "user", QUESTION, None, when), (chat, "assistant", text, meta, when)])


def settings(real: dict, folder: Path) -> dict:
    """Настройки демо: свои база и config.json. От настоящих — только модель, чтобы работал раздел «Спросить»."""
    folder.mkdir(parents=True, exist_ok=True)
    os.environ["BRAIN_CONFIG"] = str(folder / "config.json")
    os.environ.pop("BRAIN_DB", None)
    cfg = copy.deepcopy(config.DEFAULTS)
    cfg["db_path"] = str(folder / "brain.db")
    cfg["llm"] = copy.deepcopy(real["llm"])
    cfg["ask"] = copy.deepcopy(real.get("ask") or cfg["ask"])
    cfg["knowledge"].update(enabled=True, owner=ME)
    for name in ("gmail", "telegram", "notion"):
        cfg["sources"][name]["enabled"] = True
    cfg["demo"] = True
    config.write_raw({"setup": {"done": True}, "llm": {k: cfg["llm"].get(k, "") for k in ("base_url", "model")}})
    projects.configure(cfg)
    return cfg


def run(real: dict, port: int, open_browser: bool = True) -> int:
    from . import server
    cfg = settings(real, Path(real["db_path"]).expanduser().parent / "demo")
    if server.read_state(cfg) is None:  # уже открытое демо не пересобираем под работающим сервером
        build(cfg)
    return server.serve(cfg, port=port, open_browser=open_browser)
