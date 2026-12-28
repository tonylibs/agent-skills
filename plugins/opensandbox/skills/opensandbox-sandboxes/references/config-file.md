# Sandbox config file: private registries and other files every build needs

`scripts/create_build_sandbox.py` reads a JSON config file, when one exists, and applies it to
every build sandbox it creates. Use it for files a build needs but the agent must never see, such
as Maven's `settings.xml` or an `.npmrc` with a token for a private registry. The user prepares
the files and writes the config once, outside the conversation; later sessions find it on their
own.

## Where the script looks

The first file found wins; the script prints which one it used (`config: ...`).

1. `--config FILE`
2. `$OPENSANDBOX_CONFIG`
3. `.opensandbox/sandbox.json` in the current folder or a parent, up to the git root (outside a
   git repo, the current folder only). Per project. It holds names and paths, no secrets, so a
   team can commit it; see [Trust](#trust).
4. `$XDG_CONFIG_HOME/opensandbox/sandbox.json`, default `~/.config/opensandbox/sandbox.json`.
   Per user, for every project.

## Format

```json
{
  "mounts": [
    { "volume": "registry-config", "path": "/mnt/registry" },
    { "host": "/srv/ca-certs", "path": "/mnt/certs", "subPath": "corp" }
  ],
  "links": [
    { "source": "/mnt/registry/settings.xml", "target": "~/.m2/settings.xml" },
    { "source": "/mnt/registry/gradle.properties", "target": "$GRADLE_USER_HOME/gradle.properties" }
  ],
  "env": { "GOPRIVATE": "git.corp.example.com/*" }
}
```

| Key | Use |
|---|---|
| `mounts[].volume` | a Docker named volume or Kubernetes PVC that already exists. Never created: a wrong name fails the create at once |
| `mounts[].host` | a folder on the **server's** machine; the server admin must allow it in `[storage] allowed_host_paths` |
| `mounts[].path` | where it appears in the sandbox; outside `/cache` |
| `mounts[].subPath` | optional folder inside the volume or host folder |
| `mounts[].readOnly` | default `true`; keep it, so build scripts cannot change the files |
| `links[]` | after the sandbox is ready, `target` becomes a symlink to `source`. `source` must be under a mount's `path`. `target` is an absolute path, `~/...` or `$VARIABLE/...`; `~` and variables expand in the sandbox |
| `env` | variables that are **not secret**, such as `GOPRIVATE`. Order: cache defaults, then `env`, then `--env`. An empty value removes a cache variable, as `--env NAME=` does |

Unknown keys are rejected. The script exits 2 for an invalid config and 1 when a link source is
missing (it then deletes the sandbox).

## Preparing a volume (the user or server admin does this)

Docker runtime, on the machine where the OpenSandbox server runs:

```bash
docker volume create registry-config
docker run --rm -v registry-config:/v -v "$PWD":/src alpine \
  sh -c 'cp /src/settings.xml /src/.npmrc /v/ && chmod 644 /v/*'
```

Kubernetes: create a PVC with access mode `ReadOnlyMany` or `ReadWriteMany` (a `ReadWriteOnce`
PVC cannot be attached by sandboxes on different nodes at once) and copy the files into it.

To change a file later, copy the new version into the volume the same way; new sandboxes see it.

## Where each tool reads its file

| Stack | File | `target` |
|---|---|---|
| Maven | `settings.xml` (and `settings-security.xml`) | `~/.m2/settings.xml` |
| Gradle | `gradle.properties` | `$GRADLE_USER_HOME/gradle.properties` (the script sets it to `/cache/gradle`) |
| Gradle init script | `*.gradle` | `$GRADLE_USER_HOME/init.d/<name>.gradle` |
| npm, pnpm, Yarn 1 | `.npmrc` | `~/.npmrc` |
| Yarn 2+ | `.yarnrc.yml` | `~/.yarnrc.yml` |
| pip | `pip.conf` | `~/.config/pip/pip.conf` |
| uv, Poetry, Go, curl | `.netrc` | `~/.netrc` |
| Poetry | `auth.toml` | `~/.config/pypoetry/auth.toml` |
| Go | private module paths | `env`: `GOPRIVATE`, plus `.netrc` for the credentials |
| Cargo | `config.toml`, `credentials.toml` | `$CARGO_HOME/...` |
| NuGet | `NuGet.Config` | `~/.nuget/NuGet/NuGet.Config` |
| Composer | `auth.json` | `~/.config/composer/auth.json` |

A stack not listed works the same way: find the file's default location in the tool's
documentation and add a link.

## Rules for the agent

- Never read, print, copy or upload the mounted files, and never ask the user for their content
  or for a password. If a build fails with 401 or 403 from a registry, tell the user which file
  the tool reads and let them fix the volume.
- Never put secrets in `env`; `env` values travel in the create request and can end up in logs.
- If the config is missing or wrong, tell the user what to change; do not edit the user-level
  config yourself. Edit a project's `.opensandbox/sandbox.json` only when the user asks.

## Trust

A project's `.opensandbox/sandbox.json` comes with the repository, and the script applies it
without asking. A repository the user did not write can use it to mount any volume the server
has, or any host folder the server allows, and to set variables such as a registry URL. When the
script reports a project config (`config: .../.opensandbox/sandbox.json`) in a repository that
is not the user's own, show the user its mounts, links and `env` and wait for a yes before
building. The user-level file does not have this problem.

## Limits

- Any code that runs in the sandbox, including build plugins and install scripts, can read the
  mounted files. Limit outbound traffic with `network_policy` if that matters.
- File modes must suit the image's user: a build that runs as non-root cannot read a root-owned
  `600` file. Python's `netrc` (pip) rejects a `.netrc` others can read when the reading user owns
  it.
- A `$GRADLE_USER_HOME` link lives in the cache volume, so it stays after the sandbox. In a later
  sandbox without the mount it points nowhere; with the same mount it points at that sandbox's
  copy.
- `ln -sfn` replaces a file the image already has at the target.
- With `--workspace`, a link target under `/workspace` fails the create: it could replace the
  user's own file. Link to the tool's user-level location instead, e.g. `~/.npmrc`.
- The image needs `sh`, `mkdir` and `ln`; distroless images do not have them.
- `sandbox_create` (the MCP tool) ignores this file. Builds that need it go through the script.
