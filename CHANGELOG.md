# Changelog

Changes per plugin and per skill. Plugin versions match `version` in `plugins/<plugin>/plugin.json`
and skill versions match `metadata.version` in each `SKILL.md`; release tags are `<plugin>@v<version>`
or `<skill>@v<version>`.

## opensandbox (plugin)

### 0.1.0 (unreleased)

- First version, as an Agent Plugins 1.1.0 package: `plugin.json`, the three `opensandbox-*` skills
  in `skills/` and the `opensandbox-mcp` server in `mcp.json`.
- Claude Code marketplace renamed from `agent-skills`, which Claude Code reserves for Anthropic, to
  `tonylibs`: install with `/plugin install opensandbox@tonylibs`.

## opensandbox-server

### 0.1.1 (unreleased)

- `license: MIT` in the frontmatter. Script tests moved to the repo's `tests/opensandbox-server/`, so
  installs no longer copy them.
- `check_mcp.py` prints agent-neutral setup: the plain server command first, then Claude Code and
  Codex commands and the `mcpServers` JSON. New `references/mcp-setup.md` covers Codex TOML,
  Gemini CLI, Cursor, OpenCode and VS Code.

### 0.1.0 (unreleased)

- First version: `check_server.py`, `start_server.py`, `stop_server.py`, `check_mcp.py`.

## opensandbox-sandboxes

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

### 0.1.0 (unreleased)

- First version. MIT license.
