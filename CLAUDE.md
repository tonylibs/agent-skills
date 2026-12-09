# agent-skills

Repo of agent skills published for others to install. See README.md for layout and install routes.

## Working here

- New skill: `npm run new-skill -- <name>`. Do not create skill folders by hand. It adds one plugin
  per skill to `.claude-plugin/marketplace.json`; move the skill into an existing plugin's `skills`
  list when it belongs to a group (as the three `opensandbox-*` skills do).
- After any change to a skill or to `.claude-plugin/marketplace.json`, run `npm run validate` and `npm test`.
  `claude plugin validate .` checks the marketplace against Claude Code itself.
- Each skill folder is installed on its own. No imports across skill folders or from `tooling/`.
- Skill scripts are Python 3.11+, standard library only, with a PEP 723 header
  (`# /// script` ... `# ///`, checked by the validator). The agent runs them with
  `uv run <skill-folder>/scripts/<name>.py`. Helper modules the scripts import start with `_`.
  State what a skill needs (uv, Docker, ...) in its `compatibility` frontmatter field.
- Script tests go in `tests/<skill-name>/`, never inside the skill folder: installs copy the whole
  skill folder, so tests there would ship to users (the validator rejects `skills/<name>/tests`).
  pytest; `conftest.py` puts `skills/<skill-name>/scripts/` on the path.
  They must pass on Windows, macOS and Linux: CI runs all three.
- `tooling/` (validator, generator) stays Node. It never ships to users.
- Keep `SKILL.md` short. Detail goes in `references/`, which the agent reads only when SKILL.md tells it to.
- When a skill changes: bump `metadata.version` in its SKILL.md and add a line under its heading in CHANGELOG.md.
