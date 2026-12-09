---
name: opensandbox-sandboxes
description: "Create, find, extend and delete OpenSandbox sandboxes (isolated Docker containers) with the opensandbox-mcp tools sandbox_create, sandbox_list, sandbox_renew and sandbox_kill. Use when the user wants an isolated environment or container to run code in, or asks to list, keep alive or clean up sandboxes."
compatibility: "Needs the opensandbox-mcp MCP server and a running OpenSandbox server (see the opensandbox-server skill)."
license: MIT
metadata:
  version: 0.1.0
---

# OpenSandbox sandboxes

Manages sandbox lifecycles through the `opensandbox-mcp` tools. To run code inside a sandbox, use
the `opensandbox-exec` skill after this one.

## Before you start

The OpenSandbox server must be healthy and the `sandbox_*` tools available. If either is not the
case, follow the `opensandbox-server` skill first.

## Create a sandbox

1. **Reuse first.** If you already created a sandbox in this session for the same purpose, use it.
2. **Pull the image if it is new.** If Docker may not have the image yet, run `docker pull <image>`
   first. Creating with an image that is not pulled can exceed the MCP request timeout.
3. **Call `sandbox_create`** with:
   - `image`: matches the task, e.g. `python:3.11`, `node:22`, `ubuntu:24.04`.
   - `timeout_seconds`: how long the sandbox lives (default 600, server limit usually 86400). Pick
     what the task needs; renew later rather than guessing high.
   - `metadata`: always `{"created-by": "agent", "purpose": "<short-kebab-case-task>"}`. This is how
     you find the sandbox again.
4. **Keep the `sandbox_id`** from the result and tell the user which sandbox you created.

If `sandbox_create` fails with a timeout, the server may still be creating it. Do not create
another. Call `sandbox_list` with `filter: {"metadata": {"created-by": "agent", "purpose": "..."}}`
and use the sandbox it returns.

## Find sandboxes

`sandbox_list` with `filter` (`states` such as `["Running"]`, `metadata`, `page`, `page_size`).
The result is `{"sandbox_infos": [...]}`; each entry has `id`, `status.state`, `expires_at`, `image`
and `metadata`.

Other tools, or the user, may have their own sandboxes on the same server. Only treat sandboxes as
yours if their metadata has `"created-by": "agent"` and you created them in this conversation, or
the user says so.

## Keep a sandbox alive

`sandbox_renew` with `timeout_seconds` sets the expiry to **now + timeout_seconds**. It does not add
to the remaining time, whatever its tool description says. Renew before long jobs.

## Delete sandboxes

Call `sandbox_kill` on each sandbox you created when the task is done, unless the user wants to
keep it. Never kill a sandbox you did not create without asking the user first.

## After the MCP server restarts

The MCP server only remembers sandboxes it created or connected to. For an older sandbox, call
`sandbox_connect` with its id, or pass `connect_if_missing: true` to the command and file tools.

## References

- [references/create-options.md](references/create-options.md): read when the task needs
  environment variables, CPU/memory limits, network rules, a private registry, or exposed ports.
