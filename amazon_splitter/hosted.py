"""HTTPS-origin workspace for browser processing and PostgreSQL batch storage."""

import argparse
from datetime import datetime, timedelta, timezone
from hmac import compare_digest
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
from shutil import copyfileobj
import sys
from urllib.parse import parse_qs, urlsplit

from .hosted_auth import AmazonIdentity, LoginError, OPAQUE_TOKEN, new_token, session_digest, session_fingerprint
from .hosted_store import HostedStore, SCHEMA_VERSION, StoreError


STATIC = Path(__file__).with_name("static")
APP_SCRIPT = '<script src="/static/app.js" defer></script>'
HOSTED_SCRIPT = '<script src="/static/hosted-client.js" defer></script>'
BATCH_PATH = re.compile(r"/api/hosted/batches/([a-f0-9]{32})\Z")
TEST_USER = re.compile(r"[a-z0-9][a-z0-9-]{0,39}\Z")
MAX_BATCH_JSON = 24 * 1024 * 1024
SESSION_SECONDS = 86400
STATE_SECONDS = 600
SESSION_HEADER = "X-Workspace-Session"

STATIC_TYPES = {
    "styles.css": "text/css; charset=utf-8",
    "app.js": "text/javascript; charset=utf-8",
    "hosted-client.js": "text/javascript; charset=utf-8",
    "browser-worker.js": "text/javascript; charset=utf-8",
}
PYODIDE_TYPES = {
    "pyodide.js": "text/javascript; charset=utf-8",
    "pyodide.mjs": "text/javascript; charset=utf-8",
    "pyodide.asm.js": "text/javascript; charset=utf-8",
    "pyodide.asm.mjs": "text/javascript; charset=utf-8",
    "pyodide.asm.wasm": "application/wasm",
    "pyodide-lock.json": "application/json",
    "python_stdlib.zip": "application/zip",
}
IMAGE_SOURCES = " ".join("https://" + host for host in (
    "m.media-amazon.com", "images-na.ssl-images-amazon.com", "images-eu.ssl-images-amazon.com",
    "images-fe.ssl-images-amazon.com", "images.amazon.com", "ecx.images-amazon.com",
))


class RequestError(ValueError):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def setting(name, default=""):
    filename = os.environ.get(f"{name}_FILE")
    if filename:
        return Path(filename).read_text(encoding="utf-8").strip()
    return os.environ.get(name, default)


def hosted_origin(raw, test_mode):
    value = raw.rstrip("/")
    parts = urlsplit(value)
    host = parts.hostname
    if (
        parts.scheme not in ("http", "https") or not host or parts.username is not None
        or parts.password is not None or parts.path or parts.query or parts.fragment
        or not re.fullmatch(r"[A-Za-z0-9.-]+(?::[0-9]{1,5})?", parts.netloc)
    ):
        raise ValueError("Set HOSTED_ORIGIN to the public origin, with no path.")
    port = parts.port
    if test_mode and host not in ("127.0.0.1", "localhost"):
        raise ValueError("Hosted test mode requires a localhost or 127.0.0.1 origin.")
    if parts.scheme != "https" and not test_mode:
        raise ValueError("Use an HTTPS origin for the hosted app.")
    default = 443 if parts.scheme == "https" else 80
    authority = f"{host}:{port}" if port and port != default else host
    return f"{parts.scheme}://{authority}", authority


class HostedServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, store, origin, *, identity=None, test_mode=False,
                 pyodide_dir=None, engine_zip=None):
        self.origin, self.host = hosted_origin(origin, test_mode)
        self.store = store
        self.identity = identity
        self.test_mode = test_mode
        self.secure = self.origin.startswith("https:")
        prefix = "__Host-" if self.secure else ""
        self.session_cookie = prefix + "workspace"
        self.state_cookie = prefix + "workspace-lwa"
        self.pyodide_dir = Path(pyodide_dir) if pyodide_dir else None
        self.engine_zip = Path(engine_zip) if engine_zip else None
        super().__init__(address, HostedHandler)


class HostedHandler(BaseHTTPRequestHandler):
    def log_message(self, _format, *_args):
        pass

    def setup(self):
        self.request.settimeout(20)
        super().setup()

    def headers_for(self, status, size, content_type, headers=()):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header(
            "Content-Security-Policy",
            f"default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; worker-src 'self'; "
            f"img-src 'self' {IMAGE_SOURCES}; frame-ancestors 'none'; object-src 'none'; "
            "base-uri 'none'; form-action 'self'",
        )
        if self.server.secure:
            self.send_header("Strict-Transport-Security", "max-age=31536000")
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()

    def send_body(self, status, body, content_type="text/html; charset=utf-8", headers=()):
        self.headers_for(status, len(body), content_type, headers)
        self.wfile.write(body)

    def send_json(self, status, payload, headers=()):
        self.send_body(status, json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                       "application/json; charset=utf-8", headers)

    def redirect(self, target, headers=()):
        self.send_body(303, b"", headers=(*headers, ("Location", target)))

    def cookie(self, name):
        raw = self.headers.get_all("Cookie", ())
        if len(raw) != 1:
            return ""
        cookies = SimpleCookie()
        try:
            cookies.load(raw[0])
        except CookieError:
            return ""
        return cookies[name].value if name in cookies else ""

    def set_cookie(self, name, value, age):
        cookies = SimpleCookie()
        cookies[name] = value
        cookies[name]["path"] = "/"
        cookies[name]["httponly"] = True
        cookies[name]["samesite"] = "Lax"
        cookies[name]["max-age"] = age
        if self.server.secure:
            cookies[name]["secure"] = True
        return "Set-Cookie", cookies[name].OutputString()

    def read_session(self):
        token = self.cookie(self.server.session_cookie)
        if not OPAQUE_TOKEN.fullmatch(token):
            return {"authenticated": False, "schema_version": SCHEMA_VERSION}
        owner = self.server.store.session_owner(session_digest(token))
        if owner is None:
            return {"authenticated": False, "schema_version": SCHEMA_VERSION}
        return {"authenticated": True, "schema_version": SCHEMA_VERSION,
                "owner": owner, "session": session_fingerprint(token)}

    def require_owner(self):
        current = self.read_session()
        headers = self.headers.get_all(SESSION_HEADER, ())
        expected = current.get("session", "")
        if (
            not current["authenticated"] or len(headers) != 1
            or not re.fullmatch(r"[a-f0-9]{64}", headers[0])
            or not compare_digest(headers[0], expected)
        ):
            raise RequestError(401, "Sign in again to open this workspace.")
        return current["owner"]

    def start_session(self, subject):
        owner = self.server.store.owner_for(subject)
        old = self.cookie(self.server.session_cookie)
        if OPAQUE_TOKEN.fullmatch(old):
            self.server.store.drop_session(session_digest(old))
        token = new_token()
        self.server.store.put_session(owner, session_digest(token),
                                      datetime.now(timezone.utc) + timedelta(seconds=SESSION_SECONDS))
        cookie = self.set_cookie(self.server.session_cookie, token, SESSION_SECONDS)
        return {"authenticated": True, "schema_version": SCHEMA_VERSION,
                "owner": owner, "session": session_fingerprint(token)}, cookie

    def signout(self):
        cookie = self.set_cookie(self.server.session_cookie, "", 0)
        clear_state = self.set_cookie(self.server.state_cookie, "", 0)
        current = self.read_session()
        if current["authenticated"]:
            self.require_owner()
            self.server.store.drop_session(session_digest(self.cookie(self.server.session_cookie)))
        self.send_json(200, {"authenticated": False, "schema_version": SCHEMA_VERSION}, (cookie, clear_state))

    def read_body(self, content_type, limit):
        if self.headers.get_content_type() != content_type or self.headers.get("Transfer-Encoding"):
            raise RequestError(415, "This request uses an unsupported format.")
        lengths = self.headers.get_all("Content-Length", ())
        if len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,10}", lengths[0]):
            raise RequestError(400, "A request body is required.")
        length = int(lengths[0])
        if length > limit:
            raise RequestError(413, "This batch exceeds the size limit.")
        body = self.rfile.read(length)
        if len(body) != length:
            raise RequestError(400, "The request body is incomplete.")
        return body

    def read_json(self, limit=MAX_BATCH_JSON):
        body = self.read_body("application/json", limit)
        try:
            value = json.loads(body)
        except (ValueError, UnicodeError, RecursionError):
            raise RequestError(400, "Send a JSON object.") from None
        if not isinstance(value, dict):
            raise RequestError(400, "Send a JSON object.")
        return value

    def send_file(self, path, content_type):
        if path is None:
            raise RequestError(404, "File unavailable.")
        try:
            source = path.open("rb")
        except (FileNotFoundError, IsADirectoryError):
            raise RequestError(404, "File unavailable.") from None
        with source:
            self.headers_for(200, os.fstat(source.fileno()).st_size, content_type)
            copyfileobj(source, self.wfile)

    def show_home(self, query):
        if self.read_session()["authenticated"]:
            page = (STATIC / "index.html").read_text(encoding="utf-8")
            page = page.replace(APP_SCRIPT, f"{HOSTED_SCRIPT}\n  {APP_SCRIPT}", 1)
            self.send_body(200, page.encode("utf-8"))
            return
        failure = '<p class="notice error" role="alert">Sign-in could not be verified. Try again.</p>' if query == "login=failed" else ""
        if self.server.test_mode:
            control = ('<form method="post" action="/auth/test-login" class="button-row">'
                       '<button name="user" value="alice" class="button-primary">Sign in as Alice</button>'
                       '<button name="user" value="jamie">Sign in as Jamie</button></form>')
        else:
            control = '<a class="button button-primary" href="/auth/login">Sign in with Amazon</a>'
        page = f'''<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Amazon order splitter</title><link rel="stylesheet" href="/static/styles.css"></head>
<body><header class="app-header"><div class="header-inner"><h1>Amazon order splitter</h1></div></header>
<main id="main-content"><section class="batch-shell"><h2>Saved batches</h2>
<p>Sign in to open your private order workspace.</p>{failure}{control}</section></main></body></html>'''
        self.send_body(200, page.encode("utf-8"))

    def auth_callback(self, query):
        clear = self.set_cookie(self.server.state_cookie, "", 0)
        try:
            values = parse_qs(query, max_num_fields=8)
            codes, states = values.get("code", []), values.get("state", [])
            if "error" in values or len(codes) != 1 or len(states) != 1:
                raise LoginError("Sign-in could not be verified.")
            subject = self.server.identity.complete(codes[0], states[0], self.cookie(self.server.state_cookie))
        except (LoginError, ValueError):
            self.redirect("/?login=failed", (clear,))
            return
        _, session = self.start_session("amazon:" + subject)
        self.redirect("/", (clear, session))

    def test_login(self, path):
        if not self.server.test_mode:
            raise RequestError(404, "This action is unavailable.")
        if path == "/auth/test-login":
            try:
                values = parse_qs(self.read_body("application/x-www-form-urlencoded", 1024).decode(), max_num_fields=4)
            except (ValueError, UnicodeError):
                raise RequestError(400, "Choose a test account.") from None
            names = values.get("user", [])
            name = names[0] if len(names) == 1 else None
        else:
            name = self.read_json(1024).get("user")
        if not isinstance(name, str) or not TEST_USER.fullmatch(name):
            raise RequestError(400, "Choose a test account.")
        session, cookie = self.start_session("test:" + name)
        if path == "/auth/test-login":
            self.redirect("/", (cookie,))
        else:
            self.send_json(200, session, (cookie,))

    def get(self, path, query):
        if path == "/":
            self.show_home(query)
        elif path == "/auth/login" and self.server.identity is not None:
            target, state = self.server.identity.begin()
            self.redirect(target, (self.set_cookie(self.server.state_cookie, state, STATE_SECONDS),))
        elif path == "/auth/callback" and self.server.identity is not None:
            self.auth_callback(query)
        elif path == "/api/hosted/session":
            self.send_json(200, self.read_session())
        elif path == "/api/hosted/batches":
            owner = self.require_owner()
            self.send_json(200, {"batches": self.server.store.list_batches(owner)})
        elif match := BATCH_PATH.fullmatch(path):
            owner = self.require_owner()
            record = self.server.store.get_batch(owner, match.group(1))
            if record is None:
                raise RequestError(404, "That batch is unavailable.")
            self.send_json(200, {"record": record})
        elif path == "/static/browser-engine.zip":
            self.send_file(self.server.engine_zip, "application/zip")
        elif path.startswith("/static/pyodide/") and self.server.pyodide_dir:
            name = path.removeprefix("/static/pyodide/")
            if name not in PYODIDE_TYPES:
                raise RequestError(404, "File unavailable.")
            self.send_file(self.server.pyodide_dir / name, PYODIDE_TYPES[name])
        elif path.startswith("/static/") and path.removeprefix("/static/") in STATIC_TYPES:
            name = path.removeprefix("/static/")
            self.send_file(STATIC / name, STATIC_TYPES[name])
        else:
            raise RequestError(404, "This action is unavailable.")

    def post(self, path):
        if path == "/api/hosted/commit":
            owner = self.require_owner()
            token = self.cookie(self.server.session_cookie)
            payload = self.read_json()
            self.send_json(200, self.server.store.commit(owner, payload, session_digest=session_digest(token)))
        elif path == "/auth/logout":
            self.signout()
        elif path in ("/api/hosted/test-login", "/auth/test-login"):
            self.test_login(path)
        else:
            raise RequestError(404, "This action is unavailable.")

    def dispatch(self, method):
        try:
            if method == "GET" and self.path == "/healthz":
                if not self.server.store.ping():
                    raise RequestError(503, "The workspace is temporarily unavailable.")
                self.send_json(200, {"ok": True})
                return
            hosts = self.headers.get_all("Host", ())
            if len(hosts) != 1 or hosts[0].lower() != self.server.host:
                raise RequestError(403, "Open the app on its configured address.")
            target = urlsplit(self.path)
            if target.scheme or target.netloc or not self.path.startswith("/"):
                raise RequestError(400, "Invalid request address.")
            if method == "POST":
                if self.headers.get_all("Origin", ()) != [self.server.origin]:
                    raise RequestError(403, "Send changes from the hosted workspace.")
                self.post(target.path)
            else:
                self.get(target.path, target.query)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except RequestError as error:
            self.send_json(error.status, {"error": str(error)})
        except StoreError as error:
            self.send_json(error.status, {"error": str(error) if error.status < 500 else "The workspace is unavailable."})
        except (TimeoutError, OSError, ValueError, RecursionError):
            self.send_json(503, {"error": "The workspace is temporarily unavailable."})
        except Exception:
            print("Hosted request failed.", file=sys.stderr)
            self.send_json(503, {"error": "The workspace is temporarily unavailable."})

    def do_GET(self):
        self.dispatch("GET")

    def do_POST(self):
        self.dispatch("POST")


def main():
    parser = argparse.ArgumentParser(description="Run the hosted Amazon order splitter.")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8080")))
    parser.add_argument("--recover-only", action="store_true", help="migrate an isolated database and reapply deletion markers")
    args = parser.parse_args()
    try:
        test_mode = setting("HOSTED_TEST_MODE") == "1"
        origin, _ = hosted_origin(setting("HOSTED_ORIGIN"), test_mode)
        dsn = setting("DATABASE_URL")
        markers = setting("HOSTED_DELETION_DIRECTORY")
        if not dsn or not markers:
            raise RequestError(400, "Set DATABASE_URL and HOSTED_DELETION_DIRECTORY.")
        client_id, client_secret = setting("LWA_CLIENT_ID"), setting("LWA_CLIENT_SECRET")
        if not test_mode and not args.recover_only and not (client_id and client_secret):
            raise RequestError(400, "Set LWA_CLIENT_ID and LWA_CLIENT_SECRET.")
        store = HostedStore(dsn, markers)
        store.migrate()
        store.reapply_deletions()
        if args.recover_only:
            store.purge_sessions()
            return 0
        identity = None if test_mode else AmazonIdentity(client_id, client_secret, origin + "/auth/callback")
        with HostedServer(("0.0.0.0", args.port), store, origin, identity=identity, test_mode=test_mode,
                          pyodide_dir=setting("HOSTED_PYODIDE_DIR"), engine_zip=setting("HOSTED_ENGINE_ZIP")) as server:
            print(f"Hosted workspace listening on port {server.server_port}", flush=True)
            server.serve_forever()
    except KeyboardInterrupt:
        return 0
    except RequestError as error:
        print(str(error), file=sys.stderr)
        return 1
    except Exception:
        print("Could not start the hosted workspace. Check service configuration and storage.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
