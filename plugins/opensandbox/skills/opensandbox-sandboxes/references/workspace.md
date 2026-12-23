# The user's code in the sandbox

`scripts/create_build_sandbox.py --workspace DIR` puts a local folder, usually the current git
worktree, at `/workspace`. By default it mounts the folder when it can and uploads it otherwise.

## How `auto` decides

1. The server is not on this machine (its address is not `localhost` or a loopback address):
   upload. A remote server would look for the path on its own disk.
2. The script asks the server for a sandbox with the folder mounted, writable. There is no API to
   ask first; the server refuses the request before it creates anything when the folder is not
   under `[storage] allowed_host_paths`. That list is empty by default, which refuses every
   folder. Refused: upload.
3. The mount can still show another folder, for example when `localhost` is a tunnel. The script
   puts a temporary marker file in the folder and looks for it in the sandbox. Not there: it
   deletes that sandbox, creates another and uploads.

The output says which one happened, and why a mount was not used (`mount not used: ...`). Any
other error fails the create; it does not lead to an upload. On a refused mount the SDK also logs
"Failed to create sandbox"; ignore that line when a `sandbox_id` follows.

| Option | Use |
|---|---|
| `--workspace DIR` | the folder; `.` for the current one. The home folder and its parents are refused |
| `--workspace-mode mount` | mount or fail |
| `--workspace-mode upload` | never mount |
| `--include-sensitive` | also upload files whose names suggest credentials |

## Allowing the mount (the user does this)

In the config file of the OpenSandbox server, then restart it:

```toml
[storage]
allowed_host_paths = ["/home/me/projects"]
```

Name the folder that holds the user's projects, not the whole disk. On Windows with a server that
runs natively: `["C:/Users/me/projects"]`. The server's own example config says an empty list allows every
path; in version 1.3 it refuses every path. Do not edit the server's config or restart it
yourself; an upload works without this.

## Mounted: what to know

- **Changes are live in both directions.** An edit on either side is there at once. A build in the sandbox can
  change or delete the user's files, including uncommitted work.
- **The sandbox sees the whole folder**, with ignored files such as `.env`, and in a normal clone
  the `.git` folder, whose hooks run on the user's machine.
- **`git` does not work in a linked worktree**: its `.git` is a file that points to the main clone,
  outside the mount. Run `git` commands on the user's machine.
- **Dependency folders hold files for one operating system.** `node_modules` or `.venv` from macOS
  or Windows does not work in a Linux sandbox, and an install there breaks the user's copy. Cover
  each one with a folder of the cache volume, named after the project:
  `--cache-mount /workspace/node_modules=workspace/<project>/node_modules`. Docker creates an
  empty `node_modules` in the user's folder if there is none.
- Files that a root process in the sandbox creates belong to root on a Linux host.

## Uploaded: what to know

- **It is a snapshot** of tracked files, with uncommitted edits, plus untracked files that are not
  ignored. After an edit on the user's machine, send it again:

  ```bash
  uv run <this-skill-folder>/scripts/upload_workspace.py --sandbox-id <id> --workspace <dir>
  ```

  This replaces every uploaded file, so edits made to them in the sandbox are lost. Files that are gone
  locally are removed; build output and installed dependencies stay. Repeat `--include-sensitive`
  if the first upload had it, or those files are removed too.
- It also works on a sandbox from `sandbox_create`, if `/workspace` is empty or missing. It
  refuses a `/workspace` it did not upload, because that can be a mount.
- **Nothing comes back by itself.** Get results with `file_read`.
- **Left out:** ignored files, submodules, nested repositories, and files whose names suggest
  credentials, such as `.env`, `*.pem`, `secrets.yaml` or `id_rsa`. Tool settings such as `.npmrc`,
  `.yarnrc.yml` and `gradle.properties` are left out only when git does not track them. The
  output lists what was left out. The check knows common names and never looks at content, so it can miss
  a secret. Use `--include-sensitive` only when the user agrees.
- There is no `.git` in the sandbox. A build that reads the version from git needs another source.
- It needs `git` on this machine and `sh`, `tar`, `gzip` and `xargs` in the image.

## A pushed branch instead

`git clone --depth 1 --branch <branch> <url> /workspace` in the sandbox gets a branch that is
already pushed, with a working `git`. It has no local edits, and a private repository needs
credentials in the sandbox. Do not push a branch just for this unless the user asks.

## Windows

A clone with `core.autocrlf=true` has CRLF line endings, in the mount and in the upload. Shell
scripts such as `gradlew` then fail in Linux with `not found` or `\r`. The fix is a
`.gitattributes` line such as `gradlew text eol=lf`; suggest it to the user.
