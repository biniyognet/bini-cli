import json

import httpx
import pytest

from bini_cli import config


@pytest.fixture(autouse=True)
def tmp_config(tmp_path, monkeypatch):
    monkeypatch.setenv("BINI_CONFIG_DIR", str(tmp_path / "bini"))
    monkeypatch.delenv("BINI_API_URL", raising=False)
    return tmp_path / "bini"


class FakeAPI:
    """Tiny in-memory binihost API. Records every request."""

    def __init__(self):
        self.calls: list[tuple[str, str, dict]] = []
        self.valid_access = {"acc-1"}
        self.apps = [{"id": 7, "name": "shop", "slug": "shop", "status": "running"},
                     {"id": 9, "name": "Blog", "slug": "blog", "status": "stopped"}]
        self.services = {7: [{"id": 70, "name": "web", "replicas": 1}]}
        self.app_limit_hit = False
        self.refresh_ok = True
        self.build_polls = ["pending", "building", "success"]  # status per logs call
        self.health_polls = [("deploying", 0, 1), ("running", 1, 1)]
        self.site_domains = {5: [{"id": 31, "domain": "www.example.com", "status": "pending",
                                  "created_at": "2026-12-16", "verified_at": None}]}
        self.sites = [{"id": 5, "name": "Docs", "slug": "docs", "status": "live",
                       "live_url": "https://docs.binihost.com"},
                      {"id": 6, "name": "Old", "slug": "old", "status": "suspended"}]

    def __call__(self, req: httpx.Request) -> httpx.Response:
        if req.url.host == "auth.test":
            return self.issuer(req)
        ctype = req.headers.get("content-type", "")
        if ctype.startswith("multipart/"):
            body = {"multipart": req.content}
        else:
            body = json.loads(req.content) if req.content else {}
        path, m = req.url.path, req.method
        self.calls.append((m, path, body))
        if path == "/v1/auth/token/":
            if body.get("password") != "pw":
                return httpx.Response(401, json={"detail": "No active account"})
            return httpx.Response(200, json={"success": True, "data": {
                "access": "acc-1", "refresh": "ref-1", "user": {"email": body["email"]}}})
        if path == "/v1/auth/token/refresh/":
            if not self.refresh_ok or body.get("refresh") != "ref-1":
                return httpx.Response(401, json={"detail": "Token is invalid"})
            self.valid_access = {"acc-2"}
            return httpx.Response(200, json={"access": "acc-2", "refresh": "ref-2"})
        token = req.headers.get("authorization", "").removeprefix("Bearer ")
        if token not in self.valid_access:
            return httpx.Response(401, json={"detail": "Given token not valid", "code": "token_not_valid"})
        if path == "/v1/users/me/":
            return httpx.Response(200, json={"success": True, "data": {"email": "t@example.com"}})
        if path == "/v1/billing/subscriptions/":
            return httpx.Response(200, json={"count": 1, "next": None, "results": [
                {"status": "active", "plan_detail": {"name": "Harbor", "service_type": "fleet"}}]})
        if path == "/v1/billing/usage/":
            return httpx.Response(200, json={"usage": {"app_count": 1, "service_count": 1,
                                                       "cpu_request_m": 250, "ram_request_mb": 256},
                                             "limits": {"max_apps": 1, "max_services": 3,
                                                        "max_cpu_m": 500, "max_ram_mb": 512},
                                             "wallet": {"balance": "0.00"}})
        if path == "/v1/fleet/apps/live-compute/":
            return httpx.Response(200, json={"cpu_m": 12, "ram_mb": 80, "pod_count": 1})
        if path == "/v1/fleet/apps/" and m == "GET":
            return httpx.Response(200, json={"count": len(self.apps), "next": None, "results": self.apps})
        if path == "/v1/fleet/apps/" and m == "POST":
            if self.app_limit_hit:
                return httpx.Response(403, json={"success": False, "error": {
                    "code": "PLAN_LIMIT_EXCEEDED",
                    "message": "App limit reached (1 app on your plan). Upgrade or add wallet balance for overage."}})
            return httpx.Response(201, json={"id": 11, "name": body["name"]})
        if path == "/v1/ensign/sites/" and m == "GET":
            return httpx.Response(200, json={"count": len(self.sites), "next": None, "results": self.sites})
        if path == "/v1/ensign/sites/" and m == "POST":
            return httpx.Response(201, json={"id": 12, "name": body["name"], "slug": body.get("slug", "new"),
                                             "status": "draft"})
        if path == "/v1/billing/plans/":
            return httpx.Response(200, json=[
                {"id": 1, "slug": "harbor", "name": "Harbor", "service_type": "fleet", "price_monthly": "0.00",
                 "aws_equivalent": "t3.micro", "sort_order": 1, "is_active": True},
                {"id": 2, "slug": "old", "name": "Old", "service_type": "fleet", "is_active": False}])
        if path == "/v1/billing/wallet/":
            return httpx.Response(200, json={"success": True, "data": {
                "id": 3, "balance": "120.00", "auto_reload": False, "auto_reload_amount": "0.00",
                "low_balance_alert_threshold": "50.00", "recent_transactions": [
                    {"id": 8, "amount": "100.00", "type": "topup", "description": "Top-up",
                     "razorpay_payment_id": "pay_X", "created_at": "2026-12-01"}]}})
        for st in self.sites:
            sb = f"/v1/ensign/sites/{st['id']}/"
            if path == sb + "deployments/":
                return httpx.Response(200, json=[{"id": 2, "version": 2, "source_hash": "abc", "status": "live",
                                                  "deployed_at": "2026-12-15", "preview_url": None},
                                                 {"id": 1, "version": 1, "source_hash": "def", "status": "old",
                                                  "deployed_at": "2026-12-14", "preview_url": None}])
            doms = self.site_domains.setdefault(st["id"], [])
            if path == sb + "domains/" and m == "GET":
                return httpx.Response(200, json={"domains": doms, "used": len(doms), "limit": 1,
                                                 "fleet_app_limit": 1, "extra_price_monthly": 10})
            if path == sb + "domains/" and m == "POST":
                d = {"id": 32, "domain": body["domain"], "status": "pending", "created_at": "2026-12-16",
                     "verified_at": None}
                doms.append(d)
                return httpx.Response(201, json=d)
            for d in doms:
                if path == f"{sb}domains/{d['id']}/verify/" and m == "POST":
                    return httpx.Response(200, json={**d, "status": "active", "verified_at": "2026-12-16"})
                if path == f"{sb}domains/{d['id']}/" and m == "DELETE":
                    doms.remove(d)
                    return httpx.Response(204)
            if path == f"/v1/ensign/sites/{st['id']}/deploy/" and m == "POST":
                return httpx.Response(201, json={"deployment_id": 1, "version": 3, "storage_bytes": 10,
                                                 "live_url": f"https://{st['slug']}.binihost.com",
                                                 "preview_url": None})
        for a in self.apps:
            base = f"/v1/fleet/apps/{a['id']}/"
            if path == base and m == "GET":
                return httpx.Response(200, json={**a, "public_url": f"https://{a['slug']}.binihost.com"})
            if path == base and m == "PATCH":
                return httpx.Response(200, json={**a, **body})
            if path == base + "build/" and m == "POST":
                return httpx.Response(201, json={"id": 41, "app": a["id"], "status": "pending"})
            if path == base + "builds/41/logs/":
                status = self.build_polls.pop(0) if len(self.build_polls) > 1 else self.build_polls[0]
                return httpx.Response(200, json={"logs": "step 1\nstep 2\n" + status, "status": status,
                                                 "image_tag": "ghcr.io/x/fleet-blog:build-41" if status == "success" else ""})
            if path == base + "health/":
                status, ready, want = self.health_polls.pop(0) if len(self.health_polls) > 1 else self.health_polls[0]
                return httpx.Response(200, json={"status": status, "ready_replicas": ready, "replicas": want})
            if path == base and m == "DELETE":
                return httpx.Response(204)
            if path == base + "deployments/":
                return httpx.Response(200, json=[{"id": 60, "app": a["id"], "build": 41, "status": "success",
                                                  "deployed_at": "2026-12-16", "created_at": "2026-12-16"}])
            if path == base + "builds/":
                last = self.build_polls[-1]
                fail = {"fail_reason": "oom", "fail_message": "The build ran out of memory (builder limit 6Gi)."} \
                    if last == "failed" else {"fail_reason": "", "fail_message": ""}
                return httpx.Response(200, json=[{"id": 41, "app": a["id"], "status": last, **fail,
                                                  "build_log": "x" * 5000, "image_tag": "ghcr.io/internal/x:41",
                                                  "started_at": "s", "finished_at": "f", "dockerfile_path": "Dockerfile",
                                                  "build_context": "https://github.com/a/b", "created_at": "c"}])
            if path == base + "domains/":
                return httpx.Response(200, json=[{"id": 90, "domain": "app.example.com", "status": "pending",
                                                  "created_at": "c", "verified_at": None}])
            if path == base + "domains/90/verify/" and m == "POST":
                return httpx.Response(200, json={"id": 90, "domain": "app.example.com", "status": "active",
                                                 "created_at": "c", "verified_at": "v"})
            if path == base + "services/":
                return httpx.Response(200, json=self.services.get(a["id"], []))
            if path.startswith(base + "services/") and m == "PATCH":
                if body.get("replicas", 0) > 4:
                    return httpx.Response(400, json={"error": "Resource limit exceeds account budget (512 MB). Upgrade your plan."})
                return httpx.Response(200, json={"replicas": body["replicas"]})
            if path.startswith(base) and m == "POST":
                return httpx.Response(200, json={"success": True, "data": {"ok": True}})
        return httpx.Response(404, json={"detail": "Not found."})

    def issuer(self, req: httpx.Request) -> httpx.Response:
        """biniyog SSO (api.biniyog.net stand-in): OIDC token + refresh. Its JWT works on binihost."""
        from urllib.parse import parse_qs
        path = req.url.path
        if path == "/v1/auth/oidc/token/":
            form = {k: v[0] for k, v in parse_qs(req.content.decode()).items()}
            self.calls.append(("POST", "sso:token", form))
            if form.get("code") != "code-1" or form.get("client_id") != "bini-cli" or not form.get("code_verifier"):
                return httpx.Response(400, json={"error": "invalid_grant"})
            self.valid_access.add("sso-acc-1")
            return httpx.Response(200, json={"access_token": "sso-acc-1", "refresh_token": "sso-ref-1",
                                             "token_type": "Bearer", "expires_in": 86400})
        if path == "/v1/auth/refresh/":
            body = json.loads(req.content)
            self.calls.append(("POST", "sso:refresh", body))
            if body.get("refresh") != "sso-ref-1":
                return httpx.Response(401, json={"detail": "Token is invalid"})
            self.valid_access = {"sso-acc-2"}
            return httpx.Response(200, json={"access": "sso-acc-2", "refresh": "sso-ref-2"})
        return httpx.Response(404, json={"detail": "Not found."})

    def count(self, method, path):
        return sum(1 for m, p, _ in self.calls if m == method and p == path)


@pytest.fixture
def api(monkeypatch):
    fake = FakeAPI()
    transport = httpx.MockTransport(fake)
    from bini_cli import api as api_mod
    orig_init = api_mod.Client.__init__

    def init(self, transport_=None, base_url=None):
        orig_init(self, transport=transport, base_url=base_url or "https://api.test")
    monkeypatch.setattr(api_mod.Client, "__init__", init)
    return fake


@pytest.fixture
def logged_in(api):
    config.save({"api": "https://api.test", "email": "t@example.com", "access": "acc-1", "refresh": "ref-1"})
    return api
