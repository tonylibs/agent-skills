# Build sandboxes with a persistent package cache

`scripts/create_build_sandbox.py` calls `SandboxSync.create` from the
[OpenSandbox Python SDK](https://open-sandbox.ai/sdks/python) with one named volume
(`pvc.claimName` = `--volume`, `createIfNotExists: true`, `deleteOnSandboxTermination: false`)
mounted at `/cache`, and sets every variable below. A tool the project does not use ignores its
variable, so one sandbox serves a project that mixes tools, such as a Gradle backend with an npm
frontend.

## Cache variables

| Tool | Variable | Value |
|---|---|---|
| Gradle (dependencies, wrapper) | `GRADLE_USER_HOME` | `/cache/gradle` |
| Maven 3.9+ | `MAVEN_ARGS` | `-Dmaven.repo.local=/cache/maven/repository` |
| Maven Wrapper (`mvnw`) | `MAVEN_USER_HOME` | `/cache/maven` |
| npm | `npm_config_cache` | `/cache/npm` |
| pnpm 11+ (packages, metadata) | `pnpm_config_store_dir`, `pnpm_config_cache_dir` | `/cache/pnpm-store`, `/cache/pnpm-cache` |
| Yarn 1 | `YARN_CACHE_FOLDER` | `/cache/yarn` |
| Yarn 2+ | `YARN_GLOBAL_FOLDER` | `/cache/yarn-berry` (cache in its `cache` folder) |
| Corepack (pnpm, Yarn binaries) | `COREPACK_HOME` | `/cache/corepack` |
| pip | `PIP_CACHE_DIR` | `/cache/pip` |
| uv | `UV_CACHE_DIR`, `UV_LINK_MODE` | `/cache/uv`, `copy` |
| Poetry | `POETRY_CACHE_DIR` | `/cache/poetry` |
| Go | `GOMODCACHE`, `GOCACHE` | `/cache/go/mod`, `/cache/go/build` |
| NuGet | `NUGET_PACKAGES` | `/cache/nuget` |
| Composer | `COMPOSER_CACHE_DIR` | `/cache/composer` |
| sbt, Mill (Coursier) | `COURSIER_CACHE` | `/cache/coursier` |

Only package caches persist. `--workspace` brings the project files; see
[workspace.md](workspace.md).

## Options

| Option | Default | Use |
|---|---|---|
| `--image` | required | image with the build tools |
| `--volume` | `build-cache` | volume name; lowercase letters, digits, inner hyphens |
| `--purpose` | `build` | metadata `purpose`, for `sandbox_list` |
| `--env NAME=VALUE` | | add or replace a variable; `NAME=` removes a cache variable; repeatable |
| `--cache-mount PATH=SUBDIR` | | also mount `SUBDIR` of the volume at `PATH`; repeatable |
| `--workspace DIR` | | put a local folder at `/workspace`; see [workspace.md](workspace.md) for this and its options |
| `--config FILE` | see [config-file.md](config-file.md) | sandbox config file: extra mounts, links, variables |
| `--cpu`, `--memory` | `2`, `4Gi` | resource limits |
| `--timeout` | `1800` | sandbox lifetime in seconds; renew with `sandbox_renew` |
| `--ready-timeout` | `120` | seconds for each API request and for the sandbox to become ready |
| `--domain` | `$OPEN_SANDBOX_DOMAIN`, then `localhost:8080` | server address: `host:port` or a URL |
| `--dry-run` | | print the create arguments and exit |

The SDK sends `$OPEN_SANDBOX_API_KEY` when set. If the sandbox does not become ready in time, the
SDK deletes it and the script exits 1. The SDK never resends a create request that may have
reached the server, so a lost response can leave a sandbox behind: the script then prints the
`sandbox_list` filter to find it. An invalid config file exits 2 before anything is created.

## Special cases

- **Cargo**: do not move `CARGO_HOME`; the `rust` image keeps its binaries there. Mount the
  registry and Git caches instead:
  `--cache-mount /usr/local/cargo/registry=cargo/registry --cache-mount /usr/local/cargo/git=cargo/git`
- **pnpm 10 and earlier** read `npm_config_*`, not `pnpm_config_*`. Add
  `--env npm_config_store_dir=/cache/pnpm-store --env npm_config_cache_dir=/cache/pnpm-cache`.
  npm then warns "Unknown env config" for each; the warning is harmless.
- **Yarn zero-installs** (committed `.yarn/cache`): add `--env YARN_CACHE_FOLDER=`.
- **Maven before 3.9** ignores `MAVEN_ARGS`: pass `-Dmaven.repo.local=/cache/maven/repository` to
  `mvn`.
- **The image sets one of these variables** for its own use: remove it with `--env NAME=`.

## Check that the cache works

Run the normal build once with network access, kill the sandbox, create a new one with the same
`--volume` and `--workspace`, and run the offline form:

| Tool | Offline build |
|---|---|
| Gradle | `./gradlew build --offline` |
| Maven | `./mvnw -o verify` |
| npm | `npm ci --offline` |
| pnpm | `pnpm install --offline --frozen-lockfile` |
| uv | `uv sync --offline` |
| Go | `GOPROXY=off go build ./...` |
| Cargo | `cargo build --offline` |

Yarn 2+, pip, Poetry, NuGet and Composer have no flag that forbids network use; compare the
download output of the first and second build instead.

## Limits

- One build at a time per volume: the Gradle and Maven caches are not safe for two builds writing
  at once. Give parallel builds different `--volume` names.
- The runtime creates the volume owned by root (Docker does). An image that builds as another
  user cannot write to it until the folders are made writable for that user.
- pnpm and uv copy packages from the volume instead of hardlinking them (another filesystem);
  installs work but are slower.
- The volume stays after every sandbox is gone. Removing it is up to the user, on the server's
  runtime (for Docker, `docker volume rm <name>` on the server's host); never remove it yourself
  unless the user asks and it is this machine's Docker.
