---
name: opensandbox-exec
description: "Run code and shell commands inside an OpenSandbox sandbox with the opensandbox-mcp tool command_run, and move files in and out with file_write and file_read. Use when the user asks to run, test or try code in a sandbox, container or isolated environment instead of on their own machine."
compatibility: "Needs the opensandbox-mcp MCP server, a running OpenSandbox server and a sandbox (see the opensandbox-server and opensandbox-sandboxes skills)."
license: MIT
metadata:
  version: 0.1.2
---

# Run code in an OpenSandbox sandbox

## Before you start

You need a `sandbox_id`. If you do not have one, follow the `opensandbox-sandboxes` skill to create
it (it sends you to `opensandbox-server` first if the server cannot be reached).

To run the project the user is working on, create the sandbox with that skill's "Put the user's
code in the sandbox": it mounts or uploads the current worktree at `/workspace`. Do not copy a
project file by file with `file_write`.

## Run code

1. **Put code in files with `file_write`** (`sandbox_id`, `path`, `content`), e.g. `/workspace/main.py`.
   Do not pass multi-line code through `command_run` with `echo` or heredocs: quoting breaks easily.
2. **Run it with `command_run`** (`sandbox_id`, `command`, optional `working_directory`). The command
   runs in a shell, so pipes and redirects work.
3. **Read the result:**
   - `exit_code`: 0 means success. **A failing command is not a tool error**: the tool call succeeds
     and `exit_code` is non-zero, with `error.name` `"CommandExecError"`. Always check `exit_code`.
   - `logs.stdout` and `logs.stderr`: lists of `{"text": ...}` entries, one per line.
   - `complete.execution_time_in_millis`: run time.

## When the sandbox cannot be reached

A connection error from `command_run` or a `file_*` tool (connection refused, timed out, host
unreachable) is not a failing command: there is no `exit_code`. If `sandbox_create` worked, the
server's API is fine but this machine cannot reach the sandbox's own address, which
`opensandbox-mcp` connects to directly. This happens with remote servers and only the server's
admin can fix it.

- Do not retry, and do not create another sandbox: it fails the same way and leaves more
  sandboxes running on the user's server.
- Tell the user that the sandbox's endpoint is not reachable from this machine and needs a
  server-side change (`references/server-address.md` in the `opensandbox-server` skill explains it).
- Ask whether to kill the sandbox you created.

## Long-running commands

Use `background: true` for installs, test suites, builds, servers, or anything that may take more
than about 30 seconds. `command_run` then returns at once with an `id`.

1. Poll `command_get_status` (`sandbox_id`, `execution_id`) until `running` is `false`. It then has
   `exit_code` and `error`.
2. Read output with `command_get_logs` (`sandbox_id`, `execution_id`). Pass back the returned
   `cursor` to get only new output. Empty `content` does not mean the command finished.
3. After `running` is `false`, read the logs once more with the last cursor.
4. To stop it: `command_interrupt`.

For a long job, check the sandbox expiry first and `sandbox_renew` if needed.

## Files

| Tool | Use |
|---|---|
| `file_write` / `file_read` | text files in and out; `file_read` takes `range_header` such as `"bytes=0-4095"` for big files |
| `file_search` | find files by pattern |
| `file_replace_contents` | edit a file in place |
| `file_create_directories`, `file_move`, `file_delete`, `file_delete_directories` | manage paths |

For large output, redirect it to a file in the command (`> /tmp/out.txt 2>&1`) and read only the
part you need.

## Safety

The sandbox keeps the code away from the user's machine. Do not copy the user's credentials, API
keys or private files into it unless the user asks for that. If `/workspace` is a mount of the
user's folder, commands there change the user's real files: do not delete or overwrite anything in
it that the task does not need.

## References

- [references/recipes.md](references/recipes.md): read for installing packages, running tests,
  cloning a repo, or starting a web server and reaching it.
