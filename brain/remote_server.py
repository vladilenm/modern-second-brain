"""Сервер с копией базы: MCP по сети для ChatGPT и Claude, приём разницы от Mac.

Работает за обратным прокси с HTTPS (deploy/). Источников, моделей и настроек здесь нет: только копия и вход.
"""
from __future__ import annotations

import copy
import hmac
import html
import json
import os
import secrets
import threading
import time
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional
from urllib.parse import parse_qsl, urlencode, urlsplit

from . import __version__, config, connectors, mcp_server, mirror, oauth, projects

MAX_FORM = 16 * 1024  # без входа больше не читаем
BODY_SECONDS, FORM_SECONDS, REQUESTS_AT_ONCE = 30, 5, 64
MAX_BODY, MAX_SYNC, MAX_UNPACKED = 256 * 1024, 16 * 1024 * 1024, 64 * 1024 * 1024
VERSIONS = ("2025-03-26", "2025-06-18", "2025-11-25")
FIELDS = ("response_type", "client_id", "redirect_uri", "state", "scope", "code_challenge", "code_challenge_method", "resource")
WRITES = ("remember", "set_status")

PAGE = """<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Второй мозг</title><style nonce="{nonce}">
:root{{color-scheme:light dark}}body{{font:17px/1.5 -apple-system,system-ui,sans-serif;max-width:22rem;margin:18vh auto 0;padding:0 1.25rem}}
h1{{font-size:1.5rem;margin:0 0 .5rem}}label{{display:block;margin:1.5rem 0 .4rem}}
input,button{{font:inherit;width:100%;box-sizing:border-box;padding:.75rem;border-radius:.6rem;border:1px solid #8886}}
button{{margin-top:1rem;background:#2457d6;color:#fff;border:0}}[role=alert]{{color:#c22f2f}}</style>
<h1>Второй мозг</h1>{body}</html>"""


class App:
    def __init__(self, folder: str, url: str, password: str, sync_key: str):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.url = url.rstrip("/")
        self.db_path = str(self.folder / "brain.db")
        self.sync_key = sync_key.lower()
        self.auth = oauth.Auth(self.folder, self.url, password)
        mirror.prepare(self.db_path)
        self.cfg = self.load()

    def load(self) -> dict:
        """Настройки по умолчанию и то, что прислал Mac: владелец, сроки, имена проектов."""
        cfg = copy.deepcopy(config.DEFAULTS)
        conn = mirror.open_copy(self.db_path)
        try:
            sent = json.loads(mirror.get_meta(conn, "settings") or "{}")
            self.sources = {r[0] for r in conn.execute("SELECT DISTINCT source FROM records")}
        finally:
            conn.close()
        cfg = config._merge(cfg, sent)
        cfg["db_path"] = self.db_path
        projects.configure(cfg)
        return cfg

    def instructions(self) -> str:
        about = "; ".join(c["about"] for c in connectors.registry() if c["source"] in self.sources) or "записи и факты"
        return (mcp_server.instructions(about)
                + " Это копия: главная база на Mac. Полные тексты могут быть только там, а записанное через remember и set_status "
                  "попадёт в неё, когда Mac выйдет на связь.")

    def call(self, msg: dict, client: str) -> dict:
        """Один запрос MCP. Чтение — те же инструменты, что на Mac; запись — в очередь."""
        method, params = msg.get("method"), msg.get("params") or {}
        if not isinstance(params, dict):
            raise ValueError("params")
        if method == "initialize":
            asked = params.get("protocolVersion")
            answer = mcp_server.handle(dict(msg, params={"protocolVersion": asked if asked in VERSIONS else VERSIONS[-1]}), self.cfg, client)
            return dict(answer, instructions=self.instructions())
        name, args = params.get("name"), params.get("arguments") or {}
        if method != "tools/call":
            return mcp_server.handle(msg, self.cfg, client)
        if name not in WRITES:
            result = mcp_server.handle(msg, self.cfg, client)
            if name in ("overview", "topic", "open_items") and not result["isError"]:
                conn = mirror.open_copy(self.db_path)
                try:
                    result["content"][0]["text"] += mirror.waiting_text(conn)
                finally:
                    conn.close()
            return result
        conn = mirror.open_copy(self.db_path)
        try:
            text, bad = mirror.queue(conn, name, args, client), False
        except (ValueError, TypeError, OverflowError) as exc:
            text, bad = f"Ошибка: {exc}", True
        finally:
            conn.close()
        return {"content": [{"type": "text", "text": text}], "isError": bad}

    def sync(self, path: str, body: dict) -> dict:
        if path == "/sync/logout":
            return {"closed": self.auth.logout()}
        if path == "/sync/wipe":
            mirror.wipe(self.db_path)
            self.cfg = self.load()
            return {"closed": self.auth.logout()}
        conn = mirror.open_copy(self.db_path)
        try:
            if path == "/sync/state":
                mirror.check_base(conn, str(body["base"]), bool(body.get("replace")))
                # Чужую очередь не отдаём: при замене базы записи с телефона относились к прежней.
                mine = mirror.get_meta(conn, "base") in (None, str(body["base"]))
                return {"hashes": mirror.hashes(conn), "inbox": mirror.waiting(conn) if mine else [], "version": __version__,
                        "synced_at": mirror.get_meta(conn, "synced_at")}
            if path == "/sync/settle":
                mirror.settle(conn, body["results"])
                return {"ok": True}
            if path == "/sync/apply":
                if mirror.get_meta(conn, "base") not in (None, str(body["base"])) and body.get("replace"):
                    conn.execute("DELETE FROM inbox")
                    conn.commit()
                mirror.apply_batch(conn, body)
                if body.get("final"):
                    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")  # удалённое не должно остаться и в журнале
                    self.cfg = self.load()
                return {"ok": True}
        finally:
            conn.close()
        raise KeyError(path)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version, sys_version = "brain", ""
    timeout = 10
    app: App

    def log_message(self, *args) -> None:  # в адресах бывают коды входа — журнал не ведём
        pass

    def reply(self, status: int, data=None, headers: Optional[dict] = None, kind: str = "application/json") -> None:
        # Одно соединение — один запрос: остаток чужого тела не станет чужим запросом в общем соединении прокси.
        self.close_connection = True
        raw = b"" if data is None else (data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False).encode("utf-8"))
        self.send_response(status)
        for k, v in {"Content-Type": kind, "Content-Length": str(len(raw)), "Cache-Control": "no-store",
                     "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "Connection": "close", **(headers or {})}.items():
            if "\r" in v or "\n" in v:
                raise RuntimeError("перевод строки в заголовке")
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(raw)

    def page(self, status: int, body: str, to: str = "") -> None:
        nonce = secrets.token_urlsafe(12)
        origin = "{0.scheme}://{0.netloc}".format(urlsplit(to)) if to else ""  # Chrome проверяет form-action и после перенаправления
        self.reply(status, PAGE.format(nonce=nonce, body=body).encode("utf-8"), {
            "Content-Security-Policy": f"default-src 'none'; style-src 'nonce-{nonce}'; form-action 'self' {origin}; frame-ancestors 'none'; base-uri 'none'",
            "X-Frame-Options": "DENY"}, "text/html; charset=utf-8")

    def body(self, limit: int) -> bytes:
        try:
            size = int(self.headers.get("Content-Length", ""))
        except ValueError:
            size = -1
        if not 0 <= size <= limit or self.headers.get("Transfer-Encoding"):
            raise oauth.OAuthError("invalid_request", "слишком большой запрос или нет длины", 413)
        raw, until = b"", time.monotonic() + (FORM_SECONDS if limit == MAX_FORM else BODY_SECONDS)  # срок на всё тело, а не на каждый кусочек
        while len(raw) < size:
            self.connection.settimeout(max(0.01, until - time.monotonic()))
            part = self.rfile.read1(min(65536, size - len(raw)))
            if not part:
                raise ConnectionError("тело оборвано")
            raw += part
        self.connection.settimeout(self.timeout)
        return raw

    def drain(self) -> None:
        """Отказ без входа: маленькое тело дочитываем, иначе обрыв соединения съест сам ответ."""
        if (self.headers.get("Content-Length") or "").isdigit() and int(self.headers["Content-Length"]) <= MAX_FORM:
            self.body(MAX_FORM)

    def bearer(self) -> str:
        kind, _, value = (self.headers.get("Authorization") or "").partition(" ")
        return value.strip() if kind.lower() == "bearer" else ""

    def ip(self) -> str:
        return (self.headers.get("X-Forwarded-For") or self.client_address[0]).split(",")[-1].strip()

    def do_GET(self) -> None:
        self.run(self.get)

    def do_POST(self) -> None:
        self.run(self.post)

    def run(self, action) -> None:
        self.split = urlsplit(self.path)
        try:
            action(self.split.path)
        except oauth.OAuthError as exc:
            self.reply(exc.status, {"error": exc.error, "error_description": exc.description})
        except mirror.WrongBase as exc:
            self.reply(409, {"error": str(exc)})
        except (ConnectionError, OSError):  # сюда же socket.timeout
            self.close_connection = True
        except (ValueError, KeyError, TypeError, AttributeError, OverflowError, zlib.error):
            self.reply(400, {"error": "invalid_request"})
        except Exception:  # noqa: BLE001 — подробности ошибки наружу не отдаём
            self.reply(500, {"error": "server_error"})

    def get(self, path: str) -> None:
        app, base = self.app, self.app.url
        if path == "/health":
            return self.reply(200, {"app": "brain-remote", "version": __version__})
        if path in ("/.well-known/oauth-protected-resource", "/.well-known/oauth-protected-resource/mcp"):
            return self.reply(200, {"resource": app.auth.resource, "authorization_servers": [base], "scopes_supported": ["brain"],
                                    "bearer_methods_supported": ["header"], "resource_name": "Второй мозг"})
        if path in ("/.well-known/oauth-authorization-server", "/.well-known/oauth-authorization-server/mcp"):
            return self.reply(200, {
                "issuer": base, "authorization_endpoint": base + "/authorize", "token_endpoint": base + "/token",
                "registration_endpoint": base + "/register", "response_types_supported": ["code"],
                "grant_types_supported": ["authorization_code", "refresh_token"], "code_challenge_methods_supported": ["S256"],
                "token_endpoint_auth_methods_supported": ["none"], "scopes_supported": ["brain"],
                "authorization_response_iss_parameter_supported": True})
        if path == "/authorize":
            return self.login_page(dict(parse_qsl(self.split.query)))
        if path == "/mcp":
            return self.reply(405, {"error": "только POST"}, {"Allow": "POST"}) if self.app.auth.client(self.bearer()) else self.need_login()
        self.reply(404, {"error": "not_found"})

    def login_page(self, q: dict, problem: str = "", status: int = 200) -> None:
        try:
            name = self.app.auth.check_request(q)
        except oauth.OAuthError as exc:
            return self.page(400, f'<p role="alert">Не получилось начать вход: {html.escape(exc.description or exc.error)}.</p>')
        hidden = "".join(f'<input type="hidden" name="{f}" value="{html.escape(q[f], quote=True)}">' for f in FIELDS if q.get(f))
        alert = f'<p role="alert">{html.escape(problem)}</p>' if problem else ""
        self.page(status, f"<p><b>{html.escape(name)}</b> просит доступ к твоей базе: читать её и записывать факты.</p>"
                          f"<p>Вводи пароль, только если подключение начато только что в твоём аккаунте {html.escape(name)}. "
                          "Страница открылась по чьей-то ссылке — закрой её.</p>"
                          f'{alert}<form method="post" action="/authorize">{hidden}<label for="p">Пароль от второго мозга</label>'
                          '<input id="p" name="password" type="password" autocomplete="current-password" autofocus required>'
                          "<button>Разрешить</button></form>", q["redirect_uri"])

    def need_login(self) -> None:
        self.reply(401, {"error": "invalid_token"}, {
            "WWW-Authenticate": f'Bearer resource_metadata="{self.app.url}/.well-known/oauth-protected-resource/mcp", scope="brain"'})

    def post(self, path: str) -> None:
        app = self.app
        if path.startswith("/sync/"):
            if not hmac.compare_digest(oauth.sha(self.bearer()), app.sync_key):
                self.drain()
                return self.reply(401, {"error": "ключ синхронизации не подходит"})
            raw = self.body(MAX_SYNC)
            if self.headers.get("Content-Encoding") == "gzip":
                unpack = zlib.decompressobj(31)
                raw = unpack.decompress(raw, MAX_UNPACKED)
                if unpack.unconsumed_tail:
                    raise ValueError("слишком большая пачка")
            return self.reply(200, app.sync(path, json.loads(raw)))
        if path == "/mcp":
            client = app.auth.client(self.bearer())
            if client is None:
                self.drain()
                return self.need_login()
            return self.mcp(json.loads(self.body(MAX_BODY)), client)
        raw = self.body(MAX_FORM)
        if path == "/register":
            return self.reply(201, app.auth.register(json.loads(raw)))
        form = dict(parse_qsl(raw.decode("utf-8"), keep_blank_values=True))
        if path == "/token":
            return self.reply(200, app.auth.token(form))
        if path == "/authorize":
            try:
                code = app.auth.login(form, form.get("password", ""), self.ip())
            except oauth.OAuthError as exc:
                return self.login_page(form, exc.description, exc.status)
            if code is None:
                return self.login_page(form, "Пароль не подошёл", 403)
            back = {"code": code, "iss": app.url, **({"state": form["state"]} if form.get("state") else {})}
            uri = form["redirect_uri"]
            return self.reply(302, None, {"Location": uri + ("&" if urlsplit(uri).query else "?") + urlencode(back)})
        self.reply(404, {"error": "not_found"})

    def mcp(self, msg: dict, client: str) -> None:
        if not isinstance(msg, dict):
            raise ValueError("пачки запросов не поддерживаем")
        if "id" not in msg:
            return self.reply(202)
        try:
            answer = {"result": self.app.call(msg, client)}
        except mcp_server.MethodNotFound as exc:
            answer = {"error": {"code": -32601, "message": f"Method not found: {exc}"}}
        except (ValueError, TypeError, AttributeError):
            answer = {"error": {"code": -32602, "message": "Invalid params"}}
        self.reply(200, {"jsonrpc": "2.0", "id": msg["id"], **answer})


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, *args):
        super().__init__(*args)
        self.slots = threading.BoundedSemaphore(REQUESTS_AT_ONCE)

    def process_request(self, request, client_address) -> None:
        if not self.slots.acquire(blocking=False):  # потоков не больше предела: лишнее соединение закрываем сразу
            return self.shutdown_request(request)
        super().process_request(request, client_address)

    def process_request_thread(self, request, client_address) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def handle_error(self, request, client_address) -> None:  # обрывы соединений — не событие
        pass


def make_server(folder: str, url: str, password: str, sync_key: str, host: str = "127.0.0.1", port: int = 8080) -> ThreadingHTTPServer:
    app = App(folder, url, password, sync_key)
    return Server((host, port), type("RemoteHandler", (Handler,), {"app": app}))


def main() -> int:
    missing = [n for n in ("BRAIN_URL", "BRAIN_PASSWORD_HASH", "BRAIN_SYNC_KEY_HASH") if not os.environ.get(n)]
    if missing or not os.environ.get("BRAIN_URL", "").startswith("https://"):
        print("Нужны настройки из server.env (его создаёт brain remote setup): " + (", ".join(missing) or "BRAIN_URL с https://"))
        return 1
    httpd = make_server(os.environ.get("BRAIN_DATA", "/data"), os.environ["BRAIN_URL"], os.environ["BRAIN_PASSWORD_HASH"],
                        os.environ["BRAIN_SYNC_KEY_HASH"], os.environ.get("BRAIN_HOST", "0.0.0.0"), int(os.environ.get("BRAIN_PORT", "8080")))
    print("Копия второго мозга работает: " + os.environ["BRAIN_URL"], flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
