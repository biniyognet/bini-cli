"""Fleet operations shared by the CLI and the MCP server. Every call runs on the user's own login."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlencode

from .api import ApiError, Client

APPS = "/v1/fleet/apps/"


# ── lookup ──────────────────────────────────────────────────────────────────
def list_apps(c: Client) -> list[dict]:
    return list_all(c, APPS)


def list_all(c: Client, path: str) -> list[dict]:
    """Every row of a list route, plain list or DRF pages."""
    out: list[dict] = []
    page = 1
    while True:
        body = c.get(path, params={"page": page})
        if isinstance(body, list):
            return body
        out.extend(body.get("results") or [])
        if not body.get("next"):
            return out
        page += 1


def resolve_app(c: Client, ref: str | int) -> dict:
    """App by id, name or slug (case-insensitive)."""
    ref_s = str(ref).strip()
    apps = list_apps(c)
    if ref_s.isdigit():
        for a in apps:
            if str(a.get("id")) == ref_s:
                return a
    low = ref_s.lower()
    hits = [a for a in apps if str(a.get("name", "")).lower() == low or str(a.get("slug", "")).lower() == low]
    if len(hits) == 1:
        return hits[0]
    if len(hits) > 1:
        ids = ", ".join(str(a["id"]) for a in hits)
        raise ApiError(f"More than one fleet is called '{ref_s}' (ids {ids}); use the id.")
    raise ApiError(f"No fleet named '{ref_s}'. See: bini fleet ls")


def services(c: Client, app_id: int) -> list[dict]:
    body = c.get(f"{APPS}{app_id}/services/")
    if isinstance(body, dict):
        body = body.get("results", body.get("services", []))
    return body or []


def resolve_service(c: Client, app_id: int, name: str) -> dict:
    svcs = services(c, app_id)
    for s in svcs:
        if s.get("name") == name or str(s.get("id")) == str(name):
            return s
    names = ", ".join(s.get("name", "?") for s in svcs) or "none"
    raise ApiError(f"No service '{name}' in this fleet (services: {names})")


# ── quota ───────────────────────────────────────────────────────────────────
def quota(c: Client) -> dict:
    u = c.get("/v1/billing/usage/")
    usage, limits = u.get("usage", {}), u.get("limits", {})
    try:
        live = c.get(f"{APPS}live-compute/")
    except ApiError:
        live = {}
    max_pods = limits.get("max_pods_per_fleet")
    return {
        "plan": c.plan_name() or "No Fleet plan",
        "fleets": {"used": usage.get("app_count", 0), "limit": limits.get("max_apps")},
        "services": {"used": usage.get("service_count", 0), "limit": limits.get("max_services")},
        "cpu_m": {"used": usage.get("cpu_request_m", 0), "limit": limits.get("max_cpu_m"),
                  "live": live.get("cpu_m")},
        "ram_mb": {"used": usage.get("ram_request_mb", 0), "limit": limits.get("max_ram_mb"),
                   "live": live.get("ram_mb")},
        "replicas_per_service": {"limit": limits.get("max_replicas")},
        "pods_per_fleet": {"limit": max_pods, "live_pods": live.get("pod_count")},
        "disk_gb": {"limit": limits.get("max_pvc_storage_gb")},
        "cpu_hours_month": {"used": usage.get("cpu_hr_used_mo"), "limit": usage.get("cpu_hr_quota_mo")},
        "wallet": u.get("wallet"),
    }


# ── fleet verbs ─────────────────────────────────────────────────────────────
def show(c: Client, ref: str) -> dict:
    a = resolve_app(c, ref)
    detail = c.get(f"{APPS}{a['id']}/")
    svcs = services(c, a["id"])
    keep = ("id", "name", "service_type", "image", "replicas", "cpu_limit", "memory_limit",
            "status", "public_url", "port")
    detail["services"] = [{k: s.get(k) for k in keep} for s in svcs]
    detail.pop("env_vars", None)  # never echo secrets
    return detail


def create(c: Client, name: str) -> dict:
    res = c.post(APPS, json={"name": name})
    if not (isinstance(res, dict) and res.get("id")):  # create answer may omit the id
        try:
            res = resolve_app(c, name)
        except ApiError:
            res = res if isinstance(res, dict) else {}
    return res


def import_compose(c: Client, ref: str, path: str | Path) -> dict:
    a = resolve_app(c, ref)
    text = Path(path).read_text()
    return c.post(f"{APPS}{a['id']}/import-compose/", json={"compose_yaml": text})


def set_env(c: Client, ref: str, path: str | Path) -> dict:
    a = resolve_app(c, ref)
    text = Path(path).read_text()
    res = c.post(f"{APPS}{a['id']}/env-file/", json={"env_text": text})
    if isinstance(res, dict):  # don't echo values back
        res = {k: v for k, v in res.items() if k not in ("env_text", "env_vars", "values")}
    return res


def deploy(c: Client, ref: str) -> dict:
    a = resolve_app(c, ref)
    if services(c, a["id"]):
        return c.post(f"{APPS}{a['id']}/deploy-formation/")
    return c.post(f"{APPS}{a['id']}/deploy/")


def scale(c: Client, ref: str, service: str, replicas: int) -> dict:
    if replicas < 0:
        raise ApiError("Replicas must be 0 or more.")
    a = resolve_app(c, ref)
    s = resolve_service(c, a["id"], service)
    return c.patch(f"{APPS}{a['id']}/services/{s['id']}/", json={"replicas": replicas})


def resources(c: Client, ref: str, cpu: str | None, ram: str | None) -> dict:
    if not cpu and not ram:
        raise ApiError("Give --cpu (e.g. 500m) and/or --ram (e.g. 512Mi).")
    a = resolve_app(c, ref)
    body: dict[str, Any] = {"auto": False}
    if cpu:
        body["cpu_limit"] = cpu
    if ram:
        body["memory_limit"] = ram
    return c.post(f"{APPS}{a['id']}/resources/", json=body)


def lifecycle(c: Client, verb: str, ref: str, service: str | None = None) -> dict:
    if verb not in ("start", "stop", "restart"):
        raise ApiError(f"Unknown action {verb}")
    if service:
        raise ApiError(f"{verb} works on the whole fleet for now; drop the service name.")
    a = resolve_app(c, ref)
    return c.post(f"{APPS}{a['id']}/{verb}/")


def delete(c: Client, ref: str, confirm_name: str) -> dict:
    """Delete a fleet. confirm_name must equal the fleet's name exactly."""
    a = resolve_app(c, ref)
    if confirm_name != a.get("name"):
        raise ApiError(f"Not deleted: confirmation must be the fleet name '{a.get('name')}'.")
    c.delete(f"{APPS}{a['id']}/")
    return {"deleted": a.get("name"), "id": a.get("id")}


# ── build from git · wait · configure ───────────────────────────────────────
BUILD_DONE = ("success", "failed")


def configure(c: Client, ref: str, port: int | None = None, health_path: str | None = None) -> dict:
    """Port the app listens on and the path the health check calls."""
    body: dict[str, Any] = {}
    if port is not None:
        if not 1 <= int(port) <= 65535:
            raise ApiError("Port must be 1–65535.")
        body["port"] = int(port)
    if health_path is not None:
        body["health_check_path"] = health_path if health_path.startswith("/") else "/" + health_path
    if not body:
        raise ApiError("Give a port and/or a health path.")
    a = resolve_app(c, ref)
    res = c.patch(f"{APPS}{a['id']}/", json=body)
    return {k: (res or {}).get(k, v) for k, v in body.items()}


def git_context(repo: str, branch: str | None = None) -> str:
    repo = repo.strip()
    if not repo.startswith(("https://", "http://")):
        raise ApiError("Give the repo as an https:// git URL (public repos only for now).")
    if "#" in repo:
        return repo
    return f"{repo}#refs/heads/{branch}" if branch else repo


def build(c: Client, ref: str, repo: str, branch: str | None = None, dockerfile: str = "Dockerfile") -> dict:
    """Start an in-cluster build of the repo's Dockerfile. Returns at once with the build id."""
    a = resolve_app(c, ref)
    b = c.post(f"{APPS}{a['id']}/build/", json={"build_context": git_context(repo, branch),
                                                 "dockerfile_path": dockerfile or "Dockerfile"})
    return {"build_id": b.get("id"), "status": b.get("status"), "app": a.get("name")}


def build_status(c: Client, ref: str, build_id: int, log_lines: int = 40) -> dict:
    a = resolve_app(c, ref)
    r = c.get(f"{APPS}{a['id']}/builds/{int(build_id)}/logs/")
    lines = str(r.get("logs") or "").splitlines()
    out = {"build_id": int(build_id), "status": r.get("status"), "image": r.get("image_tag") or None,
           "log_tail": lines[-max(1, log_lines):]}
    if out["status"] == "failed":
        out.update(_fail_info(c, a["id"], int(build_id)))
    return out


def _fail_info(c: Client, app_id: int, build_id: int) -> dict:
    """Why a build failed: fail_reason code + a one-line fail_message, read from the builds list."""
    try:
        row = next((b for b in _rows(c.get(f"{APPS}{app_id}/builds/")) if b.get("id") == build_id), None)
    except ApiError:
        row = None
    if not row:
        return {}
    return {k: row[k] for k in ("fail_reason", "fail_message") if row.get(k)}


def wait_build(c: Client, ref: str, build_id: int, timeout_s: float = 300, poll_s: float = 5,
               sleep: Callable[[float], None] = time.sleep) -> dict:
    """Poll a build until it finishes or timeout_s passes (then done=False: call again)."""
    end = time.monotonic() + max(0, timeout_s)
    while True:
        st = build_status(c, ref, build_id)
        st["done"] = st["status"] in BUILD_DONE
        if st["done"] or time.monotonic() >= end:
            return st
        sleep(poll_s)


def health(c: Client, ref: str) -> dict:
    a = resolve_app(c, ref)
    h = c.get(f"{APPS}{a['id']}/health/")
    ready, want = h.get("ready_replicas") or 0, h.get("replicas") or 0
    out = {"app": a.get("name"), "status": h.get("status"), "ready": ready, "replicas": want,
           "healthy": h.get("status") == "running" and ready >= 1 and ready >= want,
           "url": a.get("public_url")}
    if out["healthy"] and not out["url"]:
        out["url"] = c.get(f"{APPS}{a['id']}/").get("public_url")
    return out


def wait_healthy(c: Client, ref: str, timeout_s: float = 240, poll_s: float = 5,
                 sleep: Callable[[float], None] = time.sleep) -> dict:
    """Poll until the app is running with every replica ready, it failed, or timeout_s passes."""
    end = time.monotonic() + max(0, timeout_s)
    while True:
        h = health(c, ref)
        h["done"] = h["healthy"] or h["status"] == "failed"
        if h["done"] or time.monotonic() >= end:
            return h
        sleep(poll_s)


def ship(c: Client, name: str, repo: str, port: int | None = None, branch: str | None = None,
         dockerfile: str = "Dockerfile", ram: str | None = None, health_path: str | None = None,
         timeout_s: float = 900, sleep: Callable[[float], None] = time.sleep,
         on_step: Callable[[str], None] | None = None) -> dict:
    """Host or rehost a repo in one go: (create) → configure → build → deploy → wait healthy."""
    step = on_step or (lambda _s: None)
    end = time.monotonic() + timeout_s
    try:
        a = resolve_app(c, name)
        step(f"Fleet '{a['name']}' found — rehosting")
    except ApiError:
        a = create(c, name)
        step(f"Created fleet '{a.get('name', name)}'")
    ref = str(a.get("id") or name)
    if a.get("id") and services(c, a["id"]):
        raise ApiError(f"'{a.get('name')}' runs compose services; git builds are for single-app fleets. "
                       "Redeploy it with: bini host fleet deploy " + str(a.get("name")))
    if port is not None or health_path is not None:
        configure(c, ref, port, health_path)
    if ram:
        resources(c, ref, None, ram)
    b = build(c, ref, repo, branch, dockerfile)
    step(f"Build {b['build_id']} started")
    st = wait_build(c, ref, b["build_id"], timeout_s=max(0, end - time.monotonic()), sleep=sleep)
    if st["status"] != "success":
        return {"ok": False, "stage": "build", **st}
    step("Build done — deploying")
    deploy(c, ref)
    h = wait_healthy(c, ref, timeout_s=max(30, end - time.monotonic()), sleep=sleep)
    return {"ok": bool(h["healthy"]), "stage": "running" if h["healthy"] else "deploy",
            "build_id": b["build_id"], "image": st.get("image"), **h}


# ── ensign (static sites) ───────────────────────────────────────────────────
SITES = "/v1/ensign/sites/"


def resolve_site(c: Client, ref: str | int) -> dict:
    ref_s = str(ref).strip().lower()
    for s in list_all(c, SITES):
        if ref_s in (str(s.get("id")), str(s.get("slug", "")).lower(), str(s.get("name", "")).lower()):
            return s
    raise ApiError(f"No site '{ref}'. See: bini host ensign ls")


def ensign_create(c: Client, name: str, slug: str | None = None) -> dict:
    import re
    slug = slug or re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", name.lower())).strip("-")[:63]
    s = c.post(SITES, json={"name": name, "slug": slug})
    return {k: s.get(k) for k in ("id", "name", "slug", "status", "live_url")}


def _zip_dir(src: Path, dest: Path) -> int:
    import zipfile
    n = 0
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in sorted(src.rglob("*")):
            if f.is_file() and not any(p.startswith(".") for p in f.relative_to(src).parts):
                zf.write(f, f.relative_to(src).as_posix())
                n += 1
    return n


def ensign_push(c: Client, ref: str, path: str | Path) -> dict:
    """Upload a built folder (zipped here), a .zip/.tar.gz or one .html file, and make it live."""
    import tempfile
    src = Path(path).expanduser()
    if not src.exists():
        raise FileNotFoundError(2, "No such file", str(src))
    s = resolve_site(c, ref)
    if s.get("status") == "suspended":
        raise ApiError(f"Site '{s.get('slug')}' is suspended. Contact support@binihost.com.")
    tmp = None
    try:
        if src.is_dir():
            if not (src / "index.html").exists():
                raise ApiError(f"No index.html in {src}. Build first, then push the output folder (dist/).")
            fd, tmp_name = tempfile.mkstemp(suffix=".zip")
            os.close(fd)
            tmp = Path(tmp_name)
            if not _zip_dir(src, tmp):
                raise ApiError(f"{src} has no files.")
            upload, fname = tmp, "site.zip"
        else:
            upload, fname = src, src.name
        data = upload.read_bytes()  # bytes, not a handle: a 401 refresh re-sends the body
        r = c.post(f"{SITES}{s['id']}/deploy/", files={"file": (fname, data)}, timeout=300)
    finally:
        if tmp:
            tmp.unlink(missing_ok=True)
    return {k: r.get(k) for k in ("version", "live_url", "preview_url", "storage_bytes", "storage_warning")
            if r.get(k) is not None}


def site_deployments(c: Client, ref: str, limit: int = 20) -> list[dict]:
    s = resolve_site(c, ref)
    rows = _rows(c.get(f"{SITES}{s['id']}/deployments/"))
    keep = ("id", "version", "status", "deployed_at", "preview_url")
    return [{k: r.get(k) for k in keep} for r in rows[:max(1, limit)]]


def _domain_row(d: dict) -> dict:
    return {k: d.get(k) for k in ("id", "domain", "status", "created_at", "verified_at")}


def _cname_target(s: dict) -> str:
    from urllib.parse import urlparse
    host = urlparse(str(s.get("live_url") or "")).hostname
    return host or f"{s.get('slug')}.binihost.com"


def site_domains(c: Client, ref: str) -> dict:
    s = resolve_site(c, ref)
    body = c.get(f"{SITES}{s['id']}/domains/")
    rows = body.get("domains", []) if isinstance(body, dict) else body
    out = {"site": s.get("slug"), "cname_target": _cname_target(s), "domains": [_domain_row(d) for d in rows or []]}
    if isinstance(body, dict) and "limit" in body:
        out["used"], out["limit"] = body.get("used"), body.get("limit")
    return out


def _resolve_domain(rows: list[dict], domain: str, where: str = "here") -> dict:
    want = str(domain).strip().lower().rstrip(".")
    for d in rows:
        if want in (str(d.get("id")), str(d.get("domain", "")).lower()):
            return d
    raise ApiError(f"No custom domain '{domain}' on {where}. List them first.")


def site_domain_add(c: Client, ref: str, domain: str) -> dict:
    s = resolve_site(c, ref)
    d = c.post(f"{SITES}{s['id']}/domains/", json={"domain": domain.strip().lower().rstrip(".")})
    return {**_domain_row(d), "next": f"Add a DNS CNAME record {d.get('domain', domain)} → {_cname_target(s)}, "
                                       "then verify it."}


def site_domain_verify(c: Client, ref: str, domain: str) -> dict:
    s = resolve_site(c, ref)
    d = _resolve_domain(site_domains(c, str(s["id"]))["domains"], domain, f"site '{s.get('slug')}'")
    res = c.post(f"{SITES}{s['id']}/domains/{d['id']}/verify/")
    return _domain_row(res) if isinstance(res, dict) and res.get("domain") else {**_domain_row(d), **(res or {})}


def site_domain_remove(c: Client, ref: str, domain: str) -> dict:
    s = resolve_site(c, ref)
    d = _resolve_domain(site_domains(c, str(s["id"]))["domains"], domain, f"site '{s.get('slug')}'")
    c.delete(f"{SITES}{s['id']}/domains/{d['id']}/")
    return {"removed": d.get("domain"), "site": s.get("slug")}


# ── fleet history · domains · whole-fleet scale ─────────────────────────────
def _rows(body: Any) -> list[dict]:
    if isinstance(body, dict):
        body = body.get("results", body.get("domains", []))
    return body or []


def fleet_deployments(c: Client, ref: str, limit: int = 20) -> list[dict]:
    a = resolve_app(c, ref)
    keep = ("id", "build", "status", "deployed_at", "created_at")
    return [{k: r.get(k) for k in keep} for r in _rows(c.get(f"{APPS}{a['id']}/deployments/"))[:max(1, limit)]]


def fleet_builds(c: Client, ref: str, limit: int = 20) -> list[dict]:
    a = resolve_app(c, ref)
    keep = ("id", "status", "fail_reason", "started_at", "finished_at", "dockerfile_path", "build_context",
            "created_at")
    return [{k: r.get(k) for k in keep} for r in _rows(c.get(f"{APPS}{a['id']}/builds/"))[:max(1, limit)]]


def fleet_domains(c: Client, ref: str) -> dict:
    a = resolve_app(c, ref)
    return {"app": a.get("name"), "domains": [_domain_row(d) for d in _rows(c.get(f"{APPS}{a['id']}/domains/"))]}


def fleet_domain_verify(c: Client, ref: str, domain: str) -> dict:
    a = resolve_app(c, ref)
    d = _resolve_domain(fleet_domains(c, str(a["id"]))["domains"], domain, f"fleet '{a.get('name')}'")
    res = c.post(f"{APPS}{a['id']}/domains/{d['id']}/verify/")
    return _domain_row(res) if isinstance(res, dict) and res.get("domain") else {**_domain_row(d), **(res or {})}


def scale_app(c: Client, ref: str, replicas: int) -> dict:
    """Replica count of a single-app fleet (compose fleets scale per service)."""
    if replicas < 0:
        raise ApiError("Replicas must be 0 or more.")
    a = resolve_app(c, ref)
    return c.post(f"{APPS}{a['id']}/scale/", json={"replicas": int(replicas)})


# ── billing ─────────────────────────────────────────────────────────────────
def plans(c: Client) -> list[dict]:
    keep = ("slug", "name", "service_type", "description", "price_monthly", "is_free_tier", "limits",
            "overage_rates", "features")
    return [{k: p[k] for k in keep if k in p} for p in _rows(c.get("/v1/billing/plans/")) if p.get("is_active", True)]


def usage(c: Client) -> dict:
    return c.get("/v1/billing/usage/")


def wallet(c: Client) -> dict:
    w = c.get("/v1/billing/wallet/") or {}
    out = {k: w.get(k) for k in ("balance", "auto_reload", "auto_reload_amount", "low_balance_alert_threshold")}
    out["recent_transactions"] = [{k: t.get(k) for k in ("amount", "type", "description", "created_at")}
                                  for t in w.get("recent_transactions") or []]
    return out


# ── agent guide ─────────────────────────────────────────────────────────────
def guide() -> str:
    """The hosting guide for AI agents (same text as AGENTS.md in the repo)."""
    from importlib.resources import files
    return files("bini_cli").joinpath("AGENTS.md").read_text(encoding="utf-8")


# ── logs (websocket) ────────────────────────────────────────────────────────
def _ws_url(c: Client, app_id: int, service: str | None, tail: int, token: str) -> str:
    base = c.base_url.replace("https://", "wss://", 1).replace("http://", "ws://", 1)
    q = {"token": token, "tail": tail}
    if service:
        q["service"] = service
    return f"{base}{APPS}{app_id}/logs/stream/?{urlencode(q)}"


def logs(c: Client, ref: str, service: str | None, tail: int = 100, follow: bool = False,
         on_line: Callable[[str], None] | None = None, idle_s: float = 2.0, max_s: float = 20.0,
         connect: Callable | None = None) -> list[str]:
    """Last `tail` lines. Without follow it stops once the backlog goes quiet (idle_s) or max_s passes."""
    from websockets.exceptions import ConnectionClosed
    from websockets.sync.client import connect as ws_connect

    connect = connect or ws_connect
    a = resolve_app(c, ref)
    url = _ws_url(c, a["id"], service, max(1, min(tail, 2000)), c.access_token())
    lines: list[str] = []
    start = time.monotonic()
    with connect(url, open_timeout=15) as ws:
        while True:
            # first line may take a few seconds (pod lookup); after that, stop when the backlog goes quiet
            wait = idle_s if lines else max(idle_s, 8.0)
            timeout = None if follow else max(0.1, min(wait, max_s - (time.monotonic() - start)))
            try:
                raw = ws.recv(timeout=timeout)
            except (TimeoutError, ConnectionClosed):
                break
            try:
                msg = json.loads(raw)
            except ValueError:
                continue
            t = msg.get("type")
            if t == "error":
                raise ApiError(msg.get("message") or "Log stream error")
            if t == "log":
                line = str(msg.get("data", "")).rstrip("\n")
                lines.append(line)
                if on_line:
                    on_line(line)
            if not follow and time.monotonic() - start >= max_s:
                break
    return lines
