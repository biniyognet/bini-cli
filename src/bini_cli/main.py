"""bini — manage your binihost.com Fleet from the terminal."""
from __future__ import annotations

import json
import sys
from typing import Optional

import typer

from . import __version__, config, ops
from .api import ApiError, Client

app = typer.Typer(help="binihost.com Fleet from your terminal.", no_args_is_help=True,
                  add_completion=False, pretty_exceptions_enable=False)
fleet = typer.Typer(help="Create, deploy and manage your fleets.", no_args_is_help=True)
app.add_typer(fleet, name="fleet")

JSON_OPT = typer.Option(False, "--json", help="Print raw JSON.")


def _fail(msg: str) -> None:
    typer.secho(msg, fg=typer.colors.RED, err=True)
    raise typer.Exit(1)


def _client() -> Client:
    return Client()


def _out(data, as_json: bool = True) -> None:
    if as_json:
        typer.echo(json.dumps(data, indent=2, default=str))


def _run(fn, *a, **kw):
    try:
        with _client() as c:
            return fn(c, *a, **kw)
    except ApiError as e:
        _fail(str(e))
    except FileNotFoundError as e:
        _fail(f"File not found: {e.filename}")
    except OSError as e:  # network
        _fail(f"Can't reach binihost.com ({e.__class__.__name__}). Check your connection.")


def _lim(limit, unit="") -> str:
    return "∞" if limit in (None, "", -1) else f"{limit}{unit}"


def _fmt(used, limit, unit="") -> str:
    return f"{used if used is not None else 0}{unit} / {_lim(limit, unit)}"


# ── account ─────────────────────────────────────────────────────────────────
@app.command()
def login(email: Optional[str] = typer.Option(None, "--email", "-e"),
          api: Optional[str] = typer.Option(None, "--api", hidden=True)):
    """Log in with your binihost.com email and password."""
    email = email or typer.prompt("Email")
    password = typer.prompt("Password", hide_input=True)
    try:
        with Client(base_url=api) as c:
            user = c.login(email.strip(), password)
    except ApiError as e:
        _fail(str(e))
    except OSError as e:
        _fail(f"Can't reach binihost.com ({e.__class__.__name__}).")
    typer.secho(f"Logged in as {user.get('email') or email}", fg=typer.colors.GREEN)


@app.command()
def logout():
    """Log out and remove the saved token."""
    try:
        with _client() as c:
            c.logout()
    except ApiError:
        config.clear()
    typer.echo("Logged out.")


@app.command()
def whoami(as_json: bool = JSON_OPT):
    """Show who you are logged in as."""
    me = _run(lambda c: c.get("/v1/users/me/"))
    if as_json:
        return _out(me)
    name = " ".join(x for x in (me.get("first_name"), me.get("last_name")) if x)
    typer.echo(f"{me.get('email')}" + (f" ({name})" if name else ""))


@app.command()
def quota(as_json: bool = JSON_OPT):
    """Your plan, its limits and what you use now."""
    q = _run(ops.quota)
    if as_json:
        return _out(q)
    rows = [
        ("Plan", q["plan"]),
        ("Fleets", _fmt(q["fleets"]["used"], q["fleets"]["limit"])),
        ("Services", _fmt(q["services"]["used"], q["services"]["limit"])),
        ("CPU (requested)", _fmt(q["cpu_m"]["used"], q["cpu_m"]["limit"], "m")),
        ("RAM (requested)", _fmt(q["ram_mb"]["used"], q["ram_mb"]["limit"], " MB")),
        ("Replicas / service", _lim(q["replicas_per_service"]["limit"])),
        ("Disk", _lim(q["disk_gb"]["limit"], " GB")),
    ]
    if q["cpu_m"].get("live") is not None:
        pods = q["pods_per_fleet"].get("live_pods") or 0
        rows.append(("Live now", f"{q['cpu_m']['live']}m CPU · {q['ram_mb']['live']} MB RAM · {pods} pods"))
    ch = q["cpu_hours_month"]
    if ch.get("limit") is not None:
        rows.append(("CPU hours (month)", _fmt(ch.get("used"), ch.get("limit"))))
    if q.get("wallet") is not None:
        w = q["wallet"]
        bal = w.get("balance") if isinstance(w, dict) else w
        rows.append(("Wallet", f"₹{bal}"))
    width = max(len(k) for k, _ in rows)
    for k, v in rows:
        typer.echo(f"{k.ljust(width)}  {v}")


@app.command()
def version():
    """Print the version."""
    typer.echo(__version__)


@app.command()
def mcp():
    """Run the MCP server on stdio (for Claude Code, Antigravity and other MCP clients)."""
    from .mcp_server import main as mcp_main
    mcp_main()


# ── fleet ───────────────────────────────────────────────────────────────────
@fleet.command("ls")
def fleet_ls(as_json: bool = JSON_OPT):
    """List your fleets."""
    apps = _run(ops.list_apps)
    if as_json:
        return _out(apps)
    if not apps:
        typer.echo("No fleets yet. Create one: bini fleet create <name>")
        return
    typer.echo(f"{'ID':>6}  {'NAME':<28} {'STATUS':<12} SERVICES")
    for a in apps:
        n = a.get("service_count", len(a.get("services") or []))
        typer.echo(f"{a.get('id'):>6}  {str(a.get('name'))[:28]:<28} {str(a.get('status', ''))[:12]:<12} {n}")
    typer.echo("URLs: bini fleet show <name>")


@fleet.command("show")
def fleet_show(app_ref: str = typer.Argument(..., metavar="APP", help="Fleet name or id")):
    """Show a fleet and its services."""
    _out(_run(ops.show, app_ref))


@fleet.command("create")
def fleet_create(name: str):
    """Create an empty fleet."""
    a = _run(ops.create, name)
    ident = f" (id {a['id']})" if a.get("id") else ""
    typer.secho(f"Created fleet '{a.get('name', name)}'{ident}", fg=typer.colors.GREEN)
    typer.echo(f"Next: bini fleet import-compose {a.get('name', name)} docker-compose.yml")


@fleet.command("import-compose")
def fleet_import(app_ref: str = typer.Argument(..., metavar="APP"),
                 file: str = typer.Argument("docker-compose.yml", help="Compose file")):
    """Load services from a docker-compose file."""
    res = _run(ops.import_compose, app_ref, file)
    res = res if isinstance(res, dict) else {}
    created, updated = res.get("created") or [], res.get("updated") or []
    svcs = [s.get("name", "?") for s in res.get("services") or [] if isinstance(s, dict)]
    if created or updated:
        parts = [f"{k}: {', '.join(v)}" for k, v in (("new", created), ("updated", updated)) if v]
        typer.secho(f"Compose imported ({'; '.join(parts)})", fg=typer.colors.GREEN)
    elif svcs:
        typer.secho(f"Compose imported: {', '.join(svcs)}", fg=typer.colors.GREEN)
    else:
        typer.secho("Compose imported.", fg=typer.colors.GREEN)
    for w in (res.get("warnings") or []) if isinstance(res, dict) else []:
        typer.secho(f"note: {w}", fg=typer.colors.YELLOW)
    typer.echo(f"Next: bini fleet deploy {app_ref}")


@fleet.command("env")
def fleet_env(app_ref: str = typer.Argument(..., metavar="APP"),
              file: str = typer.Argument(".env", help="KEY=VALUE file")):
    """Set environment variables from a .env file (values are not printed)."""
    _run(ops.set_env, app_ref, file)
    typer.secho("Environment updated. Redeploy to apply: bini fleet deploy " + app_ref, fg=typer.colors.GREEN)


@fleet.command("deploy")
def fleet_deploy(app_ref: str = typer.Argument(..., metavar="APP")):
    """Deploy (or redeploy) a fleet."""
    res = _run(ops.deploy, app_ref)
    typer.secho("Deploy started.", fg=typer.colors.GREEN)
    url = res.get("public_url") or res.get("url") if isinstance(res, dict) else None
    if url:
        typer.echo(url)
    typer.echo(f"Watch: bini fleet logs {app_ref} <service>")


@fleet.command("scale")
def fleet_scale(app_ref: str = typer.Argument(..., metavar="APP"),
                service: str = typer.Argument(...), replicas: int = typer.Argument(...)):
    """Set the replica count of one service."""
    _run(ops.scale, app_ref, service, replicas)
    typer.secho(f"{service} → {replicas} replica(s)", fg=typer.colors.GREEN)


@fleet.command("resources")
def fleet_resources(app_ref: str = typer.Argument(..., metavar="APP"),
                    cpu: Optional[str] = typer.Option(None, "--cpu", help="e.g. 500m or 1"),
                    ram: Optional[str] = typer.Option(None, "--ram", help="e.g. 512Mi or 1Gi")):
    """Set CPU / RAM limits for a fleet."""
    _run(ops.resources, app_ref, cpu, ram)
    typer.secho("Resources updated.", fg=typer.colors.GREEN)


def _lifecycle(verb: str):
    def cmd(app_ref: str = typer.Argument(..., metavar="APP"),
            service: Optional[str] = typer.Argument(None)):
        _run(ops.lifecycle, verb, app_ref, service)
        typer.secho(f"{verb.capitalize()} sent.", fg=typer.colors.GREEN)
    cmd.__doc__ = f"{verb.capitalize()} a fleet."
    return cmd


for _verb in ("start", "stop", "restart"):
    fleet.command(_verb)(_lifecycle(_verb))


@fleet.command("logs")
def fleet_logs(app_ref: str = typer.Argument(..., metavar="APP"),
               service: Optional[str] = typer.Argument(None),
               n: int = typer.Option(100, "-n", "--lines", help="Lines of backlog (max 2000)"),
               follow: bool = typer.Option(False, "-f", "--follow", help="Keep streaming")):
    """Show recent logs of a service."""
    got = _run(ops.logs, app_ref, service, tail=n, follow=follow, on_line=typer.echo)
    if got is not None and not got:
        typer.echo("(no log lines)")


@fleet.command("rm")
def fleet_rm(app_ref: str = typer.Argument(..., metavar="APP"),
             confirm_name: Optional[str] = typer.Option(
                 None, "--confirm-name", help="Fleet name, to delete without a prompt")):
    """Delete a fleet. You must type its name."""
    if confirm_name is None:
        if not sys.stdin.isatty():
            _fail("Refusing to delete without confirmation: pass --confirm-name <fleet name>.")
        typer.secho(f"This deletes fleet '{app_ref}' and everything in it.", fg=typer.colors.YELLOW)
        confirm_name = typer.prompt("Type the fleet name to confirm")
    res = _run(ops.delete, app_ref, confirm_name)
    typer.secho(f"Deleted fleet '{res['deleted']}'.", fg=typer.colors.GREEN)


def run() -> None:
    app()


if __name__ == "__main__":
    run()
