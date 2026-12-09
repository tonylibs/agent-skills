# agent-skills

Agent skills you can install into any project. Each skill is a folder with a `SKILL.md`, in the open
[Agent Skills](https://agentskills.io) format, so it works in Claude Code, Codex, Cursor, Gemini CLI and other agents that read it.

## Skills

### OpenSandbox

Run code in isolated sandboxes on a local [OpenSandbox](https://open-sandbox.ai) server.
Needs [uv](https://docs.astral.sh/uv/) and Docker.

| Skill | What it does |
|---|---|
| [opensandbox-server](skills/opensandbox-server/SKILL.md) | checks, starts (through uv) and stops the local server; checks the MCP setup |
| [opensandbox-sandboxes](skills/opensandbox-sandboxes/SKILL.md) | creates, finds, renews and deletes sandboxes with the `opensandbox-mcp` tools |
| [opensandbox-exec](skills/opensandbox-exec/SKILL.md) | runs code and commands in a sandbox with `command_run`, moves files in and out |

The flow: server running → sandbox created → code run in it. Each skill sends the agent to the
previous one when its step is missing.

## Install

**Claude Code:** the `opensandbox` plugin installs all three skills and registers the
`opensandbox-mcp` server.

```
/plugin marketplace add tonylibs/agent-skills
/plugin install opensandbox@agent-skills
```

**Any agent**, using the [skills CLI](https://skills.sh). `-a universal` installs into the shared
`.agents/skills/` folder that Codex, GitHub Copilot, OpenCode and other agents read; add `-g` for
`~/.agents/skills/` instead of the project. Claude Code reads `.claude/skills/`, so use
`-a claude-code` there (or the plugin above).

```
npx skills add tonylibs/agent-skills --skill 'opensandbox-*' -a universal
```

**By hand:** copy the `skills/opensandbox-*` folders into `.agents/skills/` (or `.claude/skills/`
for Claude Code).

### Register the MCP server

The Claude Code plugin does this for you. Every other install route needs the `opensandbox-mcp`
server registered with your agent as a stdio MCP server named `opensandbox`:

```
uvx opensandbox-mcp --request-timeout-seconds 120
```

For example `codex mcp add opensandbox -- uvx opensandbox-mcp --request-timeout-seconds 120`.
[mcp-setup.md](skills/opensandbox-server/references/mcp-setup.md) has the config for Codex,
Gemini CLI, Cursor, OpenCode and VS Code. The `opensandbox-server` skill's `check_mcp.py` prints it
with your server address filled in.

## Layout

```
.claude-plugin/marketplace.json   Claude Code marketplace: plugins and the skills they contain
skills/<name>/                    one folder per skill; the folder name must equal `name` in SKILL.md
  SKILL.md                        frontmatter (name, description) + instructions
  scripts/                        Python scripts the agent runs with `uv run` (stdlib only, PEP 723 header)
  references/                     longer docs the agent reads only when needed
tests/<name>/                     pytest tests for the skill's scripts/ (kept outside skills/ so installs skip them)
evals/<name>/triggers.json        prompts that should and should not load the skill
template/                         starting point for new skills
tooling/                          validator and new-skill generator (Node; not shipped)
```

## Develop

Needs Node 22+ and uv.

```
npm install
npm run new-skill -- my-skill   # create skills/my-skill, its evals file and its marketplace entry
npm run validate                # check every SKILL.md, script header and marketplace.json
npm test                        # tooling tests (Node) and skill script tests (pytest via uv)
```

Rules:

- A skill folder must stand alone. Installs copy one folder, so a skill must not import files from another skill or from `tooling/`.
- The `description` decides when an agent loads the skill. Say what it does and when to use it.
- Keep `SKILL.md` short. Move long material into `references/`.
- Bump `metadata.version` in `SKILL.md` and add a `CHANGELOG.md` line when a skill changes. Tag releases `<skill>@v<version>`, e.g. `opensandbox-server@v0.1.0`.

## License

[MIT](LICENSE)
