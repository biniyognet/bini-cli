# bini — your bini account and products from your terminal

One login for bini products. `bini host …` creates, deploys and runs your Fleet apps on
[binihost.com](https://binihost.com) from the command line,
or let an AI coding agent do it for you through MCP. Everything runs on **your own login** and inside
**your plan's limits**.

## Install

```bash
pip install "git+https://github.com/biniyognet/bini-cli.git@v0.4.1"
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

## Host a git repo (no Docker on your machine)

binihost builds the repo's `Dockerfile` for you. The repo must be **public** for now.

```bash
bini host fleet ship myapp https://github.com/you/myapp --port 3000
# • Created fleet 'myapp' · Build 41 started · Build done — deploying
# Live: https://myapp.binihost.com
```

To rehost after you push, run the same command again. `--branch dev`, `--dockerfile docker/Dockerfile`,
`--ram 512Mi` and `--health /healthz` are optional. You can also run the steps one at a time:

```bash
bini host fleet configure myapp --port 3000 --health /healthz
bini host fleet build myapp https://github.com/you/myapp     # waits; --no-wait to return at once
bini host fleet build-status myapp 41
bini host fleet deploy myapp
bini host fleet wait myapp                                   # until running and ready, prints the URL
```

`ship` is for single-app fleets. For a compose stack, use `import-compose` and then `deploy`.

## Sites and storage

```bash
bini host ensign ls                       # your static sites
bini host ensign create "My docs"         # once
npm run build && bini host ensign push my-docs ./dist   # folder with index.html, .zip, or one .html
bini host cargo ls                        # your storage buckets
```

`push` skips dotfiles such as `.env` when it zips a folder.

Add `--json` to `ls`, `quota`, `whoami` or `account` for machine-readable output.

Older spellings still work: `bini fleet …` = `bini host fleet …`, `bini quota` = `bini host quota`.

## Use with an AI agent (MCP)

`bini mcp host` (or just `bini mcp`) runs an MCP server on stdio with the same actions as tools:
`quota`, `list_fleets`, `show_fleet`, `create_fleet`, `import_compose`, `set_env`, `deploy`,
`scale`, `resources`, `start`, `stop`, `restart`, `logs`, `delete_fleet`,
`ship`, `build`, `wait_build`, `wait_healthy`, `configure`, `list_sites`, `create_site`, `push_site`, `guide`.

New in 0.4.1: a failed `ship` or `build` now prints why it failed (for example, out of memory), and `wait_build` / `ship` return `fail_reason` and `fail_message`.

New in 0.4.0:

| Area | Tools |
|---|---|
| Static-site custom domains | `site_domains`, `add_site_domain`, `verify_site_domain`, `remove_site_domain` |
| Static-site history | `site_deployments` |
| Fleet history | `fleet_deployments`, `fleet_builds`, `build_log` |
| Fleet custom domains | `fleet_domains`, `verify_fleet_domain` |
| Billing | `plans`, `usage`, `wallet` |

`start`, `stop`, `restart`, `scale`, `add_site_domain` and `remove_site_domain` first return a preview
(`confirmed: false`). The agent asks you, then calls again with `confirm=true`.
`scale` without `service` scales a single-app fleet. `delete_fleet` only works with `confirm` set to the exact fleet name.

With these tools an agent can host and rehost on its own. Ask it, for example, *"host this repo on
binihost"* or *"rebuild the static site and push it"*.

The server carries its own guide, so the agent doesn't need extra setup:

| What | How the agent gets it |
|---|---|
| Full guide (paths, steps, rules) | `guide` tool · `bini://guide` resource |
| Step-by-step prompts | `host_repo(repo, name, port)` · `rehost(name)` · `publish_site(site, build_dir)` · `compose_stack(name, compose_file)` |
| Same guide as a project file | `bini guide > AGENTS.md` (or into Antigravity rules / `CLAUDE.md`) |

In Claude Code the prompts show up as `/mcp__bini__host_repo` and so on. In Antigravity, pick them from the
MCP prompt list, or just say *"use the bini guide"*.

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

## Security

Found a vulnerability? See [SECURITY.md](SECURITY.md).

## License

MIT, see [LICENSE](LICENSE).
