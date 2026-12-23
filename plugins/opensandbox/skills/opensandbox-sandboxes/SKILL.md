---
name: opensandbox-sandboxes
description: "Create, find, extend and delete OpenSandbox sandboxes (isolated containers) with the opensandbox-mcp tools sandbox_create, sandbox_list, sandbox_renew and sandbox_kill, put the user's current git worktree or project folder into a sandbox (mounted when the server allows it, else uploaded), and create build sandboxes whose package caches (Gradle, Maven, npm, pnpm, Yarn, pip, uv, Go, Cargo and more) persist in a named volume, with private registry settings (settings.xml, gradle.properties, .npmrc, pip.conf, .netrc) mounted from a config file the user prepared. Use when the user wants an isolated environment or container to run code, tests or builds in, or asks to list, keep alive or clean up sandboxes."
compatibility: "Needs the opensandbox-mcp MCP server and a running OpenSandbox server (see the opensandbox-server skill). Sandboxes with the user's code or a cache volume also need uv, git and a server runtime with named volumes (Docker volumes or Kubernetes PVCs)."
license: MIT
metadata:
  version: 0.4.0
---

# OpenSandbox sandboxes

Manages sandbox lifecycles through the `opensandbox-mcp` tools. To run code inside a sandbox, use
the `opensandbox-exec` skill after this one.

## Before you start

The user runs the OpenSandbox server, on this machine or elsewhere. It must be reachable and the
`sandbox_*` tools available. If either is not the case, follow the `opensandbox-server` skill
first. Never start or reconfigure the server yourself.

## Create a sandbox

1. **Reuse first.** If you already created a sandbox in this session for the same purpose, use it.
2. **Expect a slow first create for a new image.** The server pulls an image the first time it is
   used, which can exceed the MCP request timeout (see below). Only when the server runs on this
   machine with Docker (address `localhost` or `127.0.0.1`) may you run `docker pull <image>`
   first to avoid it. For an image in a private registry, never ask for a password; see
   [references/create-options.md](references/create-options.md#private-registries).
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

## Put the user's code in the sandbox

To run, test or build the project the user is working on, `sandbox_create` is not enough: it
cannot mount a folder. From the root of the current git worktree, run the script instead, then
call `sandbox_connect` with the `sandbox_id` it prints:

```bash
uv run <this-skill-folder>/scripts/create_build_sandbox.py --image <image> --purpose <short-kebab-case-task> --workspace .
```

The code is at `/workspace`. The script mounts the folder if the server runs on this machine and
allows it, and uploads the files if not. Read the `workspace:` line of the output:

- **`mounted`**: live and writable. Commands in the sandbox change the user's real files.
- **`uploaded`**: a snapshot, with uncommitted edits, without ignored files. After each local
  edit, run `scripts/upload_workspace.py --sandbox-id <id> --workspace .` before you test again
  (repeat `--include-sensitive` if you used it).
  Tell the user once why the mount was not used (`mount not used: ...`) and how to allow it, if
  the output says so. Do not change the server's config yourself.

Code the user does not trust: add `--workspace-mode upload`, so it cannot reach their files.
Read [references/workspace.md](references/workspace.md) before a build with `node_modules` or
`.venv` in a mounted folder, or when `git`, line endings or missing files cause trouble.

## Create a build sandbox with a persistent package cache

For builds that download dependencies (Gradle, Maven, npm, pnpm, Yarn, pip, uv, Poetry, Go, NuGet,
Composer, sbt), and the user wants later builds to reuse them, `sandbox_create` cannot help: it
cannot mount volumes. Run the script instead, then connect:

```bash
uv run <this-skill-folder>/scripts/create_build_sandbox.py --image <image> --purpose <short-kebab-case-task>
```

- `--image` must contain the project's build tools, e.g. `eclipse-temurin:21-jdk`, `node:22`.
- `--volume` (default `build-cache`) names the volume. Reuse the same name for every build
  that should share the cache; use another name for a build that runs at the same time.
- The script creates the sandbox with the OpenSandbox Python SDK (uv installs it), mounts the
  volume at `/cache`, points each tool's cache into it, waits until the sandbox is ready, and
  prints `sandbox_id`. Then call `sandbox_connect` with that id. Add `--workspace .` to put the
  project in it.
- Exit code 1: do not run it again at once; call `sandbox_list` with the filter it prints and
  kill any sandbox it left behind. Exit code 2: bad arguments or config file; fix and rerun.
- Run it from the project's folder, so it finds the project's config file (next section).
- The volume outlives the sandbox. Kill the sandbox as usual; never delete the volume unless the
  user asks.

Read [references/build-cache.md](references/build-cache.md) for Cargo, overriding a variable,
offline checks, and limits.

## Private registries and other files the build needs

The script also applies a config file the user prepared: `.opensandbox/sandbox.json` in the
project (up to the git root), else `~/.config/opensandbox/sandbox.json`. It mounts volumes that
hold files such as `settings.xml`, `gradle.properties`, `.npmrc` or `.netrc` (read-only by
default) and links each one to where its tool reads it. The output says which config it used (`config: ...`)
and what it linked.

- **Never read, print, copy or upload those files**, and never ask the user for their content or
  for a password.
- A build needs private registry access and the output says `config: none`, or the registry
  answers 401/403: tell the user to prepare a volume and a config file, and point them to
  [references/config-file.md](references/config-file.md). Do not write the config yourself
  unless the user asks.
- A project config in a repository that is not the user's own (cloned, third-party): show the
  user its mounts, links and `env` before the build, and wait for a yes.
- `sandbox_create` ignores the config file; use the script for such builds.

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
- [references/workspace.md](references/workspace.md): read when the user's code goes into a
  sandbox: how mount or upload is chosen, how to allow the mount, limits of each.
- [references/build-cache.md](references/build-cache.md): read before creating a build sandbox
  with a cache volume for Cargo, a non-default variable, or to check that the cache works.
- [references/config-file.md](references/config-file.md): read when a build needs private
  registry settings or other files from the user, or the config file fails.
