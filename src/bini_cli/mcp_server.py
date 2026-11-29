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
    "Host the logged-in user's apps on binihost.com (run `bini login` first). Call guide() for the full steps. "
    "App with a Dockerfile in a public git repo: quota → ship(name, repo, port) → url; rehost = ship again. "
    "Local folder or private code: ship(name, source=<path>, port). Ready image: ship(name, image=<ref>, port). "
    "Compose stack: create_fleet → import_compose → set_env → deploy → wait_healthy. "
    "Static build: create_site once, then push_site(site, 'dist'). Not healthy → logs(app). "
    "Never put secret values in chat; set_env takes them from the user's .env text. "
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
def configure(app: str, port: int | None = None, health_path: str | None = None) -> Any:
    """Set the port the app listens on and/or its health-check path (e.g. '/healthz')."""
    return _call(ops.configure, app, port, health_path)


@mcp.tool()
def ship(name: str, repo: str | None = None, port: int | None = None, branch: str | None = None,
         dockerfile: str = "Dockerfile", ram: str | None = None, health_path: str | None = None,
         timeout_s: int = 840, source: str | None = None, image: str | None = None) -> Any:
    """Host or rehost in one call: create the fleet if new, build its Dockerfile on binihost, deploy,
    wait until healthy. Code from exactly one of: repo (public git URL), source (local folder path,
    uploaded) or image (ready image, no build). Returns ok, stage, url, image, and log_tail on a build
    failure. Call it again with the same name to rehost after a change."""
    return _call(ops.ship, name, repo, port=port, branch=branch, dockerfile=dockerfile, ram=ram,
                 health_path=health_path, timeout_s=timeout_s, source=source, image=image)


@mcp.tool()
def build(app: str, repo: str, branch: str | None = None, dockerfile: str = "Dockerfile") -> Any:
    """Start a build of a public git repo's Dockerfile on binihost. Returns build_id at once;
    follow with wait_build, then deploy and wait_healthy."""
    return _call(ops.build, app, repo, branch, dockerfile)


@mcp.tool()
def build_source(app: str, source: str, dockerfile: str = "Dockerfile") -> Any:
    """Upload a local folder (or .tar.gz, ≤100 MB; .git, node_modules and .env are left out) and build
    its Dockerfile on binihost. Returns build_id at once; follow with wait_build, deploy, wait_healthy."""
    return _call(ops.build_source, app, source, dockerfile)


@mcp.tool()
def deploy_image(app: str, image: str) -> Any:
    """Run a ready image on a fleet without building (a public image, or one an earlier binihost build made). Follow with wait_healthy."""
    return _call(ops.deploy_image, app, image)


@mcp.tool()
def wait_build(app: str, build_id: int, timeout_s: int = 300) -> Any:
    """Wait for a build (status pending/building/success/failed, image, log_tail).
    done=false means still running: call again."""
    return _call(ops.wait_build, app, build_id, timeout_s=timeout_s)


@mcp.tool()
def wait_healthy(app: str, timeout_s: int = 240) -> Any:
    """Wait until a fleet is running with all replicas ready. Returns healthy, status, ready/replicas, url.
    If not healthy, read logs(app) to find out why."""
    return _call(ops.wait_healthy, app, timeout_s=timeout_s)


@mcp.tool()
def list_sites() -> Any:
    """List your static sites (Ensign)."""
    return _call(lambda c: [{k: s.get(k) for k in ("id", "name", "slug", "status", "live_url")}
                            for s in ops.list_all(c, ops.SITES)])


@mcp.tool()
def create_site(name: str, slug: str | None = None) -> Any:
    """Create an empty static site."""
    return _call(ops.ensign_create, name, slug)


@mcp.tool()
def push_site(site: str, path: str) -> Any:
    """Publish a static build: path = a local folder with index.html (e.g. dist/ after `npm run build`),
    a .zip/.tar.gz, or one .html file. Returns version and live_url."""
    return _call(ops.ensign_push, site, path)


@mcp.tool()
def delete_fleet(app: str, confirm: str) -> Any:
    """Delete a fleet permanently. confirm must be the exact fleet name."""
    return _call(ops.delete, app, confirm)


# ── guides: one tool (every client), one resource, step-by-step prompts ──────
@mcp.tool()
def guide() -> str:
    """How to host on binihost with these tools: which path to pick, the steps, and the rules.
    Read this first when you are unsure."""
    return ops.guide()


@mcp.resource("bini://guide", name="guide", description="Hosting guide for AI agents", mime_type="text/markdown")
def guide_resource() -> str:
    return ops.guide()


@mcp.prompt(title="Host a git repo on binihost")
def host_repo(repo: str, name: str = "", port: str = "") -> str:
    """Host (or rehost) an app that has a Dockerfile in a public git repo."""
    return (f"Host {repo} on binihost with the bini tools.\n"
            "1. quota(): check there is room for a fleet.\n"
            "2. Make sure the latest code is committed and pushed (binihost builds from git).\n"
            f"3. Find the port the app listens on (Dockerfile EXPOSE / PORT){'' if not port else f': use {port}'}.\n"
            f"4. ship(name={name or '<short app name>'!r}, repo={repo!r}, port=<port>).\n"
            "5. ok → give me the url. stage 'build' → read log_tail, fix, push, ship again. "
            "stage 'deploy' → logs(app), fix (port / env), ship again.\n"
            "Never print secret values. Call guide() if unsure.")


@mcp.prompt(title="Rehost after new commits")
def rehost(name: str) -> str:
    """Rebuild and redeploy an existing fleet from its repo."""
    return (f"Rehost fleet {name!r}: show_fleet({name!r}) to see it, push the latest commits, then call "
            f"ship({name!r}, <same repo>) and wait for ok. If it fails, read log_tail or logs({name!r}), fix, retry once, "
            "then tell me what is wrong.")


@mcp.prompt(title="Publish a static site")
def publish_site(site: str, build_dir: str = "dist") -> str:
    """Build a static front end and push it to an Ensign site."""
    return (f"Publish the static site {site!r}: list_sites(), and if it is missing create_site({site!r}). "
            f"Run the project's build (e.g. npm run build) so {build_dir}/index.html is fresh, then "
            f"push_site({site!r}, {build_dir!r}) and give me the live_url.")


@mcp.prompt(title="Deploy a docker-compose stack")
def compose_stack(name: str, compose_file: str = "docker-compose.yml") -> str:
    """Deploy several services from a compose file."""
    return (f"Deploy {compose_file} as fleet {name!r}: quota(); create_fleet({name!r}) if new; "
            f"import_compose({name!r}, <text of {compose_file}>); if there is a .env, set_env({name!r}, <its text>) "
            f"without echoing values; deploy({name!r}); wait_healthy({name!r}); give me the url. "
            "Images must already be pushed to a registry; compose 'build:' entries are not built.")


def main() -> None:
    mcp.run()


# FastMCP turns on INFO logging; keep per-request httpx lines out of the agent's stderr
logging.getLogger("httpx").setLevel(logging.WARNING)


if __name__ == "__main__":
    main()
