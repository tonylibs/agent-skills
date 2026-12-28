# agent-skills

Agent skills you can install into any project. Each skill is a folder with a `SKILL.md`, in the open
[Agent Skills](https://agentskills.io) format, so it works in Claude Code, Codex, Cursor, Gemini CLI and other agents that read it.

Skills come grouped in plugins. Each plugin under `plugins/` is an
[Agent Plugins](https://github.com/agentplugins/agent-plugins-spec) 1.1.0 package: a `plugin.json`, its
skills in `skills/`, and its MCP servers in `mcp.json`.

## Plugins

### OpenSandbox

[`plugins/opensandbox`](plugins/opensandbox): run code in isolated sandboxes on an
[OpenSandbox](https://open-sandbox.ai) server you already run: a native binary, a container, or a
remote deployment. The skills never start or configure the server. Needs [uv](https://docs.astral.sh/uv/);
set `OPEN_SANDBOX_DOMAIN` (default `localhost:8080`) and, if the server has one, `OPEN_SANDBOX_API_KEY`.

| Skill | What it does |
|---|---|
| [opensandbox-server](plugins/opensandbox/skills/opensandbox-server/SKILL.md) | checks the server is reachable and accepts the API key; checks the MCP setup |
| [opensandbox-sandboxes](plugins/opensandbox/skills/opensandbox-sandboxes/SKILL.md) | creates, finds, renews and deletes sandboxes with the `opensandbox-mcp` tools; puts the current git worktree in a sandbox, mounted or uploaded; creates build sandboxes whose package caches persist in a named volume |
| [opensandbox-exec](plugins/opensandbox/skills/opensandbox-exec/SKILL.md) | runs code and commands in a sandbox with `command_run`, moves files in and out |

The flow: server reachable → sandbox created → code run in it. Each skill sends the agent to the
previous one when its step is missing.

> [!IMPORTANT]
> **Set up the server first.** Installing the skills does not give you a server, and your agent will
> not start one. See [Set up your OpenSandbox server](#set-up-your-opensandbox-server).

## Install

**Claude Code:** the `opensandbox` plugin installs all three skills and registers the
`opensandbox-mcp` server.

```
/plugin marketplace add tonylibs/agent-skills
/plugin install opensandbox@tonylibs
```

**Agent Plugins clients:** load the `plugins/opensandbox/` folder as a plugin. `plugin.json`
describes it, the client finds the skills in `skills/` and the `opensandbox-mcp` server in `mcp.json`.

**Any agent**, using the [skills CLI](https://skills.sh). `-a universal` installs into the shared
`.agents/skills/` folder that Codex, GitHub Copilot, OpenCode and other agents read; add `-g` for
`~/.agents/skills/` instead of the project. Claude Code reads `.claude/skills/`, so use
`-a claude-code` there (or the plugin above).

```
npx skills add tonylibs/agent-skills --skill 'opensandbox-*' -a universal
```

**By hand:** copy the `plugins/opensandbox/skills/opensandbox-*` folders into `.agents/skills/`
(or `.claude/skills/` for Claude Code).

### Set up your OpenSandbox server

Do this once, yourself. For a server on your machine, with Docker running:

1. Create `~/.sandbox.toml`: `uvx opensandbox-server init-config --example docker`
2. Edit these settings in it:

   ```toml
   [server]
   api_key = "<a long random value>"

   [storage]
   allowed_host_paths = ["/home/me/projects"]   # Windows: ["C:/Users/me/projects"]

   [docker]
   publish_host = "127.0.0.1"                   # keep sandbox ports off your network
   ```

3. Start it and leave it running: `uvx opensandbox-server`
4. Set `OPEN_SANDBOX_API_KEY` to the same key where your agent starts, and restart the agent.
5. Ask your agent "is my OpenSandbox server ready?".

**`allowed_host_paths` decides how your code gets into a sandbox.** It is empty by default, which
refuses every mount:

| | Your code in the sandbox |
|---|---|
| your projects folder is listed | mounted: live and writable, so **commands in the sandbox change your real files** |
| not listed, or a remote server | uploaded: a snapshot, which the agent sends again after each edit |

Both work. The reasons for each setting, and remote servers:
[server-setup.md](plugins/opensandbox/skills/opensandbox-server/references/server-setup.md).

### Point the skills at your server

Set `OPEN_SANDBOX_DOMAIN` in the environment your agent starts from, then restart the agent. Both
the `opensandbox-mcp` tools and the skills' scripts read it. Without it they use `localhost:8080`.

| Server | `OPEN_SANDBOX_DOMAIN` |
|---|---|
| this machine, another port | `localhost:8090` |
| remote, behind a path | `https://myorg.io/opensandbox` |

- Write `https://` for a remote server: without a scheme the SDK uses plain `http`.
- If the server has an API key, set `OPEN_SANDBOX_API_KEY` the same way. Do not paste it into the chat.
- macOS/Linux: `export OPEN_SANDBOX_DOMAIN=...` in your shell profile. Windows: `setx OPEN_SANDBOX_DOMAIN ...`,
  then open a new terminal.
- A remote server must also make each sandbox's own endpoint reachable from your machine (usually
  through its ingress gateway): `opensandbox-mcp` sends commands there, not through the server's API.

Details, including `--domain` for MCP registrations:
[server-address.md](plugins/opensandbox/skills/opensandbox-server/references/server-address.md).

### Register the MCP server

The Claude Code plugin and Agent Plugins clients do this for you. The skills CLI and by-hand
installs copy skills only, so they need the `opensandbox-mcp`
server registered with your agent as a stdio MCP server named `opensandbox`:

```
uvx opensandbox-mcp --request-timeout-seconds 120
```

For example `codex mcp add opensandbox -- uvx opensandbox-mcp --request-timeout-seconds 120`.
[mcp-setup.md](plugins/opensandbox/skills/opensandbox-server/references/mcp-setup.md) has the config for Codex,
Gemini CLI, Cursor, OpenCode and VS Code. The `opensandbox-server` skill's `check_mcp.py` prints it
with your server address filled in.

## Layout

```
.claude-plugin/marketplace.json   Claude Code marketplace: one entry per plugin folder
plugins/<plugin>/                 one Agent Plugins package per folder
  plugin.json                     Agent Plugins manifest; `name` must equal the folder name
  mcp.json                        Agent Plugins MCP servers (optional)
  LICENSE                         copy of the repo LICENSE; a plugin is installed on its own
  skills/<name>/                  one folder per skill; the folder name must equal `name` in SKILL.md
    SKILL.md                      frontmatter (name, description) + instructions
    scripts/                      Python scripts the agent runs with `uv run` (PEP 723 header; stdlib unless it declares dependencies)
    references/                   longer docs the agent reads only when needed
tests/<name>/                     pytest tests for a skill's scripts/ (kept outside plugins/ so installs skip them)
evals/<name>/triggers.json        prompts that should and should not load the skill
template/                         starting point for new skills
tooling/                          validator and new-skill generator (Node; not shipped)
  schemas/agent-plugins/          the Agent Plugins JSON schemas the validator checks against
```

Skill names are unique across all plugins, since `tests/` and `evals/` are keyed by them.

## Develop

Needs Node 22+ and uv.

```
npm install
npm run new-skill -- my-skill                 # new plugin plugins/my-skill holding skill my-skill
npm run new-skill -- my-skill --plugin group  # add skill my-skill to plugin plugins/group
npm run validate                              # check plugin.json, mcp.json, every SKILL.md, script headers, marketplace.json
npm test                                      # tooling tests (Node) and skill script tests (pytest via uv)
npm run test:install                          # install every plugin into a temp project, as copied skills and
                                              # as a Claude Code plugin, and run each script there (needs the claude CLI)
```

Rules:

- A skill folder must stand alone. Installs copy one folder, so a skill must not import files from another skill or from `tooling/`.
- The `description` decides when an agent loads the skill. Say what it does and when to use it.
- Keep `SKILL.md` short. Move long material into `references/`.
- A plugin's MCP servers live in its `mcp.json`. Claude Code reads them from the marketplace entry
  instead, so keep the entry's `mcpServers` in step; `npm run validate` fails when they differ.
- Bump `metadata.version` in `SKILL.md` and add a `CHANGELOG.md` line when a skill changes; bump
  `version` in `plugin.json` when a plugin changes. Tag releases `<skill>@v<version>` or
  `<plugin>@v<version>`, e.g. `opensandbox-server@v0.1.1` or `opensandbox@v0.1.0`.

## License

[MIT](LICENSE)
