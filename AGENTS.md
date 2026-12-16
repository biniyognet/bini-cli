# Hosting on binihost — notes for AI agents

The `bini` MCP server must be connected, and the user must have run `bini login` once.
You can get this guide any time: the `guide()` tool, the `bini://guide` resource, or `bini guide > AGENTS.md`
(to save it into a project, Antigravity rules or `CLAUDE.md`).

Ready-made prompts in the MCP server: `host_repo`, `rehost`, `publish_site`, `compose_stack`.

## Pick the path

| The project has… | Do |
|---|---|
| A `Dockerfile`, pushed to a **public** git repo | `ship(name, repo, port)` |
| A static build (`npm run build` → `dist/`) | `create_site` once, then `push_site(site, "dist")` |
| A `docker-compose.yml` with several services, images already in a registry | `create_fleet` → `import_compose` → `set_env` → `deploy` → `wait_healthy` |

Compose `build:` entries are not built. Push the images first, or host each service with a Dockerfile through `ship`.

## Host or rehost a Dockerfile app

1. `quota()` — check there is room for a fleet on the plan.
2. Commit and push your changes. binihost builds from git, not from local files.
3. `ship(name="myapp", repo="https://github.com/owner/repo", port=3000)`.
   - `port` = the port the app listens on inside the container (EXPOSE / `PORT`).
   - Optional: `branch`, `dockerfile` (path in the repo), `ram` ("512Mi"), `health_path` ("/healthz").
4. Read the result:
   - `ok: true` → tell the user the `url`.
   - `stage: "build"` → read `log_tail`, fix the Dockerfile, push, and call `ship` again.
   - `stage: "deploy"` → call `logs(app)`; usually it is the wrong port or a missing env var.
5. Rehost = push the commit and call `ship` again with the same name.

If a long call times out in your client, use the steps instead:
`build` → `wait_build` (repeat while `done` is false) → `deploy` → `wait_healthy`.

## Environment variables

- Ask the user to put secrets in a local `.env`. Read it and pass its text to `set_env`.
- **Never echo secret values into chat, commits or logs.** `set_env` does not print them back.
- Redeploy after `set_env` (`deploy`, then `wait_healthy`).

## Static sites

1. Build locally (`npm run build`, etc.) into the folder you will push.
2. `push_site(site="my-docs", path="dist")` — the folder must contain `index.html`.
3. Tell the user the `live_url`. Each push makes a new version.

## Custom domains, history, billing

- Static site on its own domain: `add_site_domain(site, "www.example.com", confirm=true)` → tell the user
  the CNAME it returns → once they have added it, `verify_site_domain(site, domain)`.
  `site_domains(site)` shows status and how many domains the plan allows.
- Fleet domains: `fleet_domains(app)`, then `verify_fleet_domain(app, domain)` after DNS is set.
- What happened: `fleet_deployments(app)`, `fleet_builds(app)`, `build_log(app, build_id)`, `site_deployments(site)`.
- Money: `plans()`, `usage()`, `wallet()`. Top-ups happen on binihost.com/billing, not here.

## Rules

- Change only fleets and sites the user named. `delete_fleet` needs `confirm` = the exact name. Ask the user first.
- `start`, `stop`, `restart`, `scale`, `add_site_domain` and `remove_site_domain` answer with a preview
  (`confirmed: false`) until you pass `confirm=true`. Show the user the `would` line and get a yes first.
- A plan-limit error is one line, e.g. "Harbor allows 1 fleet". Tell the user; don't retry.
- Private repos can't be built yet. Ask the user to make the repo public, or use a public mirror.
