"""Fleet operations shared by the CLI and the MCP server. Every call runs on the user's own login."""
from __future__ import annotations

import json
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
