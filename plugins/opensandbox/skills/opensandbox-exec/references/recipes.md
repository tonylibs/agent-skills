# Recipes

All examples are `command_run` calls on an existing sandbox. Use `background: true` for the slow ones.

## Python

```
file_write  path=/workspace/main.py  content=<code>
command_run command="python main.py"  working_directory=/workspace
```

Install packages first (background for big ones): `pip install --quiet requests pandas`.
Run tests: `python -m pytest -q` with `working_directory=/workspace`.

## Node.js (image `node:22`)

```
file_write  path=/workspace/index.js  content=<code>
command_run command="node index.js"  working_directory=/workspace
```

Packages: `npm install --silent <pkg>` in `/workspace`.

## Shell tools on a slim image

`python:3.11` and `node:22` are Debian based: `apt-get update -qq && apt-get install -y -qq <pkg>`
(background). Alpine images use `apk add --no-cache <pkg>`.

## Clone and test a repository

```
command_run background=true command="git clone --depth 1 <url> /workspace/repo && cd /workspace/repo && pip install -q -e . && python -m pytest -q > /tmp/test.log 2>&1; echo exit=$?"
```

Poll `command_get_status`, then `file_read path=/tmp/test.log` (use `range_header` if it is long).
This gets the pushed default branch; add `--branch <name>` for another. For the user's local code,
with unpushed work, use `--workspace` of the `opensandbox-sandboxes` skill instead.
Only clone URLs the user gave you; ask before using credentials for private repositories.

## Web server inside the sandbox

```
command_run background=true command="python -m http.server 8000"  working_directory=/workspace
sandbox_get_endpoint port=8000
```

The endpoint result gives the address to reach it from the user's machine. Stop the server with
`command_interrupt` when done.
