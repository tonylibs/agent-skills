# Agent Plugins schemas

Copies of the JSON schemas from the [Agent Plugins specification](https://github.com/agentplugins/agent-plugins-spec),
commit `68f7a78ff1fe9f6702832a286ceb378667224169`, unchanged. `tooling/agent-plugin.mjs` validates
each plugin's `plugin.json` and `mcp.json` against them. The validator never fetches schemas at run time.

The schemas are licensed under the Apache License 2.0 ([LICENSE-Apache-2.0.txt](LICENSE-Apache-2.0.txt)),
copyright the Agent Plugins contributors.

To target a new spec version, add its folder next to `1.1.0/` and update `SPEC_VERSION` in `tooling/agent-plugin.mjs`.
