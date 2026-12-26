"""0.3: build from git, wait healthy, ship (host/rehost in one step), Ensign push."""
import io
import zipfile

import pytest
from typer.testing import CliRunner

from bini_cli import mcp_server, ops
from bini_cli.api import ApiError, Client
from bini_cli.main import app

runner = CliRunner()
NOSLEEP = {"sleep": lambda _s: None}


def test_git_context_branch_and_https_only():
    assert ops.git_context("https://github.com/a/b") == "https://github.com/a/b"
    assert ops.git_context("https://github.com/a/b", "dev") == "https://github.com/a/b#refs/heads/dev"
    with pytest.raises(ApiError):
        ops.git_context("git@github.com:a/b.git")


def test_configure_patches_port_and_health(logged_in):
    with Client() as c:
        r = ops.configure(c, "blog", 8080, "healthz")
    assert r == {"port": 8080, "health_check_path": "/healthz"}
    assert ("PATCH", "/v1/fleet/apps/9/", {"port": 8080, "health_check_path": "/healthz"}) in logged_in.calls
    with Client() as c, pytest.raises(ApiError):
        ops.configure(c, "blog", 70000)


def test_build_and_wait_until_success(logged_in):
    with Client() as c:
        b = ops.build(c, "blog", "https://github.com/a/b", "main")
        st = ops.wait_build(c, "blog", b["build_id"], timeout_s=60, **NOSLEEP)
    sent = [body for m, p, body in logged_in.calls if p == "/v1/fleet/apps/9/build/"][0]
    assert sent == {"build_context": "https://github.com/a/b#refs/heads/main", "dockerfile_path": "Dockerfile"}
    assert st["done"] and st["status"] == "success" and st["image"].endswith("build-41")
    assert logged_in.count("GET", "/v1/fleet/apps/9/builds/41/logs/") == 3


def test_wait_build_timeout_returns_not_done(logged_in):
    logged_in.build_polls = ["building"]
    with Client() as c:
        st = ops.wait_build(c, "blog", 41, timeout_s=0, **NOSLEEP)
    assert st["done"] is False and st["status"] == "building"


def test_wait_healthy_returns_url(logged_in):
    with Client() as c:
        h = ops.wait_healthy(c, "blog", timeout_s=60, **NOSLEEP)
    assert h["healthy"] and h["ready"] == 1 and h["url"] == "https://blog.binihost.com"


def test_ship_existing_app_builds_deploys_waits(logged_in):
    steps = []
    with Client() as c:
        r = ops.ship(c, "blog", "https://github.com/a/b", port=3000, on_step=steps.append, **NOSLEEP)
    assert r["ok"] and r["stage"] == "running" and r["url"] == "https://blog.binihost.com"
    assert logged_in.count("POST", "/v1/fleet/apps/9/deploy/") == 1
    assert ("PATCH", "/v1/fleet/apps/9/", {"port": 3000}) in logged_in.calls
    assert "rehosting" in steps[0]


def test_ship_build_failure_stops_before_deploy(logged_in):
    logged_in.build_polls = ["failed"]
    with Client() as c:
        r = ops.ship(c, "blog", "https://github.com/a/b", **NOSLEEP)
    assert not r["ok"] and r["stage"] == "build" and r["log_tail"][-1] == "failed"
    assert logged_in.count("POST", "/v1/fleet/apps/9/deploy/") == 0


def test_ship_refuses_compose_fleet(logged_in):
    with Client() as c, pytest.raises(ApiError, match="compose services"):
        ops.ship(c, "shop", "https://github.com/a/b", **NOSLEEP)
    assert logged_in.count("POST", "/v1/fleet/apps/7/build/") == 0


def test_cli_ship_prints_live_url(logged_in, monkeypatch):
    monkeypatch.setattr(ops.time, "sleep", lambda _s: None)
    r = runner.invoke(app, ["host", "fleet", "ship", "blog", "https://github.com/a/b"])
    assert r.exit_code == 0, r.output
    assert "Live: https://blog.binihost.com" in r.output


def test_cli_build_failed_exits_1_with_log(logged_in, monkeypatch):
    monkeypatch.setattr(ops.time, "sleep", lambda _s: None)
    logged_in.build_polls = ["failed"]
    r = runner.invoke(app, ["host", "fleet", "build", "blog", "https://github.com/a/b"])
    assert r.exit_code == 1 and "step 2" in r.output and "Build failed" in r.output


def test_ensign_push_dir_zips_without_dotfiles(logged_in, tmp_path):
    d = tmp_path / "dist"
    (d / "assets").mkdir(parents=True)
    (d / "index.html").write_text("<h1>hi</h1>")
    (d / "assets" / "a.js").write_text("1")
    (d / ".env").write_text("SECRET=1")
    with Client() as c:
        r = ops.ensign_push(c, "docs", d)
    assert r["version"] == 3 and r["live_url"] == "https://docs.binihost.com"
    raw = [b["multipart"] for m, p, b in logged_in.calls if p == "/v1/ensign/sites/5/deploy/"][0]
    blob = raw[raw.index(b"PK\x03\x04"):raw.rindex(b"PK\x05\x06") + 22]
    names = zipfile.ZipFile(io.BytesIO(blob)).namelist()
    assert sorted(names) == ["assets/a.js", "index.html"]


def test_ensign_push_needs_index_and_refuses_suspended(logged_in, tmp_path):
    (tmp_path / "x.txt").write_text("x")
    with Client() as c:
        with pytest.raises(ApiError, match="index.html"):
            ops.ensign_push(c, "docs", tmp_path)
        with pytest.raises(ApiError, match="suspended"):
            ops.ensign_push(c, "old", tmp_path)
    assert not [p for _m, p, _b in logged_in.calls if p.endswith("/deploy/")]


def test_mcp_tools_registered_and_errors_are_dicts(logged_in, tmp_path):
    import asyncio
    names = {t.name for t in asyncio.run(mcp_server.mcp.list_tools())}
    assert {"ship", "build", "wait_build", "wait_healthy", "configure", "push_site", "create_site",
            "list_sites"} <= names
    assert mcp_server.push_site("nope", str(tmp_path)) == {"error": "No site 'nope'. See: bini host ensign ls"}


def test_ensign_create_derives_slug(logged_in):
    with Client() as c:
        ops.ensign_create(c, "My Docs!")
    assert ("POST", "/v1/ensign/sites/", {"name": "My Docs!", "slug": "my-docs"}) in logged_in.calls


def test_guide_is_packaged_and_matches_repo_copy():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1] / "AGENTS.md"
    assert ops.guide() == root.read_text(encoding="utf-8")
    r = runner.invoke(app, ["guide"])
    assert r.exit_code == 0 and "ship(name, repo, port)" in r.output


def test_mcp_guide_tool_resource_and_prompts():
    import asyncio
    m = mcp_server.mcp
    assert "ship(" in mcp_server.guide()
    assert "bini://guide" in {str(x.uri) for x in asyncio.run(m.list_resources())}
    prompts = {p.name for p in asyncio.run(m.list_prompts())}
    assert {"host_repo", "rehost", "publish_site", "compose_stack"} <= prompts
    got = asyncio.run(m.get_prompt("host_repo", {"repo": "https://github.com/a/b", "port": "3000"}))
    text = got.messages[0].content.text
    assert "ship(" in text and "https://github.com/a/b" in text and "3000" in text


def test_failed_build_carries_fail_message(logged_in):
    logged_in.build_polls = ["failed"]
    with Client() as c:
        st = ops.build_status(c, "blog", 41)
    assert st["fail_reason"] == "oom" and "ran out of memory" in st["fail_message"]


def test_successful_build_skips_builds_list(logged_in):
    with Client() as c:
        st = ops.wait_build(c, "blog", 41, timeout_s=60, **NOSLEEP)
    assert "fail_message" not in st and logged_in.count("GET", "/v1/fleet/apps/9/builds/") == 0


def test_cli_build_status_prints_fail_message(logged_in):
    logged_in.build_polls = ["failed"]
    r = runner.invoke(app, ["host", "fleet", "build-status", "blog", "41"])
    assert r.exit_code != 0 and "Build failed: The build ran out of memory" in r.output


def test_cli_ship_prints_fail_message(logged_in):
    logged_in.build_polls = ["failed"]
    r = runner.invoke(app, ["host", "fleet", "ship", "blog", "https://github.com/a/b", "--timeout", "0"])
    assert r.exit_code != 0 and "ran out of memory" in r.output and "Stopped at build" in r.output
