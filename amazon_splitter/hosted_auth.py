"""Login with Amazon for hosted identity and independently scoped app sessions."""

from base64 import urlsafe_b64encode
from hashlib import sha256
from hmac import compare_digest
import json
import re
from secrets import token_urlsafe
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener


AUTHORIZE = "https://www.amazon.com/ap/oa"
TOKEN = "https://api.amazon.com/auth/o2/token"
PROFILE = "https://api.amazon.com/user/profile"
OPAQUE_TOKEN = re.compile(r"[A-Za-z0-9_-]{43}\Z")


class LoginError(ValueError):
    pass


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def new_token():
    return token_urlsafe(32)


def session_digest(token):
    return sha256(token.encode("ascii")).hexdigest()


def session_fingerprint(token):
    return sha256(b"hosted-workspace-view\x00" + token.encode("ascii")).hexdigest()


class AmazonIdentity:
    def __init__(self, client_id, client_secret, callback):
        self.client_id = client_id
        self.client_secret = client_secret
        self.callback = callback
        self.opener = build_opener(_NoRedirect())

    def begin(self):
        state, verifier = new_token(), new_token()
        challenge = urlsafe_b64encode(sha256(verifier.encode("ascii")).digest()).decode("ascii").rstrip("=")
        query = urlencode({
            "client_id": self.client_id,
            "scope": "profile:user_id",
            "response_type": "code",
            "redirect_uri": self.callback,
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        })
        return f"{AUTHORIZE}?{query}", f"{state}.{verifier}"

    def complete(self, code, state, browser_state):
        saved_state, _, verifier = browser_state.partition(".")
        if (
            not OPAQUE_TOKEN.fullmatch(state)
            or not OPAQUE_TOKEN.fullmatch(saved_state)
            or not OPAQUE_TOKEN.fullmatch(verifier)
            or not compare_digest(state, saved_state)
            or not re.fullmatch(r"[!-~]{1,2048}", code)
        ):
            raise LoginError("Sign-in could not be verified. Try again.")

        form = urlencode({
            "grant_type": "authorization_code",
            "code": code,
            "client_id": self.client_id,
            "client_secret": self.client_secret,
            "redirect_uri": self.callback,
            "code_verifier": verifier,
        }).encode("ascii")
        tokens = self._read_json(Request(TOKEN, data=form, headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
        }))
        access_token = tokens.get("access_token")
        if not isinstance(access_token, str) or not re.fullmatch(r"[!-~]{1,8192}", access_token):
            raise LoginError("Amazon could not confirm your identity. Try again.")
        profile = self._read_json(Request(PROFILE, headers={
            "Authorization": f"Bearer {access_token}", "Accept": "application/json",
        }))
        subject = profile.get("user_id")
        if not isinstance(subject, str) or not re.fullmatch(r"[A-Za-z0-9._:-]{1,255}", subject):
            raise LoginError("Amazon could not confirm your identity. Try again.")
        return subject

    def _read_json(self, request):
        try:
            with self.opener.open(request, timeout=10) as response:
                body = response.read(65537)
            if len(body) > 65536:
                raise ValueError
            result = json.loads(body)
            if not isinstance(result, dict):
                raise ValueError
            return result
        except (URLError, OSError, ValueError, UnicodeError):
            raise LoginError("Amazon could not confirm your identity. Try again.") from None
