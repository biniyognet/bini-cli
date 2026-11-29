"""HTTP client for the binihost.com API on the user's own login.

- Bearer access token from the credentials file.
- On 401 it refreshes once with the stored refresh token, saves the new pair, retries.
- Errors become ApiError with one plain-language line (plan limits name the plan).
"""
from __future__ import annotations

import re
import secrets
from typing import Any

import httpx

from . import config

BILLING_URL = "binihost.com/billing"
TIMEOUT = httpx.Timeout(30.0, connect=10.0)


class ApiError(Exception):
    def __init__(self, message: str, status: int = 0, code: str = ""):
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code

    def __str__(self) -> str:
        return self.message


class NotLoggedIn(ApiError):
    def __init__(self):
        super().__init__("Not logged in. Run: bini login", status=401, code="NOT_LOGGED_IN")


def _unwrap(body: Any) -> Any:
    """API answers {"success": true, "data": ...} on most routes; plain JSON on some."""
    if isinstance(body, dict) and body.get("success") is True and "data" in body:
        return body["data"]
    return body


def _error_parts(resp: httpx.Response) -> tuple[str, str]:
    """(code, message) from any of the API's error shapes."""
    try:
        body = resp.json()
    except ValueError:
        text = (resp.text or "").strip()
        return "", text[:200] or f"HTTP {resp.status_code}"
    if isinstance(body, dict):
        err = body.get("error")
        if isinstance(err, dict):
            code = str(err.get("code") or "")
            msg = str(err.get("message") or "")
            details = err.get("details")
            if code == "VALIDATION_ERROR" and isinstance(details, dict) and details:
                msg = "; ".join(
                    f"{k}: {v[0] if isinstance(v, list) and v else v}" for k, v in details.items()
                )
            return code, msg
        if isinstance(err, str):
            return "", err
        if "detail" in body:
            return str(body.get("code") or ""), str(body["detail"])
        # DRF field errors: {"field": ["msg"]}
        parts = [f"{k}: {v[0] if isinstance(v, list) and v else v}" for k, v in body.items()]
        if parts:
            return "", "; ".join(parts)
    return "", f"HTTP {resp.status_code}"


_APP_LIMIT = re.compile(r"App limit reached \((\d+) app", re.I)


def plan_limit_line(message: str, plan_name: str | None) -> str:
    """One plain line, e.g. 'Harbor allows 1 fleet, upgrade at binihost.com/billing'."""
    plan = plan_name or "Your plan"
    m = _APP_LIMIT.search(message or "")
    if m:
        n = int(m.group(1))
        return f"{plan} allows {n} fleet{'s' if n != 1 else ''}, upgrade at {BILLING_URL}"
    # Drop the server's own "Upgrade ..." / "Top up ..." tail; we add one pointer.
    core = re.split(r"\s*(?:Upgrade|Top up|Add funds)\b", message or "", maxsplit=1)[0].strip().rstrip(".")
    core = core or "Plan limit reached"
    return f"{plan}: {core}, upgrade at {BILLING_URL}"


def _is_plan_error(code: str, message: str) -> bool:
    if code.upper() == "PLAN_LIMIT_EXCEEDED":
        return True
    return bool(re.search(r"exceeds account budget|limit reached|plan allows", message or "", re.I))


class Client:
    def __init__(self, transport: httpx.BaseTransport | None = None, base_url: str | None = None):
        self.base_url = (base_url or config.api_url()).rstrip("/")
        self._http = httpx.Client(base_url=self.base_url, timeout=TIMEOUT, transport=transport,
                                  headers={"User-Agent": "bini-cli"})
        self._plan_name: str | None = None

    def close(self) -> None:
        self._http.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # ── auth ────────────────────────────────────────────────────────────────
    def login(self, email: str, password: str) -> dict:
        r = self._http.post("/v1/auth/token/", json={"email": email, "password": password})
        if r.status_code >= 400:
            code, msg = _error_parts(r)
            if r.status_code in (400, 401):
                msg = "Email or password is wrong (signed up with Google? set a password via Forgot password on binihost.com)"
            raise ApiError(msg, r.status_code, code)
        data = _unwrap(r.json())
        access, refresh = data.get("access"), data.get("refresh")
        if not access:
            raise ApiError("Login answered without a token; try again later.", r.status_code)
        user = data.get("user") or {}
        creds = {"api": self.base_url, "email": user.get("email") or email,
                 "access": access, "refresh": refresh}
        config.save(creds)
        return user

    def sso_login(self, open_url, timeout: float = 300, issuer: str | None = None) -> dict:
        """Browser login via the bini SSO. open_url(url) shows the URL to the user."""
        from . import sso
        issuer = (issuer or sso.auth_url()).rstrip("/")
        verifier, state = sso.new_verifier(), secrets.token_urlsafe(24)
        rx = sso.Receiver()
        open_url(sso.authorize_url(issuer, rx.redirect_uri, state, verifier))
        got = rx.wait(timeout)
        if got.get("state") != state:
            raise ApiError("Login answer did not match this login attempt. Run bini login again.")
        if not got.get("code"):
            raise ApiError(f"Login was not completed ({got.get('error') or 'no code'}).")
        r = self._http.post(f"{issuer}/v1/auth/oidc/token/", data={
            "grant_type": "authorization_code", "code": got["code"], "client_id": sso.CLIENT_ID,
            "redirect_uri": rx.redirect_uri, "code_verifier": verifier})
        if r.status_code != 200:
            code, msg = _error_parts(r)
            raise ApiError(f"Login failed: {msg or code or r.status_code}", r.status_code, code)
        tok = r.json()
        if not tok.get("access_token"):
            raise ApiError("Login answered without a token; try again later.", r.status_code)
        creds = {"api": self.base_url, "auth": "sso", "issuer": issuer,
                 "access": tok["access_token"], "refresh": tok.get("refresh_token")}
        config.save(creds)
        try:  # the same token must work on api.binihost.com; this also fills the email
            me = self.get("/v1/users/me/")
        except ApiError:
            config.clear()
            raise
        creds["email"] = me.get("email")
        config.save(creds)
        return me

    def logout(self) -> None:
        creds = config.load()
        if creds.get("auth") == "sso":
            # Local only: biniyog's /logout/ ends the session in every bini app and
            # browser, which is not what "log this terminal out" means.
            config.clear()
            return
        if creds.get("refresh"):
            try:
                self._http.post("/v1/auth/logout/", json={"refresh": creds["refresh"]},
                                headers=self._auth_header(creds))
            except httpx.HTTPError:
                pass  # local logout still happens
        config.clear()

    def _auth_header(self, creds: dict | None = None) -> dict:
        creds = creds if creds is not None else config.load()
        if not creds.get("access"):
            raise NotLoggedIn()
        return {"Authorization": f"Bearer {creds['access']}"}

    def _refresh(self) -> bool:
        creds = config.load()
        rt = creds.get("refresh")
        if not rt:
            return False
        if creds.get("auth") == "sso":  # biniyog issued the pair, biniyog rotates it
            r = self._http.post(f"{creds.get('issuer', '').rstrip('/')}/v1/auth/refresh/", json={"refresh": rt})
        else:
            r = self._http.post("/v1/auth/token/refresh/", json={"refresh": rt})
        if r.status_code != 200:
            return False
        data = _unwrap(r.json())
        if not data.get("access"):
            return False
        creds["access"] = data["access"]
        if data.get("refresh"):  # rotation on
            creds["refresh"] = data["refresh"]
        config.save(creds)
        return True

    # ── requests ────────────────────────────────────────────────────────────
    def request(self, method: str, path: str, **kw) -> Any:
        headers = {**kw.pop("headers", {}), **self._auth_header()}
        r = self._http.request(method, path, headers=headers, **kw)
        if r.status_code == 401 and self._refresh():
            headers.update(self._auth_header())
            r = self._http.request(method, path, headers=headers, **kw)
        if r.status_code == 401:
            raise ApiError("Session expired. Run: bini login", 401, "SESSION_EXPIRED")
        if r.status_code >= 400:
            code, msg = _error_parts(r)
            if _is_plan_error(code, msg):
                raise ApiError(plan_limit_line(msg, self.plan_name()), r.status_code, "PLAN_LIMIT")
            if r.status_code == 404 and not msg:
                msg = "Not found"
            raise ApiError(msg or f"HTTP {r.status_code}", r.status_code, code)
        if r.status_code == 204 or not r.content:
            return {}
        try:
            return _unwrap(r.json())
        except ValueError:
            return {"text": r.text}

    def get(self, path: str, **kw) -> Any:
        return self.request("GET", path, **kw)

    def post(self, path: str, **kw) -> Any:
        return self.request("POST", path, **kw)

    def patch(self, path: str, **kw) -> Any:
        return self.request("PATCH", path, **kw)

    def delete(self, path: str, **kw) -> Any:
        return self.request("DELETE", path, **kw)

    # ── helpers ─────────────────────────────────────────────────────────────
    def access_token(self) -> str:
        """Fresh-enough access token for the websocket (refreshes first if the API says 401)."""
        self.get("/v1/users/me/")
        return config.load()["access"]

    def plan_name(self) -> str | None:
        """Active Fleet plan name (e.g. 'Harbor'), or None."""
        if self._plan_name is not None:
            return self._plan_name or None
        name = ""
        try:
            headers = self._auth_header()
            r = self._http.get("/v1/billing/subscriptions/", headers=headers)
            if r.status_code == 200:
                subs = _unwrap(r.json())
                if isinstance(subs, dict):
                    subs = subs.get("results", [])
                for s in subs or []:
                    pd = s.get("plan_detail") or {}
                    if pd.get("service_type") == "fleet" and s.get("status") in ("active", "trial"):
                        name = pd.get("name") or ""
                        break
        except (httpx.HTTPError, ApiError):
            pass
        self._plan_name = name
        return name or None
