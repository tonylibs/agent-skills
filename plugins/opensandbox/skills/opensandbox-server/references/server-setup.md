# Setting up the OpenSandbox server

For the user, not the agent: the skills never install, configure or start the server. Do this once.
Checked against `opensandbox-server` 1.3; the
[configuration reference](https://github.com/opensandbox-group/OpenSandbox/blob/main/server/configuration.md)
has every setting.

## A server on this machine

Needs Docker, running, and [uv](https://docs.astral.sh/uv/).

1. **Create the config**, `~/.sandbox.toml`:

   ```
   uvx opensandbox-server init-config --example docker
   ```

2. **Edit these settings** in it; keep the rest:

   ```toml
   [server]
   api_key = "<a long random value>"

   [storage]
   allowed_host_paths = ["/home/me/projects"]   # Windows: ["C:/Users/me/projects"]

   [docker]
   publish_host = "127.0.0.1"
   ```

   | Setting | Why | If you skip it |
   |---|---|---|
   | `api_key` | only callers with the key can create sandboxes | the server asks you to type `YES` at each start, or needs `OPENSANDBOX_INSECURE_SERVER=YES` |
   | `allowed_host_paths` | lets a sandbox mount your project, so edits are live on both sides | your code is uploaded as a snapshot instead, and sent again after each edit |
   | `publish_host` | keeps sandbox ports on this machine | they are published on every network interface |

   Every folder under `allowed_host_paths` can be mounted **writable** in a sandbox. Name the folder
   that holds your projects, not your home folder or the whole disk. The comment in the example
   config says an empty list allows every path; the server refuses every path.

3. **Start it**, and leave it running:

   ```
   uvx opensandbox-server
   ```

4. **Give your agent the key.** Set `OPEN_SANDBOX_API_KEY` to the same value in the environment the
   agent starts from, then restart the agent. Never paste the key into the chat. A port other than
   8080 also needs `OPEN_SANDBOX_DOMAIN`; see [server-address.md](server-address.md).

5. **Check it:** ask your agent "is my OpenSandbox server ready?".

After a change to the config, restart the server.

## A remote server

Ask its admin for the address and a key, and set `OPEN_SANDBOX_DOMAIN` and `OPEN_SANDBOX_API_KEY`
as in [server-address.md](server-address.md). Two things differ from a local server:

- Each sandbox's own endpoint must be reachable from your machine, or commands fail although
  sandboxes are created.
- It cannot mount your folders. Your code is always uploaded.
