"""ship --source (upload a folder, build on binihost) and ship --image (run a ready image)."""
import io
import tarfile

import pytest
from typer.testing import CliRunner

from bini_cli import mcp_server, ops
from bini_cli.api import ApiError, Client
from bini_cli.main import app

runner = CliRunner()
NOSLEEP = {"sleep": lambda _s: None}


def _src(tmp_path):
    d = tmp_path / "app"
    (d / ".git").mkdir(parents=True)
    (d / "node_modules" / "x").mkdir(parents=True)
    (d / "src").mkdir()
    (d / "Dockerfile").write_text("FROM nginx\n")
    (d / "src" / "main.py").write_text("print(1)\n")
    (d / ".git" / "HEAD").write_text("ref")
    (d / "node_modules" / "x" / "i.js").write_text("1")
    (d / ".env").write_text("SECRET=1")
    return d


def test_tar_source_skips_vcs_deps_and_env(tmp_path):
    data = ops._tar_source(_src(tmp_path))
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tf:
        names = sorted(m.name for m in tf.getmembers() if m.isfile())
    assert names == ["Dockerfile", "src/main.py"]


def test_ship_source_uploads_then_builds_deploys(logged_in, tmp_path):
    steps = []
    with Client() as c:
        r = ops.ship(c, "blog", source=_src(tmp_path), port=8080, on_step=steps.append, **NOSLEEP)
    assert r["ok"] and r["url"] == "https://blog.binihost.com"
    raw = [b["multipart"] for m, p, b in logged_in.calls if p == "/v1/fleet/apps/9/build-upload/"][0]
    assert b'name="dockerfile_path"' in raw and b"SECRET=1" not in raw
    assert logged_in.count("POST", "/v1/fleet/apps/9/build/") == 0
    assert logged_in.count("POST", "/v1/fleet/apps/9/deploy/") == 1
    assert any("Uploaded" in s for s in steps)


def test_build_source_needs_dockerfile_and_size(logged_in, tmp_path, monkeypatch):
    (tmp_path / "x.txt").write_text("x")
    with Client() as c:
        with pytest.raises(ApiError, match="No Dockerfile"):
            ops.build_source(c, "blog", tmp_path)
        with pytest.raises(ApiError, match="folder or a .tar.gz"):
            ops.build_source(c, "blog", tmp_path / "x.txt")
        monkeypatch.setattr(ops, "SOURCE_MAX_BYTES", 10)
        with pytest.raises(ApiError, match="limit is 100 MB"):
            ops.build_source(c, "blog", _src(tmp_path))
    assert not [p for _m, p, _b in logged_in.calls if p.endswith("/build-upload/")]


def test_ship_image_skips_build(logged_in):
    with Client() as c:
        r = ops.ship(c, "blog", image="ghcr.io/acme/web:1.2", **NOSLEEP)
    assert r["ok"] and r["image"] == "ghcr.io/acme/web:1.2"
    assert ("POST", "/v1/fleet/apps/9/deploy-image/", {"image": "ghcr.io/acme/web:1.2"}) in logged_in.calls
    assert not [p for _m, p, _b in logged_in.calls if "build" in p]


def test_ship_needs_exactly_one_code_source(logged_in, tmp_path):
    with Client() as c:
        with pytest.raises(ApiError, match="exactly one"):
            ops.ship(c, "blog", **NOSLEEP)
        with pytest.raises(ApiError, match="exactly one"):
            ops.ship(c, "blog", "https://github.com/a/b", image="nginx:1", **NOSLEEP)


def test_cli_ship_image_and_bad_image(logged_in, monkeypatch):
    monkeypatch.setattr(ops.time, "sleep", lambda _s: None)
    r = runner.invoke(app, ["host", "fleet", "ship", "blog", "--image", "nginx:1.27"])
    assert r.exit_code == 0, r.output
    assert "Live: https://blog.binihost.com" in r.output
    r = runner.invoke(app, ["host", "fleet", "ship", "blog", "--image", "bad image"])
    assert r.exit_code == 1 and "Invalid image" in r.output


def test_mcp_has_source_and_image_tools(logged_in):
    import asyncio
    names = {t.name for t in asyncio.run(mcp_server.mcp.list_tools())}
    assert {"build_source", "deploy_image", "ship"} <= names
    r = mcp_server.deploy_image("blog", "nginx:1.27")
    assert r["deployment_id"] == 77
