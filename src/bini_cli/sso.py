"""Browser login through the bini SSO (biniyog OIDC, PKCE S256 + 127.0.0.1 loopback).

The CLI is a public client: no secret ships with it. It proves itself with a one-time
PKCE verifier and receives the code on a short-lived listener bound to 127.0.0.1.
"""
from __future__ import annotations

import base64
import hashlib
import os
import secrets
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlencode, urlsplit

DEFAULT_AUTH = "https://api.biniyog.net"
CLIENT_ID = "bini-cli"
CALLBACK_PATH = "/callback"

_DONE_PAGE = (b"<!doctype html><meta charset=utf-8><title>bini</title>"
              b"<body style='font-family:system-ui;text-align:center;padding-top:15vh'>"
              b"<h2>You are logged in to bini.</h2><p>You can close this tab and go back to the terminal.</p>")
_FAIL_PAGE = (b"<!doctype html><meta charset=utf-8><title>bini</title>"
              b"<body style='font-family:system-ui;text-align:center;padding-top:15vh'>"
              b"<h2>Login did not finish.</h2><p>Go back to the terminal for details.</p>")


class SsoError(Exception):
    pass


def auth_url() -> str:
    return (os.environ.get("BINI_AUTH_URL") or DEFAULT_AUTH).rstrip("/")


def new_verifier() -> str:
    return secrets.token_urlsafe(64)[:96]  # 43–128 unreserved chars (RFC 7636)


def challenge(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()


def authorize_url(issuer: str, redirect_uri: str, state: str, verifier: str) -> str:
    q = {"response_type": "code", "client_id": CLIENT_ID, "redirect_uri": redirect_uri,
         "scope": "openid email profile", "state": state,
         "code_challenge": challenge(verifier), "code_challenge_method": "S256"}
    return f"{issuer}/v1/auth/oidc/authorize/?{urlencode(q)}"


class Receiver:
    """One-shot HTTP listener on 127.0.0.1:<free port> that waits for /callback."""

    def __init__(self):
        result: dict = {}

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                parts = urlsplit(self.path)
                if parts.path != CALLBACK_PATH:
                    self.send_response(404)
                    self.end_headers()
                    return
                q = {k: v[0] for k, v in parse_qs(parts.query).items()}
                result.update(q)
                ok = "code" in q
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(_DONE_PAGE if ok else _FAIL_PAGE)

            def log_message(self, *a):  # keep the terminal clean
                pass

        self.result = result
        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.server.timeout = 0.5

    @property
    def redirect_uri(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}{CALLBACK_PATH}"

    def wait(self, timeout: float) -> dict:
        deadline = time.monotonic() + timeout
        try:
            while not self.result and time.monotonic() < deadline:
                self.server.handle_request()
        finally:
            self.server.server_close()
        if not self.result:
            raise SsoError("Login timed out. Run bini login again.")
        return self.result
