# bini — your bini account and products from your terminal

One login for bini products. `bini host …` creates, deploys and runs your Fleet apps on
[binihost.com](https://binihost.com) from the command line,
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
bini login                # opens your browser: sign in with your bini account (Google works)
bini login --no-browser   # prints the link instead (open it on this same computer)
bini login --password     # email + password, no browser
bini whoami
bini account
bini logout               # logs out this terminal only
```

The browser login finishes on `127.0.0.1` on your own computer; nothing listens on the network.
Your token is kept in `~/.config/bini/credentials` (readable only by you) and renews itself.

## Your plan

```bash
bini host quota
```

Shows your plan, its limits (fleets, services, CPU, RAM, replicas, disk) and what you use now.

## Fleets

A fleet can be named by its **name or id**.

```bash
bini host fleet ls
bini host fleet create myapp
bini host fleet import-compose myapp docker-compose.yml
bini host fleet env myapp .env                 # values are never printed
bini host fleet deploy myapp
bini host fleet show myapp
bini host fleet logs myapp web -n 200          # -f to keep streaming
bini host fleet scale myapp web 2
bini host fleet resources myapp --cpu 500m --ram 512Mi
bini host fleet stop myapp | start myapp | restart myapp
bini host fleet rm myapp                       # asks you to type the name
bini host fleet rm myapp --confirm-name myapp  # scripts / CI
```

If a change goes past your plan you get one line, e.g.
`Harbor allows 1 fleet, upgrade at binihost.com/billing`.

## Sites and storage

```bash
bini host ensign ls   # your static sites
bini host cargo ls    # your storage buckets
```

Add `--json` to `ls`, `quota`, `whoami` or `account` for machine-readable output.

Older spellings still work: `bini fleet …` = `bini host fleet …`, `bini quota` = `bini host quota`.

## Use with an AI agent (MCP)

`bini mcp host` (or just `bini mcp`) runs an MCP server on stdio with the same actions as tools:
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
