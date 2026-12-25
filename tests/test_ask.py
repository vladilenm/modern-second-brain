"""«Спросить»: поиск по просьбе модели, источники, остановка и ошибки. Модель подставная."""
import http.client
import http.server
import json
import os
import socket
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _pin_security  # noqa: F401,E402 — первым: тесты не трогают связку ключей
from brain import ask, config, db, facts, server
from test_views import card, make_cfg, record

DAY = "2026-12-20T10:00:00Z"


class AskCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.cfg = make_cfg(self.tmp)
        self.cfg["llm"].update(base_url="http://x/v1", model="m", max_input_chars=60000)
        self.conn = db.connect(self.cfg["db_path"])
        self.addCleanup(self.conn.close)
        self.rec = record(self.conn, "a", DAY, title="Оплата клуба")
        card(self.conn, self.rec, "[decision] Берём Prodamus", "Выбрали платёжный сервис", "оплата")
        self.club = facts.get_or_create_topic(self.conn, "Клуб", "project")
        self.fact = facts.add_fact(self.conn, self.club["id"], "decision", "Оплата через Prodamus", DAY, "model")
        self.conn.commit()
        self.sent = []

    def ask(self, answers, text="Что с оплатой?", **payload):
        """Прогнать вопрос; answers — ответы модели по очереди, каждый строкой или списком кусков."""
        queue = list(answers)

        def fake(llm, messages, opened=None):
            self.sent.append([dict(m) for m in messages])
            reply = queue.pop(0)
            yield from ([reply] if isinstance(reply, str) else reply)

        with mock.patch.object(ask, "stream", fake):
            return list(ask.prepare(self.conn, self.cfg, dict(payload, text=text)))

    def count(self, table):
        return self.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


class AnswerTests(AskCase):
    def test_answer_from_first_search_with_sources(self):
        events = self.ask([["Берём ", f"Prodamus [id {self.rec}, №{self.fact}]. Выдумка [id 999]."]])
        self.assertIn("Выбрали платёжный сервис", self.sent[0][-1]["content"])
        self.assertEqual([e["delta"] for e in events if "delta" in e][0], "Берём ")
        done = events[-1]["done"]
        self.assertEqual([(s["kind"], s["id"]) for s in done["message"]["sources"]],
                         [("record", self.rec), ("fact", self.fact)])
        saved = ask.chat(self.conn, done["chat"])
        self.assertEqual((saved["title"], [m["role"] for m in saved["messages"]]), ("Что с оплатой?", ["user", "assistant"]))

    def test_model_asks_to_look_then_answers(self):
        look = '```json\n{"look": [{"tool": "topic", "name": "Клуб"}, {"tool": "set_status", "id": 1}]}\n```'
        events = self.ask([[look[:9], look[9:]], "Готово"])
        self.assertIn("Смотрю тему «Клуб»", [e.get("step") for e in events])
        self.assertEqual("".join(e.get("delta", "") for e in events), "Готово")
        self.assertIn("## topic name=Клуб", self.sent[1][-1]["content"])

    def test_writing_tools_are_not_available(self):
        self.assertEqual(ask.looks_in('{"look": [{"tool": "remember", "text": "x"}, {"tool": "set_status", "id": 1}]}'), [])
        self.assertFalse({"remember", "set_status"} & set(ask.TOOLS))

    def test_words_before_json_are_taken_back(self):
        events = self.ask(['Поищу. {"look": [{"tool": "recent"}]}', "Ответ"])
        self.assertIn({"reset": True}, events)
        self.assertEqual(events[-1]["done"]["message"]["text"], "Ответ")

    def test_answer_that_is_json_or_code_is_still_shown(self):
        self.assertEqual(self.ask(['```\nls\n```'])[-1]["done"]["message"]["text"], "```\nls\n```")

    def test_endless_looking_stops_with_error_and_saves_nothing(self):
        looks = ['{"look": [{"tool": "search", "query": "слово %d"}]}' % i for i in range(ask.ROUNDS + 1)]
        events = self.ask(looks)
        self.assertIn("не ответила", events[-1]["error"])
        self.assertIn("Искать больше нельзя", self.sent[-1][-1]["content"])
        self.assertEqual((self.count("chats"), self.count("chat_messages")), (0, 0))

    def test_context_is_limited(self):
        self.cfg["llm"]["max_input_chars"] = 300
        self.ask(["Ответ"])
        self.assertLess(len(self.sent[0][-1]["content"]), 700)

    def test_chat_goes_on_and_remembers_sources(self):
        first = self.ask([f"Prodamus [id {self.rec}]"])[-1]["done"]
        with mock.patch.object(ask, "run_look", return_value="пусто"):
            second = self.ask([f"Да, он [id {self.rec}]"], text="Точно?", chat=first["chat"])[-1]["done"]
        self.assertEqual([m["content"] for m in self.sent[1][1:3]], ["Что с оплатой?", f"Prodamus [id {self.rec}]"])
        self.assertEqual(second["chat"], first["chat"])
        self.assertEqual(len(second["message"]["sources"]), 1)

    def test_topic_chat_gets_topic_page_and_survives_topic_removal(self):
        done = self.ask(["Ок"], topic="Клуб")[-1]["done"]
        self.assertIn("## topic name=Клуб", self.sent[0][-1]["content"])
        self.assertEqual(ask.chat(self.conn, done["chat"])["topic"], "Клуб")
        facts.get_or_create_topic(self.conn, "Бизнес"), self.conn.commit()
        facts.merge_topics(self.conn, "Клуб", "Бизнес")
        self.assertIn("done", self.ask(["Ок"], chat=done["chat"])[-1])

    def test_stop_keeps_what_has_come(self):
        with mock.patch.object(ask, "stream", lambda *_: iter(["Первая часть", " и вторая"])):
            events = ask.prepare(self.conn, self.cfg, {"text": "Вопрос"})
            for event in events:
                if "delta" in event:
                    break
            events.close()
        [chat] = ask.state(self.conn, self.cfg)["chats"]
        answer = ask.chat(self.conn, chat["id"])["messages"][-1]
        self.assertEqual((answer["text"], answer["stopped"]), ("Первая часть", True))

    def test_stop_while_model_is_silent(self):
        flag, released = threading.Event(), threading.Event()

        def silent(*_):
            released.wait(5)
            yield "Поздно"

        with mock.patch.object(ask, "stream", silent):
            events = []
            started = time.time()
            for event in ask.prepare(self.conn, self.cfg, {"text": "Вопрос"}, flag.is_set):
                events.append(event)
                if event == {"step": "Думаю"}:
                    flag.set()
        released.set()
        self.assertLess(time.time() - started, 2)
        self.assertEqual(events[-1], {"stopped": True})
        self.assertEqual(self.count("chats"), 0)

    def test_chat_deleted_during_answer_does_not_come_back(self):
        first = self.ask(["Ок"])[-1]["done"]["chat"]
        with mock.patch.object(ask, "stream", lambda *_: iter(["Ответ"])):
            for event in ask.prepare(self.conn, self.cfg, {"text": "Ещё", "chat": first}):
                if "delta" in event:
                    ask.delete(self.conn, first)
        self.assertEqual((event, self.count("chats"), self.count("chat_messages")), ({"stopped": True}, 0, 0))
        self.assertGreater(self.ask(["Ок"])[-1]["done"]["chat"], first)  # номер удалённого не переходит новому

    def test_unfinished_answer_is_marked(self):
        def broken(*_):
            yield "Половина"
            raise ask.Cut("связь с провайдером оборвалась")

        with mock.patch.object(ask, "stream", broken):
            message = list(ask.prepare(self.conn, self.cfg, {"text": "Вопрос"}))[-1]["done"]["message"]
        self.assertEqual((message["text"], message["cut"]), ("Половина", "связь с провайдером оборвалась"))

    def test_sources_closed_from_the_model_are_not_seen(self):
        db.upsert(self.conn, db.Record("gmail", "c", "Клиника", "оплата лечения секретное", DAY))
        self.conn.commit()
        rid = self.conn.execute("SELECT id FROM records WHERE source = 'gmail'").fetchone()[0]
        looks = ('{"look": [{"tool": "get_record", "id": %d}, {"tool": "recent", "days": 3650}, '
                 '{"tool": "search", "query": "лечения"}]}' % rid)
        self.ask([looks, "Ок"], text="оплата")
        self.assertIn("Клиника", str(self.sent))
        self.sent.clear()
        self.cfg["sources"]["gmail"]["summarize"] = False
        self.ask([looks, "Ок"], text="оплата")
        self.assertNotIn("Клиника", str(self.sent))
        self.assertNotIn("секретное", str(self.sent))
        self.assertIn("Выбрали платёжный сервис", str(self.sent))

    def test_long_record_can_be_read_to_the_end(self):
        body = "".join(f"<{i:05d}>" for i in range(5000))
        rid = record(self.conn, "long", DAY, body=body)
        got, offset = "", 0
        for _ in range(9):
            text = ask.run_look(self.cfg, {"tool": "get_record", "args": {"id": rid, "offset": offset}})
            self.assertLessEqual(len(text), ask.LOOK_CHARS)
            got += text.split("):\n", 1)[1].split("\n\n…продолжение")[0]
            if "offset=" not in text.split("\n", 1)[1]:
                break
            offset = int(text.rsplit("offset=", 1)[1])
        self.assertEqual(got, body)

    def test_example_of_protocol_inside_answer_is_an_answer(self):
        text = "Чат ищет по базе так: " + "модель просит панель. " * 12 + '{"look": [{"tool": "recent"}]}'
        self.assertIsNone(ask.looks_in(text))
        self.assertIsNone(ask.looks_in('Пример {"look": [{"tool": "recent"}]} — и так далее'))
        self.assertEqual(ask.looks_in('{"look": [{"tool": ["search"]}, {"tool": "recent", "days": {}}]}'),
                         [{"tool": "recent", "args": {}}])

    def test_refs(self):
        self.assertEqual(ask.refs("[id 1, 2] и [№3; id 4, 2026-12-20] [ID 5]"),
                         [("record", 1), ("record", 2), ("fact", 3), ("record", 4), ("record", 5)])
        self.assertEqual(ask.refs("[Android 14] [№123 от 5 мая] [Договор №7] paid 2"), [])
        self.assertEqual(ask.known_refs("- [№7] Цена — 2026-12-01, id 5, id 6\npaid 2, заказ №1, id 9"),
                         {("fact", 7), ("record", 5), ("record", 6)})

    def test_long_history_fits_the_limit(self):
        self.cfg["llm"]["max_input_chars"] = 20000
        chat = self.ask(["а" * 50000])[-1]["done"]["chat"]
        for _ in range(2):
            self.ask(["б" * 50000], chat=chat)
        self.assertLess(sum(len(m["content"]) for m in self.sent[-1]), 20000 + len(ask.PROMPT) + 500)

    def test_topic_merge_moves_chats_and_back(self):
        chat = self.ask(["Ок"], topic="Клуб")[-1]["done"]["chat"]
        facts.get_or_create_topic(self.conn, "Бизнес"), self.conn.commit()
        _, merge = facts.merge(self.conn, "Клуб", "Бизнес")
        self.assertEqual(ask.chat(self.conn, chat)["topic"], "Бизнес")
        facts.undo_merge(self.conn, merge)
        self.assertEqual(ask.chat(self.conn, chat)["topic"], "Клуб")

    def test_bad_questions(self):
        for payload in ({}, {"text": " "}, {"text": "x" * 5000}, {"text": "а", "chat": 77}, {"text": "а", "chat": "1"},
                        {"text": "а", "topic": "нет такой"}):
            with self.assertRaises(ValueError):
                ask.prepare(self.conn, self.cfg, payload)
        self.cfg["llm"]["model"] = ""
        with self.assertRaisesRegex(ValueError, "подключи модель"):
            ask.prepare(self.conn, self.cfg, {"text": "а"})

    def test_delete(self):
        done = self.ask(["Ок"])[-1]["done"]
        ask.delete(self.conn, done["chat"])
        self.assertEqual((self.count("chats"), self.count("chat_messages")), (0, 0))

    def test_own_model_until_provider_changes(self):
        with mock.patch.dict(os.environ, {"BRAIN_CONFIG": str(self.tmp / "config.json")}):
            ask.save_model(self.cfg, "умная")
            self.assertEqual(json.loads((self.tmp / "config.json").read_text())["ask"]["model"], "умная")
            self.assertEqual(config.DEFAULTS["ask"]["model"], "")
        self.assertEqual(ask.settings(self.cfg)["model"], "умная")
        self.assertEqual(self.cfg["llm"]["model"], "m")  # пересказы остаются на своей
        self.cfg["llm"]["base_url"] = "http://y/v1"
        self.assertEqual(ask.settings(self.cfg)["model"], "m")


class Provider(http.server.BaseHTTPRequestHandler):
    reply = (200, "text/event-stream", b"")

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        status, ctype, body = Provider.reply
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class HttpTests(AskCase):
    """Настоящий HTTP с обеих сторон: провайдер — поток и целый ответ, панель — строки JSON."""

    def setUp(self):
        super().setUp()
        self.provider = self.start(http.server.HTTPServer(("127.0.0.1", 0), Provider))
        self.cfg["llm"].update(base_url=f"http://127.0.0.1:{self.provider.server_port}/v1", api_key="k")

    def start(self, httpd):
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        return httpd

    def text(self, status, ctype, body):
        Provider.reply = (status, ctype, body.encode())
        return "".join(ask.stream(ask.settings(self.cfg), [{"role": "user", "content": "?"}]))

    def test_stream_whole_answer_and_errors(self):
        sse = ': ping\n\ndata: {"choices": [{"delta": {"role": "assistant"}}]}\n\n' \
              'data: {"choices": [{"delta": {"content": "При"}}]}\n\ndata: {"choices": [{"delta": {"content": "вет"}}]}\n\n' \
              'data: {"choices": [], "usage": {}}\n\ndata: [DONE]\n\n'
        self.assertEqual(self.text(200, "text/event-stream", sse), "Привет")
        whole = json.dumps({"choices": [{"message": {"content": "Целиком"}}]})
        self.assertEqual(self.text(200, "application/json", whole), "Целиком")
        cut = 'data: {"choices": [{"delta": {"content": "Поло"}}]}\n\n'
        length = 'data: {"choices": [{"delta": {"content": "Поло"}, "finish_reason": "length"}]}\n\ndata: [DONE]\n\n'
        for body in (cut, length):
            with self.assertRaises(ask.Cut):
                self.text(200, "text/event-stream", body)
        ends = 'data: {"choices": [{"delta": {"content": "Всё"}, "finish_reason": "stop"}]}\n\n'
        self.assertEqual(self.text(200, "text/event-stream", ends), "Всё")
        for reply, reason in (((401, "application/json", '{"error": "bad key"}'), "HTTP 401"),
                              ((200, "text/event-stream", 'data: {"error": {"message": "лимит"}}\n\n'), "лимит"),
                              ((200, "text/event-stream", "data: null\n\n"), "непонятный"),
                              ((200, "application/json", "<html>"), "непонятный")):
            with self.assertRaisesRegex(RuntimeError, reason):
                self.text(*reply)

    def test_panel_endpoint(self):
        httpd, app = server.make_server(self.cfg, port=0)
        self.start(httpd)
        base = f"http://127.0.0.1:{app.port}"

        def call(path, body=None):
            req = urllib.request.Request(base + path, data=None if body is None else json.dumps(body).encode(),
                                         headers={"Cookie": f"{server.COOKIE}={app.token}", "Origin": base,
                                                  "Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.read().decode()

        Provider.reply = (200, "text/event-stream", 'data: {"choices": [{"delta": {"content": "Да"}}]}\n\ndata: [DONE]\n\n'.encode())
        events = [json.loads(x) for x in call("/api/ask", {"text": "Вопрос"}).splitlines()]
        chat = events[-1]["done"]["chat"]
        self.assertEqual(json.loads(call(f"/api/ask/{chat}"))["messages"][1]["text"], "Да")
        self.assertEqual(json.loads(call("/api/ask"))["chats"][0]["title"], "Вопрос")
        with self.assertRaises(urllib.error.HTTPError) as bad:
            call("/api/ask", {"text": ""})
        self.assertEqual(bad.exception.code, 400)
        bad.exception.close()
        call(f"/api/ask/{chat}/delete", {})
        self.assertEqual(json.loads(call("/api/ask"))["chats"], [])

    def test_closed_page_and_stop_over_http(self):
        """Модель молчит: закрытая страница и «Стоп» обрывают запрос к провайдеру сразу, а не через тайм-аут."""
        httpd, app = server.make_server(self.cfg, port=0)
        self.start(httpd)
        silent = socket.socket()
        silent.bind(("127.0.0.1", 0))
        silent.listen(5)
        silent.settimeout(5)
        self.addCleanup(silent.close)
        self.cfg["llm"]["base_url"] = f"http://127.0.0.1:{silent.getsockname()[1]}/v1"
        head = {"Cookie": f"{server.COOKIE}={app.token}", "Origin": f"http://127.0.0.1:{app.port}", "Content-Type": "application/json"}

        def ask_and_wait(run):
            page = http.client.HTTPConnection("127.0.0.1", app.port, timeout=5)
            page.request("POST", "/api/ask", json.dumps({"text": "Вопрос", "run": run}), head)
            reply = page.getresponse()
            provider, _ = silent.accept()
            provider.settimeout(3)
            while b"\r\n\r\n" not in provider.recv(65536):
                pass
            provider.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n\r\n: ping\n\n")
            time.sleep(0.3)
            return page, reply, provider

        def hung_up(provider):
            try:
                while provider.recv(65536):
                    pass
            except ConnectionResetError:
                pass
            provider.close()

        page, reply, provider = ask_and_wait("a")
        stop = http.client.HTTPConnection("127.0.0.1", app.port, timeout=5)
        stop.request("POST", "/api/ask/stop", json.dumps({"run": "a"}), head)
        self.assertEqual(json.loads(stop.getresponse().read()), {"ok": True})
        self.assertEqual(json.loads(reply.read().splitlines()[-1]), {"stopped": True})
        hung_up(provider)
        page.close(), stop.close()

        page, reply, provider = ask_and_wait("b")
        reply.close(), page.close()
        hung_up(provider)          # тайм-аут сокета уронил бы тест
        for _ in range(20):
            if not app.asks:
                break
            time.sleep(0.1)
        self.assertEqual((app.asks, self.count("chats")), ({}, 0))


if __name__ == "__main__":
    unittest.main()
