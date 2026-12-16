"""0.4: custom domains, deploy/build history, billing, confirm-gated lifecycle in the MCP server."""
import asyncio

import pytest

from bini_cli import mcp_server, ops
from bini_cli.api import ApiError, Client

NEW_TOOLS = {"site_deployments", "site_domains", "add_site_domain", "verify_site_domain", "remove_site_domain",
             "fleet_deployments", "fleet_builds", "build_log", "fleet_domains", "verify_fleet_domain",
             "plans", "usage", "wallet"}


def test_version_is_0_4_0():
    import bini_cli
    assert bini_cli.__version__ == "0.4.0"


def test_new_tools_registered():
    names = {t.name for t in asyncio.run(mcp_server.mcp.list_tools())}
    assert NEW_TOOLS <= names
    assert not {n for n in names if "admin" in n or "cluster" in n or "infra" in n}


@pytest.mark.parametrize("verb", ["start", "stop", "restart"])
def test_lifecycle_previews_without_confirm(logged_in, verb):
    r = getattr(mcp_server, verb)("blog")
    assert r["confirmed"] is False and verb in r["would"]
    assert not [p for m, p, _ in logged_in.calls if m == "POST"]
    assert getattr(mcp_server, verb)("blog", confirm=True) == {"ok": True}
    assert logged_in.count("POST", f"/v1/fleet/apps/9/{verb}/") == 1


def test_scale_gate_service_and_whole_app(logged_in):
    assert mcp_server.scale("shop", 2, service="web")["confirmed"] is False
    assert not [c for c in logged_in.calls if c[0] in ("POST", "PATCH")]
    assert mcp_server.scale("shop", 2, service="web", confirm=True) == {"replicas": 2}
    assert ("PATCH", "/v1/fleet/apps/7/services/70/", {"replicas": 2}) in logged_in.calls
    mcp_server.scale("blog", 3, confirm=True)
    assert ("POST", "/v1/fleet/apps/9/scale/", {"replicas": 3}) in logged_in.calls
    assert mcp_server.scale("blog", -1, confirm=True) == {"error": "Replicas must be 0 or more."}


def test_site_domains_list_add_verify_remove(logged_in):
    got = mcp_server.site_domains("docs")
    assert got["cname_target"] == "docs.binihost.com" and got["limit"] == 1
    assert got["domains"][0]["domain"] == "www.example.com"

    assert mcp_server.add_site_domain("docs", "Shop.Example.com.")["confirmed"] is False
    added = mcp_server.add_site_domain("docs", "Shop.Example.com.", confirm=True)
    assert ("POST", "/v1/ensign/sites/5/domains/", {"domain": "shop.example.com"}) in logged_in.calls
    assert added["status"] == "pending" and "docs.binihost.com" in added["next"]

    v = mcp_server.verify_site_domain("docs", "www.example.com")
    assert v["status"] == "active" and logged_in.count("POST", "/v1/ensign/sites/5/domains/31/verify/") == 1

    assert mcp_server.remove_site_domain("docs", "31")["confirmed"] is False
    assert logged_in.count("DELETE", "/v1/ensign/sites/5/domains/31/") == 0
    assert mcp_server.remove_site_domain("docs", "31", confirm=True) == {"removed": "www.example.com", "site": "docs"}
    assert "nope" in mcp_server.verify_site_domain("docs", "nope.example.com")["error"]


def test_site_deployments_drop_internal_fields(logged_in):
    rows = mcp_server.site_deployments("docs", limit=1)
    assert rows == [{"id": 2, "version": 2, "status": "live", "deployed_at": "2026-12-15", "preview_url": None}]


def test_fleet_history_and_build_log(logged_in):
    assert mcp_server.fleet_deployments("blog")[0] == {"id": 60, "build": 41, "status": "success",
                                                       "deployed_at": "2026-12-16", "created_at": "2026-12-16"}
    b = mcp_server.fleet_builds("blog")[0]
    assert b["id"] == 41 and "build_log" not in b and "image_tag" not in b
    log = mcp_server.build_log("blog", 41, lines=2)
    assert log["build_id"] == 41 and len(log["log_tail"]) == 2


def test_fleet_domains_list_and_verify(logged_in):
    assert mcp_server.fleet_domains("blog")["domains"][0]["domain"] == "app.example.com"
    assert mcp_server.verify_fleet_domain("blog", "app.example.com")["status"] == "active"


def test_billing_tools_whitelist(logged_in):
    p = mcp_server.plans()
    assert [x["slug"] for x in p] == ["harbor"] and "aws_equivalent" not in p[0] and "id" not in p[0]
    w = mcp_server.wallet()
    assert w["balance"] == "120.00" and "id" not in w
    assert w["recent_transactions"] == [{"amount": "100.00", "type": "topup", "description": "Top-up",
                                         "created_at": "2026-12-01"}]
    assert mcp_server.usage()["limits"]["max_apps"] == 1


def test_resolve_domain_by_name_or_id():
    rows = [{"id": 1, "domain": "a.com"}]
    assert ops._resolve_domain(rows, "A.com.")["id"] == 1 and ops._resolve_domain(rows, "1")["domain"] == "a.com"
    with pytest.raises(ApiError):
        ops._resolve_domain(rows, "b.com")
