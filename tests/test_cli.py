import os
import stat

from typer.testing import CliRunner

from bini_cli import config, ops
from bini_cli.api import ApiError, Client, plan_limit_line
from bini_cli.main import app

runner = CliRunner()


# ── login / credentials ─────────────────────────────────────────────────────
def test_login_writes_credentials_600(api):
    r = runner.invoke(app, ["login", "--email", "t@example.com"], input="pw\n")
    assert r.exit_code == 0, r.output
    p = config.credentials_path()
    assert stat.S_IMODE(os.stat(p).st_mode) == 0o600
    assert config.load()["refresh"] == "ref-1"


def test_login_wrong_password_one_line(api):
    r = runner.invoke(app, ["login", "--email", "t@example.com"], input="nope\n")
    assert r.exit_code == 1
    assert "Email or password is wrong" in r.output
    assert not config.credentials_path().exists()


def test_not_logged_in(api):
    r = runner.invoke(app, ["fleet", "ls"])
    assert r.exit_code == 1
    assert "Not logged in. Run: bini login" in r.output


# ── token refresh ───────────────────────────────────────────────────────────
def test_expired_access_refreshes_and_retries(logged_in):
    logged_in.valid_access = {"acc-2"}  # acc-1 has expired
    with Client() as c:
        apps = ops.list_apps(c)
    assert [a["name"] for a in apps] == ["shop", "Blog"]
    creds = config.load()
    assert creds["access"] == "acc-2" and creds["refresh"] == "ref-2"  # rotated pair saved
    assert logged_in.count("POST", "/v1/auth/token/refresh/") == 1
    assert stat.S_IMODE(os.stat(config.credentials_path()).st_mode) == 0o600


def test_refresh_fails_says_login_again(logged_in):
    logged_in.valid_access = {"acc-2"}
    logged_in.refresh_ok = False
    r = runner.invoke(app, ["fleet", "ls"])
    assert r.exit_code == 1
    assert "Session expired. Run: bini login" in r.output


# ── plan errors ─────────────────────────────────────────────────────────────
def test_app_limit_is_one_plain_line(logged_in):
    logged_in.app_limit_hit = True
    r = runner.invoke(app, ["fleet", "create", "second"])
    assert r.exit_code == 1
    assert r.output.strip() == "Harbor allows 1 fleet, upgrade at binihost.com/billing"


def test_budget_error_names_plan(logged_in):
    r = runner.invoke(app, ["fleet", "scale", "shop", "web", "9"])
    assert r.exit_code == 1
    line = r.output.strip()
    assert line.startswith("Harbor: Resource limit exceeds account budget")
    assert line.endswith("upgrade at binihost.com/billing")
    assert "\n" not in line


def test_plan_limit_line_plural():
    assert plan_limit_line("App limit reached (3 apps on your plan).", "Convoy") == \
        "Convoy allows 3 fleets, upgrade at binihost.com/billing"


def test_quota_shows_plan_and_limits(logged_in):
    r = runner.invoke(app, ["quota"])
    assert r.exit_code == 0, r.output
    assert "Harbor" in r.output
    assert "1 / 1" in r.output and "256 MB / 512 MB" in r.output


# ── rm confirm ──────────────────────────────────────────────────────────────
def test_rm_wrong_confirm_never_deletes(logged_in):
    r = runner.invoke(app, ["fleet", "rm", "shop", "--confirm-name", "shopp"])
    assert r.exit_code == 1
    assert "Not deleted" in r.output
    assert logged_in.count("DELETE", "/v1/fleet/apps/7/") == 0


def test_rm_non_interactive_needs_confirm_name(logged_in):
    r = runner.invoke(app, ["fleet", "rm", "shop"])  # CliRunner stdin is not a tty
    assert r.exit_code == 1
    assert "--confirm-name" in r.output
    assert logged_in.count("DELETE", "/v1/fleet/apps/7/") == 0


def test_rm_by_id_with_name_confirm(logged_in):
    r = runner.invoke(app, ["fleet", "rm", "7", "--confirm-name", "shop"])
    assert r.exit_code == 0, r.output
    assert logged_in.count("DELETE", "/v1/fleet/apps/7/") == 1


def test_mcp_delete_needs_exact_name(logged_in):
    from bini_cli import mcp_server
    assert "error" in mcp_server.delete_fleet("shop", confirm="SHOP")
    assert logged_in.count("DELETE", "/v1/fleet/apps/7/") == 0
    assert mcp_server.delete_fleet("shop", confirm="shop") == {"deleted": "shop", "id": 7}


# ── resolve / verbs ─────────────────────────────────────────────────────────
def test_resolve_by_name_case_insensitive_and_id(logged_in):
    with Client() as c:
        assert ops.resolve_app(c, "blog")["id"] == 9
        assert ops.resolve_app(c, "9")["name"] == "Blog"
        try:
            ops.resolve_app(c, "nope")
            raise AssertionError
        except ApiError as e:
            assert "No fleet named 'nope'" in str(e)


def test_service_level_restart_refused(logged_in):
    r = runner.invoke(app, ["fleet", "restart", "shop", "web"])
    assert r.exit_code == 1
    assert "whole fleet" in r.output


def test_logs_collects_backlog(logged_in):
    import json as _j

    class WS:
        def __init__(self):
            self.msgs = [_j.dumps({"type": "connected"}), _j.dumps({"type": "log", "data": "hello\n"})]
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def recv(self, timeout=None):
            if self.msgs:
                return self.msgs.pop(0)
            raise TimeoutError
    seen = {}

    def connect(url, open_timeout=None):
        seen["url"] = url
        return WS()
    with Client() as c:
        assert ops.logs(c, "shop", "web", tail=5, connect=connect) == ["hello"]
    assert seen["url"].startswith("wss://api.test/v1/fleet/apps/7/logs/stream/?")
    assert "service=web" in seen["url"] and "tail=5" in seen["url"]


def test_create_without_id_and_import_summary(logged_in, tmp_path, monkeypatch):
    """Live API: create answers without an id; import answers {created, updated, total}."""
    import httpx
    from bini_cli import api as api_mod
    fake = logged_in
    orig = fake.__call__

    def call(req):
        if req.method == "POST" and req.url.path == "/v1/fleet/apps/":
            fake.apps.append({"id": 12, "name": "new1", "slug": "new1"})
            return httpx.Response(201, json={"name": "new1"})
        if req.url.path == "/v1/fleet/apps/12/import-compose/":
            return httpx.Response(201, json={"created": ["web"], "updated": [], "total": 1, "services": []})
        return orig(req)
    t = httpx.MockTransport(call)
    def _init(self, transport):
        self.base_url = "https://api.test"
        self._http = httpx.Client(base_url=self.base_url, transport=transport)
        self._plan_name = None
    monkeypatch.setattr(api_mod.Client, "__init__", lambda self, transport_=None, base_url=None: _init(self, t))
    r = runner.invoke(app, ["fleet", "create", "new1"])
    assert "Created fleet 'new1' (id 12)" in r.output, r.output
    (tmp_path / "c.yml").write_text("services: {web: {image: nginx}}\n")
    r = runner.invoke(app, ["fleet", "import-compose", "new1", str(tmp_path / "c.yml")])
    assert "Compose imported (new: web)" in r.output, r.output


# ── 0.2: browser SSO login ──────────────────────────────────────────────────
def _browser(state_override=None, code="code-1"):
    """Stands in for the user's browser: follows the authorize URL straight to the loopback."""
    import threading
    import urllib.request
    from urllib.parse import parse_qs, urlencode, urlsplit
    seen = {}

    def open_url(url):
        q = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        seen.update(q, url=url)
        back = q["redirect_uri"] + "?" + urlencode({"code": code, "state": state_override or q["state"]})
        threading.Thread(target=lambda: urllib.request.urlopen(back, timeout=5).read(), daemon=True).start()
    return open_url, seen


def test_sso_login_pkce_loopback_saves_biniyog_pair(api):
    open_url, seen = _browser()
    with Client() as c:
        me = c.sso_login(open_url, timeout=10, issuer="https://auth.test")
    assert me["email"] == "t@example.com"
    assert seen["client_id"] == "bini-cli" and seen["code_challenge_method"] == "S256"
    assert seen["redirect_uri"].startswith("http://127.0.0.1:") and seen["redirect_uri"].endswith("/callback")
    form = next(b for m, p, b in api.calls if p == "sso:token")
    from bini_cli import sso
    assert sso.challenge(form["code_verifier"]) == seen["code_challenge"]  # verifier matches the challenge
    assert form["redirect_uri"] == seen["redirect_uri"]
    creds = config.load()
    assert creds["auth"] == "sso" and creds["access"] == "sso-acc-1" and creds["refresh"] == "sso-ref-1"
    assert creds["email"] == "t@example.com"
    assert stat.S_IMODE(os.stat(config.credentials_path()).st_mode) == 0o600


def test_sso_login_state_mismatch_refused(api):
    open_url, _ = _browser(state_override="someone-else")
    with Client() as c:
        try:
            c.sso_login(open_url, timeout=10, issuer="https://auth.test")
            raise AssertionError("must refuse")
        except ApiError as e:
            assert "did not match" in str(e)
    assert not any(p == "sso:token" for _, p, _ in api.calls)  # no code exchange
    assert not config.credentials_path().exists()


def test_sso_session_refreshes_at_the_issuer(api):
    config.save({"api": "https://api.test", "auth": "sso", "issuer": "https://auth.test",
                 "email": "t@example.com", "access": "sso-acc-1", "refresh": "sso-ref-1"})
    api.valid_access = {"sso-acc-2"}  # sso-acc-1 expired
    r = runner.invoke(app, ["host", "fleet", "ls"])
    assert r.exit_code == 0, r.output
    assert api.count("POST", "sso:refresh") == 1 and api.count("POST", "/v1/auth/token/refresh/") == 0
    assert config.load()["refresh"] == "sso-ref-2"


def test_sso_logout_is_local_only(api):
    config.save({"api": "https://api.test", "auth": "sso", "issuer": "https://auth.test",
                 "access": "sso-acc-1", "refresh": "sso-ref-1"})
    r = runner.invoke(app, ["logout"])
    assert r.exit_code == 0
    assert not config.credentials_path().exists()
    assert api.calls == []  # never ends the user's other bini sessions


def test_login_password_flag_keeps_old_flow(api):
    r = runner.invoke(app, ["login", "--password"], input="t@example.com\npw\n")
    assert r.exit_code == 0, r.output
    assert config.load()["access"] == "acc-1" and "auth" not in config.load()


def test_login_no_browser_prints_url(api, monkeypatch):
    from bini_cli import api as api_mod
    shown = []

    def fake_sso(self, open_url, timeout=300, issuer=None):
        open_url("https://auth.test/v1/auth/oidc/authorize/?x=1")
        return {"email": "t@example.com"}
    monkeypatch.setattr(api_mod.Client, "sso_login", fake_sso)
    monkeypatch.setattr("webbrowser.open", lambda url: shown.append(url) or True)
    r = runner.invoke(app, ["login", "--no-browser"])
    assert r.exit_code == 0, r.output
    assert "https://auth.test/v1/auth/oidc/authorize/?x=1" in r.output and shown == []
    assert "Logged in as t@example.com" in r.output


# ── 0.2: layout — core + host, 0.1 spellings still work ─────────────────────
def test_host_fleet_and_old_fleet_alias_same_output(logged_in):
    a = runner.invoke(app, ["host", "fleet", "ls"])
    b = runner.invoke(app, ["fleet", "ls"])
    assert a.exit_code == 0 and b.exit_code == 0
    assert a.output == b.output and "shop" in a.output


def test_host_quota_and_old_quota_alias(logged_in):
    a = runner.invoke(app, ["host", "quota"])
    b = runner.invoke(app, ["quota"])
    assert a.exit_code == 0 and a.output == b.output and "Harbor" in a.output


def test_aliases_hidden_from_top_help(api):
    out = runner.invoke(app, ["--help"]).output
    assert " host " in out and " mcp " in out
    assert " fleet " not in out and " quota " not in out
    import typer.main
    visible = {n for n, c in typer.main.get_command(app).commands.items() if not c.hidden}
    assert visible == {"login", "logout", "whoami", "account", "host", "mcp", "guide", "version"}


def test_mcp_bare_and_host_both_start_host_server(monkeypatch):
    from bini_cli import mcp_server
    started = []
    monkeypatch.setattr(mcp_server, "main", lambda: started.append(1))
    assert runner.invoke(app, ["mcp"]).exit_code == 0
    assert runner.invoke(app, ["mcp", "host"]).exit_code == 0
    assert started == [1, 1]


def test_account_shows_login_kind(logged_in):
    r = runner.invoke(app, ["account"])
    assert r.exit_code == 0, r.output
    assert "t@example.com" in r.output and "email + password" in r.output


def test_plugins_load_and_bad_plugin_does_not_break(monkeypatch):
    import typer
    from bini_cli import main as main_mod
    good = typer.Typer()

    @good.command("hello")
    def hello():
        typer.echo("hi from plugin")

    class EP:
        def __init__(self, name, obj):
            self.name, self._obj = name, obj

        def load(self):
            if isinstance(self._obj, Exception):
                raise self._obj
            return self._obj
    eps = [EP("demo", good), EP("broken", ImportError("x")), EP("host", typer.Typer())]
    monkeypatch.setattr("importlib.metadata.entry_points", lambda group: eps if group == "bini.plugins" else [])
    target = typer.Typer()
    target.command("version")(lambda: None)
    assert main_mod.load_plugins(target) == ["demo"]  # broken skipped, core name 'host' never replaced
    r = runner.invoke(target, ["demo", "hello"])
    assert r.output.strip() == "hi from plugin"
