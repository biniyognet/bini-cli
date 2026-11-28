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
