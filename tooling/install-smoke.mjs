#!/usr/bin/env node
// Installs every plugin in .claude-plugin/marketplace.json into a throwaway project, the two ways
// README.md describes, and checks what lands there:
//   copy:   each skill folder copied into .agents/skills/, as the skills CLI and by-hand installs do
//   plugin: `claude plugin marketplace add <this checkout>` + `claude plugin install --scope project`
// Every script in a skill's scripts/ must then run `--help` from the installed copy, which shows the
// folder stands alone. Claude Code gets its own CLAUDE_CONFIG_DIR inside the temp folder, so the
// run never touches ~/.claude.
// Needs `claude` and `uv` on PATH. Usage: npm run test:install [-- --keep]   (--keep leaves the temp folder)
import { spawnSync } from 'node:child_process';
import { realpathSync } from 'node:fs';
import { cp, mkdir, mkdtemp, readdir, readFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { isDeepStrictEqual } from 'node:util';

const MARKETPLACE_PATH = '.claude-plugin/marketplace.json';
const COPY_INSTALL_DIR = '.agents';
const COMMAND_TIMEOUT_MS = 5 * 60 * 1000;
const RM_RETRIES = 5;
const RM_RETRY_DELAY_MS = 200;
const CMD_SPECIAL = /["&|<>^%!]/;
const NEEDS_QUOTES = /[\s()]/;

const IS_WINDOWS = process.platform === 'win32';
const toPosix = (p) => p.split(path.sep).join('/');

export const skillDirs = (entry) => (entry.skills ?? []).map((s) => s.replace(/^\.\//, ''));

// Scripts the agent runs: <skillDir>/scripts/<name>.py, minus helper modules (leading _).
export const runnableScripts = (files, skillDir) => files.filter((f) => {
  const rest = f.startsWith(`${skillDir}/scripts/`) ? f.slice(skillDir.length + '/scripts/'.length) : null;
  return rest !== null && !rest.includes('/') && rest.endsWith('.py') && !rest.startsWith('_');
});

const isTestFile = (file) => file.split('/').includes('tests') || /^test_.*\.py$/.test(path.posix.basename(file));

// Files a git checkout would hold: a local run must not count Python bytecode as part of a skill.
export const isShippable = (file) => !file.split('/').includes('__pycache__') && !file.endsWith('.pyc');

// listed: the plugin's `claude plugin list --json` entry. files and sourceFiles: paths relative to
// its installPath and to the plugin's source folder, limited to the skill folders.
export function checkInstalledPlugin({ listed, entry, files, sourceFiles }) {
  const label = entry.name;
  if (!listed) return [`${label}: not in \`claude plugin list\` after install`];
  const expectedMcp = entry.mcpServers ?? {};
  const actualMcp = listed.mcpServers ?? {};
  return [
    ...(listed.enabled ? [] : [`${label}: installed but not enabled`]),
    ...(isDeepStrictEqual(actualMcp, expectedMcp) ? [] : [
      `${label}: MCP servers after install are ${JSON.stringify(actualMcp)}, marketplace entry has ${JSON.stringify(expectedMcp)}`,
    ]),
    ...sourceFiles
      .filter((f) => !files.includes(f))
      .map((f) => `${label}: ${f} is in the source but missing from the installed copy`),
    ...skillDirs(entry)
      .map((dir) => `${dir}/SKILL.md`)
      .filter((skillMd) => !files.includes(skillMd) && !sourceFiles.includes(skillMd))
      .map((skillMd) => `${label}: ${skillMd} missing from the installed copy`),
    ...files.filter(isTestFile).map((f) => `${label}: ${f} is a test file in the installed copy`),
  ];
}

// cmd.exe runs `claude` when npm installed it as a .cmd shim, so Windows commands go through a shell.
export function quoteWindowsArg(arg) {
  if (CMD_SPECIAL.test(arg)) throw new Error(`cannot pass ${JSON.stringify(arg)} through cmd.exe safely`);
  return arg === '' || NEEDS_QUOTES.test(arg) ? `"${arg}"` : arg;
}

function run(command, args, { cwd, env }) {
  const options = { cwd, env, encoding: 'utf8', timeout: COMMAND_TIMEOUT_MS };
  const result = IS_WINDOWS
    ? spawnSync([command, ...args].map(quoteWindowsArg).join(' '), { ...options, shell: true })
    : spawnSync(command, args, options);
  if (result.error) throw new Error(`${command} ${args.join(' ')}: ${result.error.message}`);
  return result;
}

function runOrThrow(command, args, opts) {
  const result = run(command, args, opts);
  if (result.status !== 0) {
    throw new Error(`${command} ${args.join(' ')} exited ${result.status}\n${result.stdout}${result.stderr}`);
  }
  return result.stdout;
}

async function listFiles(dir) {
  const entries = await readdir(dir, { recursive: true, withFileTypes: true });
  return entries
    .filter((e) => e.isFile())
    .map((e) => toPosix(path.relative(dir, path.join(e.parentPath, e.name))))
    .filter(isShippable);
}

// The plugin's files under its listed skill folders, as a git checkout would hold them.
async function listSkillFiles(pluginDir, entry) {
  const files = await listFiles(pluginDir);
  return files.filter((f) => skillDirs(entry).some((dir) => f.startsWith(`${dir}/`)));
}

// Runs each script of each skill with --help from baseDir, the installed copy; returns errors.
async function checkScriptsRun(label, baseDir, dirs, ctx) {
  const files = await listFiles(baseDir);
  return dirs.flatMap((dir) => runnableScripts(files, dir).map((script) => {
    const result = run('uv', ['run', path.join(baseDir, script), '--help'], ctx);
    return result.status === 0 ? null : `${label}: ${script} --help exited ${result.status}\n${result.stderr}`;
  })).filter(Boolean);
}

async function checkCopyInstall(rootDir, marketplace, ctx) {
  const baseDir = path.join(ctx.cwd, COPY_INSTALL_DIR);
  const copyable = (src) => isShippable(toPosix(src));
  const errors = [];
  for (const entry of marketplace.plugins) {
    const dirs = skillDirs(entry);
    for (const dir of dirs) {
      await cp(path.join(rootDir, entry.source, dir), path.join(baseDir, dir), { recursive: true, filter: copyable });
    }
    errors.push(...await checkScriptsRun(`copy ${entry.name}`, baseDir, dirs, ctx));
  }
  return errors;
}

async function checkPluginInstall(rootDir, marketplace, ctx) {
  runOrThrow('claude', ['plugin', 'marketplace', 'add', rootDir, '--scope', 'project'], ctx);
  for (const entry of marketplace.plugins) {
    runOrThrow('claude', ['plugin', 'install', `${entry.name}@${marketplace.name}`, '--scope', 'project'], ctx);
  }
  const installed = JSON.parse(runOrThrow('claude', ['plugin', 'list', '--json'], ctx));
  const errors = [];
  for (const entry of marketplace.plugins) {
    const listed = installed.find((p) => p.id === `${entry.name}@${marketplace.name}`);
    const files = listed ? await listSkillFiles(listed.installPath, entry) : [];
    const sourceFiles = await listSkillFiles(path.join(rootDir, entry.source), entry);
    errors.push(...checkInstalledPlugin({ listed, entry, files, sourceFiles }));
    if (listed) errors.push(...await checkScriptsRun(`plugin ${entry.name}`, listed.installPath, skillDirs(entry), ctx));
  }
  return errors;
}

async function setUpProject(tempDir) {
  const projectDir = path.join(tempDir, 'project');
  const configDir = path.join(tempDir, 'claude-config');
  await Promise.all([mkdir(projectDir), mkdir(configDir)]);
  const env = {
    ...process.env,
    CLAUDE_CONFIG_DIR: configDir,
    CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC: '1',
    PYTHONDONTWRITEBYTECODE: '1',
  };
  const ctx = { cwd: projectDir, env };
  runOrThrow('git', ['init', '--quiet'], ctx);
  return ctx;
}

async function runRoutes(rootDir, marketplace, ctx) {
  const routes = [['copy', checkCopyInstall], ['plugin', checkPluginInstall]];
  let failed = false;
  for (const [name, check] of routes) {
    const errors = await check(rootDir, marketplace, ctx);
    errors.forEach((e) => console.error(`error: ${e}`));
    console.log(`${name} install: ${errors.length === 0 ? 'ok' : `${errors.length} error(s)`}`);
    failed ||= errors.length > 0;
  }
  return failed;
}

// A file still locked on Windows (antivirus, a child process) must not turn a pass into a failure.
async function removeTempDir(tempDir) {
  try {
    await rm(tempDir, { recursive: true, force: true, maxRetries: RM_RETRIES, retryDelay: RM_RETRY_DELAY_MS });
  } catch (err) {
    console.warn(`warning: could not remove ${tempDir}: ${err.message}`);
  }
}

async function main() {
  const rootDir = path.resolve(fileURLToPath(import.meta.url), '../..');
  const marketplace = JSON.parse(await readFile(path.join(rootDir, MARKETPLACE_PATH), 'utf8'));
  if (!(marketplace.plugins?.length > 0)) throw new Error(`${MARKETPLACE_PATH} lists no plugins to install`);
  const tempDir = await mkdtemp(path.join(tmpdir(), 'install-smoke-'));
  try {
    const failed = await runRoutes(rootDir, marketplace, await setUpProject(tempDir));
    process.exitCode = failed ? 1 : 0;
  } finally {
    if (process.argv.includes('--keep')) console.log(`kept ${tempDir}`);
    else await removeTempDir(tempDir);
  }
}

// realpath both sides: the ESM loader resolves symlinks in import.meta.url, argv[1] keeps them.
const isEntryPoint = () => Boolean(process.argv[1])
  && realpathSync(path.resolve(process.argv[1])) === realpathSync(fileURLToPath(import.meta.url));

if (isEntryPoint()) {
  main().catch((err) => {
    console.error(err.message ?? err);
    process.exitCode = 1;
  });
}
