"""`bini mcp` — stdio MCP server with the same Fleet verbs as the CLI, on your own login."""
from __future__ import annotations

import logging
import os
import tempfile
from typing import Any, Callable

from mcp.server.fastmcp import FastMCP

from . import ops
from .api import ApiError, Client

mcp = FastMCP("bini", instructions=(
    "Manage the logged-in user's binihost.com Fleet apps (run `bini login` first). "
    "A fleet can be named by name or id. delete_fleet needs confirm=<exact fleet name>."))


def _call(fn: Callable, *a, **kw) -> Any:
    try:
        with Client() as c:
            return fn(c, *a, **kw)
    except ApiError as e:
        return {"error": str(e)}
    except OSError as e:
        return {"error": f"Can't reach binihost.com ({e.__class__.__name__})"}


def _with_text_file(fn: Callable, ref: str, text: str, suffix: str) -> Any:
    fd, path = tempfile.mkstemp(suffix=suffix)
    try:
        with os.fdopen(fd, "w") as f:
            f.write(text)
        return _call(fn, ref, path)
    finally:
        os.unlink(path)


@mcp.tool()
def quota() -> Any:
    """Your Fleet plan, its limits and current usage."""
    return _call(ops.quota)


@mcp.tool()
def list_fleets() -> Any:
    """List your fleets (id, name, status, url)."""
    return _call(lambda c: [{k: a.get(k) for k in ("id", "name", "slug", "status", "public_url")}
                            for a in ops.list_apps(c)])


@mcp.tool()
def show_fleet(app: str) -> Any:
    """Details of one fleet and its services. app = name or id."""
    return _call(ops.show, app)


@mcp.tool()
def create_fleet(name: str) -> Any:
    """Create an empty fleet."""
    return _call(ops.create, name)


@mcp.tool()
def import_compose(app: str, compose_yaml: str) -> Any:
    """Load services into a fleet from docker-compose YAML text."""
    return _with_text_file(ops.import_compose, app, compose_yaml, ".yml")


@mcp.tool()
def set_env(app: str, env_text: str) -> Any:
    """Set environment variables from KEY=VALUE lines. Redeploy to apply."""
    return _with_text_file(ops.set_env, app, env_text, ".env")


@mcp.tool()
def deploy(app: str) -> Any:
    """Deploy or redeploy a fleet."""
    return _call(ops.deploy, app)


@mcp.tool()
def scale(app: str, service: str, replicas: int) -> Any:
    """Set the replica count of one service in a fleet."""
    return _call(ops.scale, app, service, replicas)


@mcp.tool()
def resources(app: str, cpu: str | None = None, ram: str | None = None) -> Any:
    """Set fleet CPU (e.g. '500m') and/or RAM (e.g. '512Mi') limits."""
    return _call(ops.resources, app, cpu, ram)


@mcp.tool()
def start(app: str) -> Any:
    """Start a stopped fleet."""
    return _call(ops.lifecycle, "start", app)


@mcp.tool()
def stop(app: str) -> Any:
    """Stop a fleet."""
    return _call(ops.lifecycle, "stop", app)


@mcp.tool()
def restart(app: str) -> Any:
    """Restart a fleet."""
    return _call(ops.lifecycle, "restart", app)


@mcp.tool()
def logs(app: str, service: str | None = None, lines: int = 100) -> Any:
    """Recent log lines of a fleet service (max 2000)."""
    res = _call(ops.logs, app, service, tail=lines)
    return res if isinstance(res, dict) else {"lines": res}


@mcp.tool()
def delete_fleet(app: str, confirm: str) -> Any:
    """Delete a fleet permanently. confirm must be the exact fleet name."""
    return _call(ops.delete, app, confirm)


def main() -> None:
    mcp.run()


# FastMCP turns on INFO logging; keep per-request httpx lines out of the agent's stderr
logging.getLogger("httpx").setLevel(logging.WARNING)


if __name__ == "__main__":
    main()
