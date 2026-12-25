"""Копия на сервере: что в неё уходит, вход, MCP по сети и запись обратно на Mac."""
from __future__ import annotations

import base64
import hashlib
import http.client
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qsl, urlencode, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _pin_security  # noqa: F401,E402
from test_views import make_cfg  # noqa: E402
from brain import cli, config, db, demo, facts, mirror, oauth, remote_client, remote_server  # noqa: E402

PASSWORD, KEY = "тестовая фраза для входа", "k" * 43
HASH = oauth.hash_password(PASSWORD)
CHATGPT, CLAUDE = "https://chatgpt.com/connector/oauth/abc", "https://claude.ai/api/mcp/auth_callback"
DAY = "2026-12-20T10:00:00Z"
VERIFIER = "v" * 50
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).decode().rstrip("=")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        env = mock.patch.dict(os.environ, {"BRAIN_CONFIG": str(self.tmp / "config.json")})
        env.start()
        self.addCleanup(env.stop)
        self.cfg = make_cfg(self.tmp)
        self.conn = db.connect(self.cfg["db_path"])
        self.addCleanup(self.conn.close)
        self.httpd = remote_server.make_server(str(self.tmp / "srv"), "https://brain.test", HASH, oauth.sha(KEY), port=0)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        self.port = self.httpd.server_address[1]
        self.app = self.httpd.RequestHandlerClass.app
        self.server = remote_client.Server(f"http://127.0.0.1:{self.port}", KEY)

    def record(self, source, ext, title, body="текст", **more):
        db.upsert(self.conn, db.Record(source, ext, title, body, DAY))
        rid = self.conn.execute("SELECT id FROM records WHERE external_id = ?", (ext,)).fetchone()[0]
        for k, v in more.items():
            self.conn.execute(f"UPDATE records SET {k} = ? WHERE id = ?", (v, rid))
        db.reindex(self.conn, rid)
        self.conn.commit()
        return rid

    def fact(self, topic, text, rid=None, author="model", type_="state"):
        t = facts.get_or_create_topic(self.conn, topic, "project")
        fid = facts.add_fact(self.conn, t["id"], type_, text, DAY, author, record_id=rid)
        self.conn.commit()
        return fid

    def push(self, **kw):
        return remote_client.push(self.conn, self.cfg, self.server, log=lambda _: None, **kw)

    def http(self, method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request(method, path, body, headers or {})
        r = c.getresponse()
        raw = r.read()
        c.close()
        return r.status, dict(r.getheaders()), raw.decode("utf-8")

    def form(self, path, **fields):
        return self.http("POST", path, urlencode(fields), {"Content-Type": "application/x-www-form-urlencoded"})

    def query(self, uri=CHATGPT, **more):
        status, _, raw = self.http("POST", "/register", json.dumps({"redirect_uris": [uri], "client_name": "Чужое имя"}))
        self.assertEqual(status, 201, raw)
        return {"response_type": "code", "client_id": json.loads(raw)["client_id"], "redirect_uri": uri, "state": "s&1",
                "code_challenge": CHALLENGE, "code_challenge_method": "S256", "resource": "https://brain.test/mcp", **more}

    def sign_in(self, uri=CHATGPT):
        q = self.query(uri)
        status, headers, raw = self.form("/authorize", password=PASSWORD, **q)
        self.assertEqual(status, 302, raw)
        back = dict(parse_qsl(urlsplit(headers["Location"]).query))
        self.assertEqual((back["state"], back["iss"]), ("s&1", "https://brain.test"))
        exchange = dict(grant_type="authorization_code", code=back["code"], redirect_uri=uri, client_id=q["client_id"], code_verifier=VERIFIER)
        status, _, raw = self.form("/token", **exchange)
        self.assertEqual(status, 200, raw)
        return json.loads(raw), exchange

    def mcp(self, token, method, **params):
        status, _, raw = self.http("POST", "/mcp", json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}),
                                   {"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
        self.assertEqual(status, 200, raw)
        return json.loads(raw)

    def tool(self, token, tool, /, **args):
        result = self.mcp(token, "tools/call", name=tool, arguments=args)["result"]
        return result["content"][0]["text"]

    def copy(self):
        conn = mirror.open_copy(self.app.db_path)
        self.addCleanup(conn.close)
        return conn


class CopyTests(Base):
    def test_closed_data_never_leaves(self):
        chat = self.record("claude_code", "a", "Тарифы", "полный текст с паролем hunter", summary="Выбрали тариф")
        mail = self.record("gmail", "b", "Клиника", summary="анализы")
        off = self.record("notion", "c", "Дневник", summary="личное")
        self.cfg["sources"]["notion"]["summarize"] = False
        good = self.fact("Клуб", "Цена клуба 990", chat)
        self.fact("Врач", "Приём в среду", mail)
        mixed = self.fact("Клуб", "Смешанный факт", chat)
        facts.add_source(self.conn, mixed, mail, DAY)
        self.fact("Дневник", "Запись дневника", off)
        said = self.fact("Клуб", "Сам сказал", author="human")
        facts.set_conflict(self.conn, said, f"возможно, устарело: анализы (запись id {mail}, 2026-12-20)")
        self.conn.execute("INSERT INTO digests (kind, start, text, created_at) VALUES ('day', '2026-12-20', 'анализы', ?)", (DAY,))
        self.conn.commit()
        self.push()
        copy = self.copy()
        everything = " ".join(str(tuple(r)) for t in (*mirror.TABLES, "digests", "facts_fts", "records_fts") for r in copy.execute(f"SELECT * FROM {t}"))
        for word in ("Клиника", "анализы", "Дневник", "личное", "Врач", "Приём", "Смешанный", "hunter"):
            self.assertNotIn(word, everything)
        self.assertEqual([r[0] for r in copy.execute("SELECT id FROM facts ORDER BY id")], [good, said])
        self.assertIn("Полного текста здесь нет", self.tool(self.sign_in()[0]["access_token"], "get_record", id=chat))

    def test_plain_passwords_are_masked(self):
        rid = self.record("codex", "a", "Сервер", summary="Вход: пароль: qwe_12x,z и password `Zx9$kkk1`. Пароль сменили в декабре.")
        row = mirror.snapshot(self.conn, self.cfg)["records"][str(rid)]
        self.assertNotIn("qwe_12", row["summary"])
        self.assertNotIn("Zx9", row["summary"])
        self.assertIn("Пароль сменили в декабре", row["summary"])

    def test_only_difference_is_sent_and_deletions_follow(self):
        a, b = self.record("codex", "a", "Первая"), self.record("codex", "b", "Вторая")
        fid = self.fact("Клуб", "Цена клуба 990", a)
        self.assertEqual(self.push()["records"], 2)
        self.assertEqual((self.push()["sent"], self.push()["removed"]), (0, 0))
        self.conn.execute("UPDATE topics SET name = 'Незаменимые'")
        facts.change_status(self.conn, fid, "done", closed_at=DAY)
        db.delete_records(self.conn, [b])
        self.conn.commit()
        self.push()
        copy = self.copy()
        self.assertEqual([r[0] for r in copy.execute("SELECT title FROM records")], ["Первая"])
        self.assertEqual(copy.execute("SELECT COUNT(*) FROM facts_fts").fetchone()[0], 0)
        self.assertEqual(copy.execute("SELECT name FROM topics").fetchone()[0], "Незаменимые")
        self.assertEqual(copy.execute("SELECT COUNT(*) FROM records_fts").fetchone()[0], 1)

    def test_big_base_goes_in_parts(self):
        for i in range(30):
            self.record("codex", str(i), f"Запись {i}", summary="слово " * 100)
        with mock.patch.object(remote_client, "BATCH_CHARS", 3000):
            self.push()
        self.assertEqual(self.copy().execute("SELECT COUNT(*) FROM records").fetchone()[0], 30)

    def test_other_base_needs_replace(self):
        self.record("codex", "a", "Настоящая")
        self.push()
        demo_cfg = demo.settings(self.cfg, self.tmp / "demo")
        demo_cfg["remote"].update(exclude_sources=[], bodies=True)
        demo.build(demo_cfg)
        other = db.connect(demo_cfg["db_path"])
        self.addCleanup(other.close)
        with self.assertRaises(mirror.WrongBase):
            remote_client.push(other, demo_cfg, self.server, log=lambda _: None)
        self.assertEqual(self.copy().execute("SELECT title FROM records").fetchone()[0], "Настоящая")
        remote_client.push(other, demo_cfg, self.server, replace=True, log=lambda _: None)
        self.assertEqual(self.copy().execute("SELECT COUNT(*) FROM records WHERE title = 'Настоящая'").fetchone()[0], 0)
        token = self.sign_in()[0]["access_token"]
        for tool, args in (("overview", {}), ("topic", {"name": "Сайт студии"}), ("digest", {}), ("open_items", {}), ("ideas", {}),
                           ("search", {"query": "цена курса"}), ("recent", {}), ("project", {}), ("get_record", {"id": 1})):
            self.assertGreater(len(self.tool(token, tool, **args)), 40, tool)
        self.assertIn("Анна Соколова", self.tool(token, "overview") + self.tool(token, "topic", name="Анна Соколова"))

    def test_sync_key(self):
        for key in ("", "wrong"):
            self.assertEqual(self.http("POST", "/sync/state", "{}", {"Authorization": f"Bearer {key}"})[0], 401)
        token = self.sign_in()[0]["access_token"]  # вход для чтения не открывает синхронизацию
        self.assertEqual(self.http("POST", "/sync/logout", "{}", {"Authorization": f"Bearer {token}"})[0], 401)
        self.assertEqual(self.http("POST", "/mcp", "{}", {"Authorization": f"Bearer {KEY}"})[0], 401)

    def test_offline_server_does_not_break_sync(self):
        self.cfg["remote"].update(enabled=True, url="http://127.0.0.1:1")
        log = []
        with mock.patch.object(remote_client.secret_store, "get", return_value=KEY):
            remote_client.after_sync(self.conn, self.cfg, log.append)
        self.assertIn("не отвечает", remote_client.last(self.cfg)["error"])
        self.cfg["remote"]["enabled"] = False
        with mock.patch.object(remote_client, "push", side_effect=AssertionError):
            remote_client.after_sync(self.conn, self.cfg, log.append)


class WriteBackTests(Base):
    def test_fact_from_phone_reaches_mac_once(self):
        old = self.fact("Клуб", "Цена клуба 990", self.record("codex", "a", "Первая"))
        self.push()
        token = self.sign_in()[0]["access_token"]
        self.assertIn("Принял", self.tool(token, "remember", text="Цена клуба 1490", topic="Клуб", type="state", replaces=[old]))
        self.assertIn("Цена клуба 1490", self.tool(token, "overview"))
        self.assertIn("ждёт Mac", self.tool(token, "topic", name="Клуб"))
        with mock.patch.object(self.server, "post", side_effect=self._lose_settle(self.server.post)):
            with self.assertRaises(RuntimeError):
                self.push()
        self.assertEqual(self.push()["applied"], 1)  # ответ потерялся, повтор ничего не удваивает
        rows = self.conn.execute("SELECT text, author, client FROM facts WHERE status = 'active'").fetchall()
        self.assertEqual([tuple(r) for r in rows], [("Цена клуба 1490", "human", "ChatGPT")])
        page = self.tool(token, "topic", name="Клуб")
        self.assertIn("Цена клуба 1490", page)
        self.assertNotIn("ждёт Mac", page)

    @staticmethod
    def _lose_settle(real):
        def post(path, body):
            if path == "/sync/settle":
                raise RuntimeError("обрыв")
            return real(path, body)
        return post

    def test_bad_writes(self):
        fid = self.fact("Клуб", "Цена клуба 990", self.record("codex", "a", "Первая"))
        self.push()
        token = self.sign_in()[0]["access_token"]
        for name, args in (("remember", {"text": "одно", "topic": "Клуб", "type": "state"}), ("remember", {"text": "два слова", "topic": "", "type": "state"}),
                           ("remember", {"text": "два слова", "topic": "Клуб", "type": "x"}), ("set_status", {"id": 999, "status": "done"}),
                           ("set_status", {"id": fid, "status": "active"}), ("remember", {"text": "два слова", "topic": "К", "type": "state", "closes": [999]})):
            self.assertIn("Ошибка", self.tool(token, name, **args), (name, args))
        self.tool(token, "set_status", id=fid, status="done")
        self.tool(token, "remember", text="Другая тема совсем", topic="Другое", type="state", replaces=[fid])
        result = self.push()
        self.assertEqual((result["applied"], result["refused"]), (1, 1))
        self.assertEqual(facts.get_fact(self.conn, fid)["status"], "done")
        self.assertIn("Mac не принял", self.tool(token, "overview"))


class LoginTests(Base):
    def test_discovery_and_refusal(self):
        status, headers, _ = self.http("POST", "/mcp", "{}")
        self.assertEqual(status, 401)
        self.assertIn('resource_metadata="https://brain.test/.well-known/oauth-protected-resource/mcp"', headers["WWW-Authenticate"])
        about = json.loads(self.http("GET", "/.well-known/oauth-protected-resource/mcp")[2])
        self.assertEqual((about["resource"], about["authorization_servers"]), ("https://brain.test/mcp", ["https://brain.test"]))
        self.assertEqual(json.loads(self.http("GET", "/.well-known/oauth-authorization-server")[2])["code_challenge_methods_supported"], ["S256"])

    def test_whole_way(self):
        tokens, exchange = self.sign_in(CLAUDE)
        first = self.mcp(tokens["access_token"], "initialize", protocolVersion="2099-01-01", clientInfo={"name": "x"})["result"]
        self.assertEqual(first["protocolVersion"], "2025-11-25")
        self.assertNotIn("Gmail", first["instructions"])
        self.assertIn("Это копия", first["instructions"])
        self.assertEqual(len(self.mcp(tokens["access_token"], "tools/list")["result"]["tools"]), 11)
        self.assertEqual(self.mcp(tokens["access_token"], "nope")["error"]["code"], -32601)
        head = {"Authorization": "Bearer " + tokens["access_token"]}
        self.assertEqual(self.http("POST", "/mcp", '{"jsonrpc":"2.0","method":"notifications/initialized"}', head)[0], 202)
        self.assertEqual(self.http("GET", "/mcp", None, head)[0], 405)
        self.assertEqual(self.http("POST", "/mcp", "[]", head)[0], 400)
        self.assertEqual(self.form("/token", **exchange)[0], 400)  # код одноразовый

    def test_strangers_cannot_get_the_code(self):
        for uri in ("https://evil.ru/cb", "https://claude.ai.evil.ru/api/mcp/auth_callback", "https://claude.ai/other", "http://claude.ai/api/mcp/auth_callback",
                    "https://chatgpt.com/connector/../x", "https://chatgpt.com/connector/%2e%2e/x", "https://a@chatgpt.com/connector/x", "javascript:alert(1)",
                    "https://chatgpt.com:8443/connector/x", "http://localhost.evil.ru/", "https://chatgpt.com\\@evil.ru/connector/x"):
            self.assertEqual(self.http("POST", "/register", json.dumps({"redirect_uris": [uri]}))[0], 400, uri)
        q = self.query()
        for bad in ({"redirect_uri": CLAUDE}, {"client_id": q["client_id"][:-1] + "x"}, {"client_id": "я.я"}, {"code_challenge_method": "plain"},
                    {"code_challenge": ""}, {"resource": "https://other.ru"}):
            status, headers, _ = self.http("GET", "/authorize?" + urlencode(dict(q, **bad)))
            self.assertEqual((status, "Location" in headers), (400, False), bad)
            self.assertNotEqual(self.form("/authorize", password=PASSWORD, **dict(q, **bad))[0], 302, bad)

    def test_page_shows_real_program_and_escapes(self):
        q = self.query(state='"><script>x</script>')
        status, headers, page = self.http("GET", "/authorize?" + urlencode(q))
        self.assertEqual(status, 200)
        self.assertIn("<b>ChatGPT</b>", page)
        self.assertNotIn("<script>", page)
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        self.assertIn("form-action 'self' https://chatgpt.com", headers["Content-Security-Policy"])

    def test_wrong_passwords_are_limited(self):
        q = self.query()
        for _ in range(oauth.TRIES_PER_IP):
            self.assertEqual(self.form("/authorize", password="не тот", **q)[0], 403)
        self.assertEqual(self.form("/authorize", password=PASSWORD, **q)[0], 429)

    def test_code_needs_verifier(self):
        q = self.query()
        code = dict(parse_qsl(urlsplit(self.form("/authorize", password=PASSWORD, **q)[1]["Location"]).query))["code"]
        self.assertEqual(self.form("/token", grant_type="authorization_code", code=code, client_id=q["client_id"], redirect_uri=CHATGPT, code_verifier="x" * 50)[0], 400)

    def test_refresh_rotates_and_reuse_closes_everything(self):
        tokens, exchange = self.sign_in()
        again = dict(grant_type="refresh_token", refresh_token=tokens["refresh_token"], client_id=exchange["client_id"])
        new = json.loads(self.form("/token", **again)[2])
        self.assertEqual(self.form("/token", **again)[0], 200)  # потерянный ответ в первую минуту
        with mock.patch.object(oauth, "REUSE_GRACE", -1):
            self.assertEqual(self.form("/token", **again)[0], 400)
        self.assertEqual(self.http("POST", "/mcp", "{}", {"Authorization": "Bearer " + new["access_token"]})[0], 401)

    def test_logout_and_expiry(self):
        tokens, _ = self.sign_in()
        with mock.patch.object(oauth.time, "time", return_value=oauth.time.time() + 3700):
            self.assertIsNone(self.app.auth.client(tokens["access_token"]))
        self.assertEqual(self.server.post("/sync/logout", {})["closed"], 1)
        self.assertIsNone(self.app.auth.client(tokens["access_token"]))
        stored = (self.tmp / "srv" / "auth.db").read_bytes()
        self.assertNotIn(tokens["refresh_token"].encode(), stored)

    def test_computer_program_with_changing_port(self):
        q = self.query("http://127.0.0.1:1111/cb")
        self.assertEqual(self.form("/authorize", password=PASSWORD, **dict(q, redirect_uri="http://127.0.0.1:2222/cb"))[0], 302)
        self.assertEqual(self.form("/authorize", password=PASSWORD, **dict(q, redirect_uri="http://127.0.0.1:2222/other"))[0], 400)

    def test_limits(self):
        self.assertEqual(self.http("POST", "/register", "x" * (300 * 1024))[0], 413)
        self.assertEqual(self.http("GET", "/nope")[0], 404)


class SetupTests(Base):
    def test_only_fingerprints_go_to_the_server(self):
        kept = {}
        with mock.patch.object(remote_client.secret_store, "get", side_effect=RuntimeError), \
                mock.patch.object(remote_client.secret_store, "put", side_effect=lambda s, a, k: kept.update({(s, a): k})):
            path = remote_client.setup(self.cfg, "https://brain.example.ru/", PASSWORD)
            for url, password in (("http://x.ru", PASSWORD), ("https://x.ru:8443", PASSWORD), ("https://x.ru/mcp", PASSWORD), ("https://x.ru", "короткий")):
                with self.assertRaises(ValueError):
                    remote_client.setup(self.cfg, url, password)
        key = kept[("brain-remote", "brain.example.ru")]
        text = path.read_text(encoding="utf-8")
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        for secret in (key, PASSWORD):
            self.assertNotIn(secret, text + config.config_path().read_text(encoding="utf-8"))
        env = dict(line.split("=", 1) for line in text.splitlines())
        self.assertEqual(env["BRAIN_SYNC_KEY_HASH"], oauth.sha(key))
        self.assertTrue(oauth.check_password(PASSWORD, env["BRAIN_PASSWORD_HASH"]))
        self.assertFalse(config.load()["remote"]["enabled"])  # включается отдельно

    def test_cli_demo_push_does_not_touch_real_base(self):
        self.cfg["remote"]["url"] = self.server.url
        args = cli.build_parser().parse_args(["remote", "push", "--demo"])
        with mock.patch.object(remote_client.secret_store, "get", return_value=KEY), mock.patch("builtins.print"):
            self.assertEqual(cli.cmd_remote(args, self.cfg), 0)
            self.assertEqual(cli.cmd_remote(args, self.cfg), 0)
        self.assertEqual(self.copy().execute("SELECT COUNT(*) FROM records").fetchone()[0], len(demo.RECORDS))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM records").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
