# bini — binihost.com Fleet from your terminal

Create, deploy and run your Fleet apps on [binihost.com](https://binihost.com) from the command line,
or let an AI coding agent do it for you through MCP. Everything runs on **your own login** and inside
**your plan's limits**.

## Install

```bash
pip install "git+https://github.com/biniyognet/bini-cli.git"
# or: pipx install "git+https://github.com/biniyognet/bini-cli.git"
bini --help
```

Python 3.10+.

## Log in

```bash
bini login            # email + password of your binihost.com account
bini whoami
bini logout
```

Signed up with Google? Set a password first with **Forgot password** on binihost.com.
Your token is kept in `~/.config/bini/credentials` (readable only by you) and renews itself.

## Your plan

```bash
bini quota
```

Shows your plan, its limits (fleets, services, CPU, RAM, replicas, disk) and what you use now.

## Fleets

A fleet can be named by its **name or id**.

```bash
bini fleet ls
bini fleet create myapp
bini fleet import-compose myapp docker-compose.yml
bini fleet env myapp .env                 # values are never printed
bini fleet deploy myapp
bini fleet show myapp
bini fleet logs myapp web -n 200          # -f to keep streaming
bini fleet scale myapp web 2
bini fleet resources myapp --cpu 500m --ram 512Mi
bini fleet stop myapp | start myapp | restart myapp
bini fleet rm myapp                       # asks you to type the name
bini fleet rm myapp --confirm-name myapp  # scripts / CI
```

If a change goes past your plan you get one line, e.g.
`Harbor allows 1 fleet, upgrade at binihost.com/billing`.

Add `--json` to `ls`, `quota` or `whoami` for machine-readable output.

## Use with an AI agent (MCP)

`bini mcp` runs an MCP server on stdio with the same actions as tools:
`quota`, `list_fleets`, `show_fleet`, `create_fleet`, `import_compose`, `set_env`, `deploy`,
`scale`, `resources`, `start`, `stop`, `restart`, `logs`, `delete_fleet`.
`delete_fleet` only works with `confirm` set to the exact fleet name.

Log in once with `bini login`, then:

**Claude Code**

```bash
claude mcp add bini -- bini mcp
```

**Antigravity** — add to `mcp_config.json`:

```json
{
  "mcpServers": {
    "bini": { "command": "bini", "args": ["mcp"] }
  }
}
```

If `bini` isn't on the agent's PATH, use the full path from `which bini`.

## Help

`bini <command> --help` · support: [binihost.com](https://binihost.com)
