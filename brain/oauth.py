"""Вход для ChatGPT и Claude на сервере с копией: OAuth 2.1, один человек, один пароль.

Программа регистрируется сама, человек вводит пароль на нашей странице, программа получает доступ.
Хранятся только отпечатки: пароля — PBKDF2, выданных ключей — SHA-256.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import ipaddress
import os
import re
import secrets
import sqlite3
import threading
import time
from pathlib import Path
from typing import Dict, List, Optional
from urllib.parse import urlsplit

ACCESS_SECONDS = 3600
REFRESH_SECONDS = 60 * 86400
CODE_SECONDS = 120
WINDOW, TRIES_PER_IP = 900, 5
CHECKS_AT_ONCE = 2  # проверка пароля дорогая: больше двух сразу не считаем
REUSE_GRACE = 60  # повтор обмена в первую минуту — потерянный ответ, а не кража
ROUNDS = 600_000
# Куда можно вернуться после входа: только ChatGPT и Claude. Иначе чужая программа выманила бы доступ нашей же страницей.
RETURN_TO = {"claude.ai": ("Claude", "/api/mcp/auth_callback"), "claude.com": ("Claude", "/api/mcp/auth_callback"),
             "chatgpt.com": ("ChatGPT", "/connector")}
LOOPBACK = ("127.0.0.1", "localhost", "::1")


class OAuthError(Exception):
    def __init__(self, error: str, description: str = "", status: int = 400):
        super().__init__(description or error)
        self.error, self.description, self.status = error, description, status


def sha(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _derive(password: str, salt: bytes, rounds: int) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, rounds)  # scrypt в системном Python macOS нет


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    return f"pbkdf2:{ROUNDS}:{salt.hex()}:{_derive(password, salt, ROUNDS).hex()}"


def check_password(password: str, stored: str) -> bool:
    try:
        name, rounds, salt, digest = stored.split(":")
        return name == "pbkdf2" and hmac.compare_digest(_derive(password, bytes.fromhex(salt), int(rounds)), bytes.fromhex(digest))
    except ValueError:
        return False


def program(uri: str) -> Optional[str]:
    """Чей это адрес возврата; None — чужой, такому доступ не отдаём."""
    if not re.fullmatch(r"[\x21-\x7e]+", uri or ""):  # urlsplit молча выбрасывает переводы строк, а в ответ они попали бы
        return None
    try:
        parts = urlsplit(uri)
        host, port = parts.hostname or "", parts.port
    except ValueError:
        return None
    if parts.username or parts.password or parts.fragment or "\\" in uri or ".." in parts.path or "%" in parts.path:
        return None
    if parts.scheme == "http" and host in LOOPBACK:
        return "Программа на этом компьютере"
    if parts.scheme == "https" and port in (None, 443) and host in RETURN_TO and not parts.query:
        name, path = RETURN_TO[host]
        if parts.path == path or (host == "chatgpt.com" and (parts.path.startswith(path + "/") or parts.path == "/connector_platform_oauth_redirect")):
            return name
    return None


def network(ip: str) -> str:
    """Адрес для счёта попыток; у IPv6 один хозяин владеет всей сетью /64."""
    try:
        address = ipaddress.ip_address(ip)
    except ValueError:
        return ip
    return str(ipaddress.ip_network((address, 64), strict=False)) if address.version == 6 else ip


def same_return(asked: str, registered: str) -> bool:
    if asked == registered:
        return True
    a, r = urlsplit(asked), urlsplit(registered)  # у программ на компьютере порт каждый раз новый (RFC 8252)
    return a.scheme == r.scheme == "http" and a.hostname == r.hostname and a.hostname in LOOPBACK and (a.path, a.query) == (r.path, r.query)


class Auth:
    def __init__(self, folder: Path, issuer: str, password: str):
        self.issuer, self.password = issuer.rstrip("/"), password
        self.resource = self.issuer + "/mcp"
        self.path = Path(folder) / "auth.db"
        self.lock = threading.Lock()
        self.checks = threading.BoundedSemaphore(CHECKS_AT_ONCE)
        self.codes: Dict[str, dict] = {}
        self.failures: List[tuple] = []
        with self._db() as conn:
            conn.executescript("""CREATE TABLE IF NOT EXISTS secret (value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS tokens (hash TEXT PRIMARY KEY, kind TEXT NOT NULL, family TEXT NOT NULL, client_id TEXT NOT NULL,
                    client TEXT NOT NULL, expires REAL NOT NULL, used REAL);""")
            if conn.execute("SELECT COUNT(*) FROM secret").fetchone()[0] == 0:
                conn.execute("INSERT INTO secret VALUES (?)", (secrets.token_hex(32),))
            self.secret = conn.execute("SELECT value FROM secret").fetchone()[0].encode()
        os.chmod(self.path, 0o600)

    def _db(self) -> sqlite3.Connection:
        return _Closing(sqlite3.connect(str(self.path), timeout=10))

    # Номер программы — её адреса возврата с нашей подписью: хранить регистрации не нужно, завалить нас ими нельзя.
    def register(self, body: dict) -> dict:
        uris = body.get("redirect_uris")
        if not isinstance(uris, list) or not 0 < len(uris) <= 5 or not all(isinstance(u, str) and len(u) < 500 and program(u) for u in uris):
            raise OAuthError("invalid_redirect_uri", "подключаться могут только ChatGPT, Claude и программы на этом компьютере")
        raw = base64.urlsafe_b64encode(json.dumps(uris).encode()).decode().rstrip("=")
        return {"client_id": raw + "." + self._sign(raw), "redirect_uris": uris, "token_endpoint_auth_method": "none",
                "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
                "client_id_issued_at": int(time.time())}

    def _sign(self, raw: str) -> str:
        return hmac.new(self.secret, raw.encode("ascii", "replace"), hashlib.sha256).hexdigest()[:40]

    def _uris(self, client_id: str) -> List[str]:
        raw, _, sign = str(client_id or "").partition(".")
        if not raw or not hmac.compare_digest(self._sign(raw).encode(), sign.encode("utf-8")):
            raise OAuthError("invalid_client", "программа не зарегистрирована", 401)
        return json.loads(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)))

    def check_request(self, q: dict) -> str:
        """Запрос на вход; возвращает имя программы. Пока адрес возврата не проверен, никуда не перенаправляем."""
        uri = q.get("redirect_uri") or ""
        name = program(uri)
        if name is None or not any(same_return(uri, r) for r in self._uris(q.get("client_id", ""))):
            raise OAuthError("invalid_request", "адрес возврата не совпадает с зарегистрированным")
        if q.get("response_type") != "code":
            raise OAuthError("unsupported_response_type")
        if q.get("code_challenge_method") != "S256" or not 43 <= len(q.get("code_challenge") or "") <= 128:
            raise OAuthError("invalid_request", "нужен PKCE S256")
        self._check_resource(q)
        return name

    def _check_resource(self, q: dict) -> None:
        if q.get("resource") and q["resource"].rstrip("/") not in (self.resource, self.issuer):
            raise OAuthError("invalid_target", "другой сервер")

    def login(self, q: dict, password: str, ip: str) -> Optional[str]:
        """Код для программы или None — пароль неверный."""
        name, now, ip = self.check_request(q), time.time(), network(ip)
        with self.lock:
            self.failures = [f for f in self.failures if f[0] > now - WINDOW]
            if sum(f[1] == ip for f in self.failures) >= TRIES_PER_IP:
                raise OAuthError("slow_down", "Слишком много попыток. Подожди 15 минут", 429)
            self.failures.append((now, ip))  # считаем заранее: параллельные попытки не обходят предел
        if not self.checks.acquire(timeout=5):
            raise OAuthError("slow_down", "Сервер занят. Попробуй ещё раз", 503)
        try:
            if not check_password(password, self.password):
                return None
        finally:
            self.checks.release()
        code = secrets.token_urlsafe(32)
        with self.lock:
            self.failures = [f for f in self.failures if f[1] != ip]
            self.codes = {c: v for c, v in self.codes.items() if v["expires"] > now}
            self.codes[sha(code)] = {"client_id": q["client_id"], "uri": q["redirect_uri"], "challenge": q["code_challenge"],
                                     "client": name, "expires": now + CODE_SECONDS}
        return code

    def token(self, q: dict) -> dict:
        self._uris(q.get("client_id", ""))
        self._check_resource(q)
        if q.get("grant_type") == "authorization_code":
            made = base64.urlsafe_b64encode(hashlib.sha256((q.get("code_verifier") or "").encode()).digest()).decode().rstrip("=")
            with self.lock, self._db() as conn:  # проверка и выдача под одной блокировкой: logout не проскочит между ними
                saved = self.codes.pop(sha(q.get("code") or ""), None)
                if (saved is None or saved["expires"] < time.time() or saved["client_id"] != q["client_id"]
                        or saved["uri"] != q.get("redirect_uri", saved["uri"]) or not hmac.compare_digest(made, saved["challenge"])):
                    raise OAuthError("invalid_grant", "код не подходит или устарел")
                return self._issue(conn, q["client_id"], saved["client"], secrets.token_hex(16))
        if q.get("grant_type") == "refresh_token":
            now, value = time.time(), sha(q.get("refresh_token") or "")
            with self.lock, self._db() as conn:
                row = conn.execute("SELECT family, client_id, client, expires, used FROM tokens WHERE hash = ? AND kind = 'refresh'", (value,)).fetchone()
                stolen = row is not None and row[4] is not None and now - row[4] > REUSE_GRACE
                if stolen:
                    conn.execute("DELETE FROM tokens WHERE family = ?", (row[0],))
                elif row is not None and row[3] >= now and row[1] == q["client_id"]:
                    conn.execute("UPDATE tokens SET used = COALESCE(used, ?) WHERE hash = ?", (now, value))
                    return self._issue(conn, row[1], row[2], row[0])  # под той же блокировкой, что и logout
            raise OAuthError("invalid_grant", "нужно войти заново")
        raise OAuthError("unsupported_grant_type")

    def _issue(self, conn: sqlite3.Connection, client_id: str, client: str, family: str) -> dict:
        now, access, refresh = time.time(), secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        conn.execute("DELETE FROM tokens WHERE expires < ?", (now,))
        conn.executemany("INSERT INTO tokens (hash, kind, family, client_id, client, expires) VALUES (?, ?, ?, ?, ?, ?)",
                         [(sha(access), "access", family, client_id, client, now + ACCESS_SECONDS),
                          (sha(refresh), "refresh", family, client_id, client, now + REFRESH_SECONDS)])
        return {"access_token": access, "token_type": "Bearer", "expires_in": ACCESS_SECONDS, "refresh_token": refresh, "scope": "brain"}

    def client(self, token: str) -> Optional[str]:
        with self._db() as conn:
            row = conn.execute("SELECT client FROM tokens WHERE hash = ? AND kind = 'access' AND expires > ?", (sha(token), time.time())).fetchone()
        return row[0] if row else None

    def logout(self) -> int:
        with self.lock, self._db() as conn:
            self.codes.clear()
            count = conn.execute("SELECT COUNT(DISTINCT family) FROM tokens").fetchone()[0]
            conn.execute("DELETE FROM tokens")
        return count


class _Closing:
    """with sqlite3.connect(...) фиксирует, но не закрывает — в сервере на потоках это утечка."""

    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def __enter__(self) -> sqlite3.Connection:
        return self.conn

    def __exit__(self, kind, value, trace) -> None:
        try:
            self.conn.commit() if kind is None else self.conn.rollback()
        finally:
            self.conn.close()
