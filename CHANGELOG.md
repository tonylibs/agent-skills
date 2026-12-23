# Changelog

Changes per plugin and per skill. Plugin versions match `version` in `plugins/<plugin>/plugin.json`
and skill versions match `metadata.version` in each `SKILL.md`; release tags are `<plugin>@v<version>`
or `<skill>@v<version>`.

## opensandbox (plugin)

### 0.2.0 (unreleased)

- The plugin no longer starts a local server. It works with an OpenSandbox server the user already
  runs, locally, in a container or remotely. New description in `plugin.json` and the marketplace.

### 0.1.0 (unreleased)

- First version, as an Agent Plugins 1.1.0 package: `plugin.json`, the three `opensandbox-*` skills
  in `skills/` and the `opensandbox-mcp` server in `mcp.json`.
- Claude Code marketplace renamed from `agent-skills`, which Claude Code reserves for Anthropic, to
  `tonylibs`: install with `/plugin install opensandbox@tonylibs`.

## opensandbox-server

### 0.2.1 (unreleased)

- New `references/server-setup.md`: how the user sets up a server (config file, API key,
  `allowed_host_paths` for mounts, `publish_host`). The skill gives it to users who have no server;
  it still never sets one up itself. README section "Set up your OpenSandbox server".

### 0.2.0 (unreleased)

- Breaking: removed `start_server.py`, `stop_server.py` and `references/config.md`. The server can
  be a native binary, a container or a remote deployment the agent cannot start, so the skill
  assumes the user runs it and only checks it. It never starts, stops or configures a server.
- `check_server.py` checks reachability and access: GET /health, then lists one sandbox with
  `$OPEN_SANDBOX_API_KEY` in the `OPEN-SANDBOX-API-KEY` header. Exit 2 when the key is refused. It
  no longer reads `~/.sandbox.toml`, so it finds the server the way the SDK and opensandbox-mcp do.
  It reports redirects instead of following them (the key never goes to another URL), warns when a
  key would cross the network over plain http, and waits 10 s per request by default (was 3 s).
- SKILL.md checks through the MCP tools first (`sandbox_list`), since their registration can use
  another address or key than the shell. New troubleshooting for remote servers.
- New `references/server-address.md`: how the user sets `OPEN_SANDBOX_DOMAIN` (`host:port` or a URL
  with a path prefix), where (agent environment, `--domain`, per run), and why a remote server must
  also expose each sandbox's endpoint to this machine. README section "Point the skills at your server".

### 0.1.1 (unreleased)

- `license: MIT` in the frontmatter. Script tests moved to the repo's `tests/opensandbox-server/`, so
  installs no longer copy them.
- `check_mcp.py` prints agent-neutral setup: the plain server command first, then Claude Code and
  Codex commands and the `mcpServers` JSON. New `references/mcp-setup.md` covers Codex TOML,
  Gemini CLI, Cursor, OpenCode and VS Code.

### 0.1.0 (unreleased)

- First version: `check_server.py`, `start_server.py`, `stop_server.py`, `check_mcp.py`.

## opensandbox-sandboxes

### 0.4.0 (unreleased)

- `create_build_sandbox.py --workspace DIR` puts the user's git worktree at `/workspace`. It mounts
  the folder when the server runs on this machine, allows the path and really shows it (checked
  with a marker file), and otherwise uploads tracked and untracked files that are not ignored.
  `--workspace-mode mount` or `upload` picks one.
- Uploads leave out files whose names suggest credentials unless `--include-sensitive` is given.
- New `upload_workspace.py` sends the worktree again after local edits. It refuses a `/workspace` that
  no upload created. New `references/workspace.md`.
- When the server refuses the mount, the output says which server setting allows it.

### 0.3.0 (unreleased)

- `create_build_sandbox.py` reads a sandbox config file (`--config`, `$OPENSANDBOX_CONFIG`,
  `.opensandbox/sandbox.json` up to the git root, or `~/.config/opensandbox/sandbox.json`) that the
  user writes once: read-only mounts of existing volumes or server host folders, symlinks from
  them to where each tool reads its settings (`settings.xml`, `gradle.properties`, `.npmrc`,
  `pip.conf`, `.netrc`, ...), and extra variables. Private registry builds work without the agent
  seeing the files. Config volumes are never created; a missing link source deletes the sandbox.
  New `references/config-file.md`.

### 0.2.2 (unreleased)

- No longer assumes the server's Docker is on this machine: `docker pull` before creating only for
  a local Docker server; private-registry and volume steps cover remote and Kubernetes runtimes.

### 0.2.1 (unreleased)

- Private registries: the skill no longer asks the user for a registry password or passes one in
  `sandbox_create` (`auth_username`, `auth_password`). The user runs `docker login` and
  `docker pull` on the server host instead.

### 0.2.0 (unreleased)

- New `scripts/create_build_sandbox.py`: creates a build sandbox with the OpenSandbox Python SDK
  (`opensandbox>=1.3,<2`, installed by uv from the PEP 723 header), with a
  persistent Docker volume at `/cache` and the cache variables of Gradle, Maven, npm, pnpm, Yarn,
  Corepack, pip, uv, Poetry, Go, NuGet, Composer and Coursier pointing into it, which
  `sandbox_create` cannot do. `--cache-mount` covers Cargo. New `references/build-cache.md`.

### 0.1.0 (unreleased)

- First version. MIT license.

## opensandbox-exec

### 0.1.2 (unreleased)

- Points to `--workspace` of `opensandbox-sandboxes` for running the user's own project, and warns
  that a mounted `/workspace` holds the user's real files.

### 0.1.1 (unreleased)

- Wording: the server must be reachable, not necessarily running locally.
- New "When the sandbox cannot be reached": a connection error from `command_run` or a file tool
  means the sandbox's endpoint is not reachable from this machine (remote servers). Stop, do not
  retry or create more sandboxes, tell the user it needs a server-side fix, offer to kill the sandbox.

### 0.1.0 (unreleased)

- First version. MIT license.
