# agent-skills

Repo of agent skills published for others to install, grouped into plugins. See README.md for layout and install routes.

## Working here

- Each `plugins/<plugin>/` folder is an Agent Plugins 1.1.0 package
  (https://github.com/agentplugins/agent-plugins-spec/blob/main/spec/1.1.0.md): `plugin.json`,
  `skills/`, optional `mcp.json`, `LICENSE`. `plugin.json` allows only the spec's fields; put
  anything else under `extensions` with a reverse-domain key.
- New skill: `npm run new-skill -- <name> [--plugin <plugin>]`. Do not create skill or plugin folders
  by hand. Without `--plugin` it creates a new plugin named after the skill, with its `plugin.json`
  and marketplace entry; with `--plugin` it adds the skill to that plugin.
- MCP servers: edit the plugin's `mcp.json` and the `mcpServers` of its marketplace entry together.
  Claude Code reads only the entry; `npm run validate` fails when they differ.
- After any change to a skill, a plugin or `.claude-plugin/marketplace.json`, run `npm run validate`
  and `npm test`. `claude plugin validate .` checks the marketplace against Claude Code itself;
  `npm run test:install` installs the plugins into a temp project the README's ways (CI runs it too).
- Each skill folder is installed on its own. No imports across skill folders or from `tooling/`.
- Skill names are unique across all plugins (`tests/` and `evals/` are keyed by them).
- Skill scripts are Python 3.11+, standard library only unless a script needs a package (such as the
  OpenSandbox SDK): declare it in the PEP 723 `dependencies` and add it to `test:skills` in
  package.json. Every script has a PEP 723 header
  (`# /// script` ... `# ///`, checked by the validator). The agent runs them with
  `uv run <skill-folder>/scripts/<name>.py`. Helper modules the scripts import start with `_`.
  State what a skill needs (uv, Docker, ...) in its `compatibility` frontmatter field.
- Script tests go in `tests/<skill-name>/`, never inside the skill folder: installs copy the whole
  skill folder, so tests there would ship to users (the validator rejects `skills/<name>/tests`).
  pytest; `conftest.py` finds `plugins/*/skills/<skill-name>/scripts/` and puts it on the path.
  They must pass on Windows, macOS and Linux: CI runs all three.
- `tooling/` (validator, generator) stays Node. It never ships to users. `tooling/schemas/` holds
  the spec's JSON schemas; refresh them from the spec repo when moving to a new spec version.
- Keep `SKILL.md` short. Detail goes in `references/`, which the agent reads only when SKILL.md tells it to.
- When a skill changes: bump `metadata.version` in its SKILL.md and add a line under its heading in CHANGELOG.md.
  When a plugin's own files change (`plugin.json`, `mcp.json`, its skill list): bump `version` in its
  `plugin.json` and add a line under the plugin's heading.
