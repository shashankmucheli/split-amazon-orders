"""Exercise hosted authentication and HTTP boundaries with synthetic accounts."""

from hashlib import sha256
from http.client import parse_headers
from io import BytesIO
import json
from types import SimpleNamespace
import unittest
from urllib.parse import parse_qs, urlsplit

from amazon_splitter.hosted import HostedHandler, SESSION_HEADER, hosted_origin
from amazon_splitter.hosted_auth import AmazonIdentity, LoginError, PROFILE, TOKEN
from amazon_splitter.hosted_store import SCHEMA_VERSION


class MockSocket:
    def __init__(self, body):
        self.reader = BytesIO(body)
        self.writer = BytesIO()

    def settimeout(self, _timeout):
        pass

    def makefile(self, _mode, _size):
        return self.reader

    def sendall(self, content):
        self.writer.write(content)

    def response(self):
        wire = BytesIO(self.writer.getvalue())
        status = int(wire.readline().split()[1])
        headers = parse_headers(wire)
        return status, headers, wire.read()


class MockStore:
    def __init__(self):
        self.sessions = {}
        self.commits = []

    def ping(self):
        return True

    def owner_for(self, subject):
        return sha256(subject.encode()).hexdigest()[:32]

    def put_session(self, owner, digest, expires_at):
        self.sessions[digest] = owner

    def session_owner(self, digest):
        return self.sessions.get(digest)

    def drop_session(self, digest):
        self.sessions.pop(digest, None)

    def list_batches(self, owner):
        return [{"id": owner, "revision": 1, "batch": {"name": "Fixture"}}]

    def get_batch(self, owner, batch_id):
        return self.list_batches(owner)[0] if owner == batch_id else None

    def commit(self, owner, payload, *, session_digest):
        self.commits.append((owner, payload, session_digest))
        return {"records": [], "schema_version": SCHEMA_VERSION}


class MockAmazon:
    def __init__(self):
        self.requests = []

    def open(self, request, timeout):
        self.requests.append(request)
        if request.full_url == TOKEN:
            response = {"access_token": "short-lived-test-access", "refresh_token": "test-refresh"}
        elif request.full_url == PROFILE:
            response = {"user_id": "amzn1.account.fixture", "email": "ignored@example.test"}
        else:
            raise AssertionError("Unexpected outbound target")
        return BytesIO(json.dumps(response).encode())


class HostedHttpTests(unittest.TestCase):
    def setUp(self):
        self.store = MockStore()
        self.server = SimpleNamespace(
            origin="http://127.0.0.1:8785", host="127.0.0.1:8785", store=self.store,
            identity=None, secure=False, test_mode=True, session_cookie="workspace",
            state_cookie="workspace-lwa", pyodide_dir=None, engine_zip=None,
        )

    def request(self, method, target, *, cookie=None, session=None, data=None, origin=None):
        headers = f"Host: {self.server.host}\r\n"
        if cookie:
            headers += f"Cookie: {cookie}\r\n"
        if session:
            headers += f"{SESSION_HEADER}: {session}\r\n"
        if method == "POST":
            headers += f"Origin: {origin or self.server.origin}\r\n"
        body = b""
        if data is not None:
            body = json.dumps(data).encode()
            headers += f"Content-Type: application/json\r\nContent-Length: {len(body)}\r\n"
        request = MockSocket(f"{method} {target} HTTP/1.1\r\n{headers}\r\n".encode() + body)
        HostedHandler(request, ("127.0.0.1", 1337), self.server)
        return request.response()

    def signin(self, user, cookie=None):
        status, headers, body = self.request("POST", "/api/hosted/test-login", cookie=cookie, data={"user": user})
        self.assertEqual(status, 200, body)
        return headers["Set-Cookie"].split(";", 1)[0], json.loads(body)

    def test_session_binding_on_same_browser_account_switch(self):
        cookie, alice = self.signin("alice")
        self.assertNotIn(cookie.split("=", 1)[1], self.store.sessions)
        self.assertNotIn(alice["session"], self.store.sessions)
        self.assertEqual(self.request("GET", "/api/hosted/batches", cookie=cookie)[0], 401)
        self.assertEqual(self.request("GET", "/api/hosted/batches", cookie=cookie, session=alice["session"])[0], 200)
        other, jamie = self.signin("jamie", cookie)
        self.assertNotEqual(alice["owner"], jamie["owner"])
        self.assertFalse(json.loads(self.request("GET", "/api/hosted/session", cookie=cookie)[2])["authenticated"])
        self.assertEqual(self.request("POST", "/api/hosted/commit", cookie=other,
                                      session=alice["session"], data={})[0], 401)
        self.assertEqual(self.store.commits, [])
        self.assertEqual(self.request("GET", "/api/hosted/batches/" + alice["owner"], cookie=other,
                                      session=jamie["session"])[0], 404)
        self.assertEqual(self.request("POST", "/api/hosted/commit", cookie=other,
                                      session=jamie["session"], data={}, origin="https://example.test")[0], 403)
        self.assertEqual(self.request("POST", "/api/hosted/commit", cookie=other,
                                      session=jamie["session"], data={})[0], 200)
        self.assertEqual(self.store.commits[0][0], jamie["owner"])
        status, headers, _ = self.request("POST", "/auth/logout", cookie=other, session=jamie["session"])
        self.assertEqual(status, 200)
        self.assertIn("Max-Age=0", headers["Set-Cookie"])
        self.assertFalse(json.loads(self.request("GET", "/api/hosted/session", cookie=other)[2])["authenticated"])

    def test_local_home_and_host_constraints(self):
        self.assertEqual(self.request("GET", "/healthz")[0], 200)
        self.assertIn(b"Sign in as Alice", self.request("GET", "/")[2])
        cookie, _ = self.signin("alice")
        status, headers, body = self.request("GET", "/", cookie=cookie)
        self.assertEqual(status, 200)
        self.assertLess(body.index(b"hosted-client.js"), body.index(b"app.js"))
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertIn("'wasm-unsafe-eval'", headers["Content-Security-Policy"])
        self.assertEqual(self.request("GET", "/static/pyodide/not-allowed.js")[0], 404)
        self.server.test_mode = False
        self.assertEqual(self.request("POST", "/api/hosted/test-login", data={"user": "alice"})[0], 404)
        with self.assertRaises(ValueError):
            hosted_origin("http://example.test", False)
        with self.assertRaises(ValueError):
            hosted_origin("https://example.test", True)

    def test_amazon_callback_exchanges_code_with_pkce_and_discards_tokens(self):
        self.server.origin, self.server.host = hosted_origin("https://example.test", False)
        self.server.secure = True
        self.server.test_mode = False
        self.server.session_cookie = "__Host-workspace"
        self.server.state_cookie = "__Host-workspace-lwa"
        identity = AmazonIdentity("sample-client", "sample-secret", "https://example.test/auth/callback")
        provider = identity.opener = MockAmazon()
        self.server.identity = identity

        status, headers, _ = self.request("GET", "/auth/login")
        challenge = parse_qs(urlsplit(headers["Location"]).query)
        self.assertEqual(status, 303)
        self.assertEqual(challenge["scope"], ["profile:user_id"])
        self.assertEqual(challenge["code_challenge_method"], ["S256"])
        self.assertIn("Secure", headers["Set-Cookie"])
        state_cookie = headers["Set-Cookie"].split(";", 1)[0]
        state = challenge["state"][0]
        _, failed, _ = self.request("GET", "/auth/callback?code=sample-code&state=" + state)
        self.assertEqual(failed["Location"], "/?login=failed")
        self.assertEqual(provider.requests, [])

        status, headers, body = self.request("GET", "/auth/callback?code=sample-code&state=" + state,
                                             cookie=state_cookie)
        self.assertEqual((status, headers["Location"], body), (303, "/", b""))
        self.assertEqual([request.full_url for request in provider.requests], [TOKEN, PROFILE])
        self.assertEqual(provider.requests[1].get_header("Authorization"), "Bearer short-lived-test-access")
        verifier = parse_qs(provider.requests[0].data.decode())["code_verifier"][0]
        self.assertTrue(state_cookie.endswith("." + verifier))
        output = str(headers) + str(self.store.sessions)
        for credential in ("short-lived-test-access", "test-refresh", "sample-code", "ignored@example.test"):
            self.assertNotIn(credential, output)

        with self.assertRaises(LoginError):
            identity.complete("sample-code", "é" * 43, state_cookie.split("=", 1)[1])


if __name__ == "__main__":
    unittest.main()
