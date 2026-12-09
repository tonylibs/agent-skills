#!/usr/bin/env node
// Checks every plugin in plugins/ against the Agent Plugins format (plugin.json, mcp.json), every
// skill in plugins/<plugin>/skills/ against the Agent Skills format, and
// .claude-plugin/marketplace.json against the plugins that exist.
// Usage: npm run validate   (exit code 1 when any error is found)
import { access, readdir, readFile, stat } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { isDeepStrictEqual } from 'node:util';
import { parse as parseYaml } from 'yaml';
import {
  MCP_CONFIG,
  PLUGIN_MANIFEST,
  toClaudeMcpServers,
  validateMcpConfig,
  validatePluginManifest,
} from './agent-plugin.mjs';

export const PLUGINS_DIR = 'plugins';
export const SKILLS_DIR = 'skills';
export const EVALS_DIR = 'evals';
export const TESTS_DIR = 'tests';
export const TRIGGERS_FILE = 'triggers.json';
export const MARKETPLACE_PATH = '.claude-plugin/marketplace.json';

export const NAME_PATTERN = /^[a-z0-9]+(-[a-z0-9]+)*$/;
export const MAX_NAME_LENGTH = 64;
export const MAX_DESCRIPTION_LENGTH = 1024;
export const MAX_COMPATIBILITY_LENGTH = 500;

const FRONTMATTER_PATTERN = /^---\r?\n([\s\S]*?)\r?\n---(?:\r?\n|$)/;
const PLACEHOLDER_PATTERN = /\bTODO\b/;
// PEP 723 inline script metadata, which `uv run` reads: "# /// script" ... "# ///"
const PEP723_PATTERN = /^# \/\/\/ script\r?$[\s\S]*?^# \/\/\/\r?$/m;

export const hasPep723Header = (source) => PEP723_PATTERN.test(source);

const isPlainObject = (value) => value !== null && typeof value === 'object' && !Array.isArray(value);
const report = (errors = [], warnings = []) => ({ errors, warnings });
const mergeReports = (reports) => report(
  reports.flatMap((r) => r.errors),
  reports.flatMap((r) => r.warnings),
);
const prefixed = (where, messages) => messages.map((m) => `${where}: ${m}`);

export function extractFrontmatter(markdown) {
  const match = FRONTMATTER_PATTERN.exec(markdown);
  if (!match) return { error: 'missing YAML frontmatter (--- ... ---) at the top of the file' };
  try {
    const data = parseYaml(match[1]);
    return isPlainObject(data) ? { data } : { error: 'frontmatter must be a YAML mapping' };
  } catch (err) {
    return { error: `invalid YAML in frontmatter: ${err.message}` };
  }
}

export function checkName(value, label) {
  if (typeof value !== 'string' || value.length === 0) return [`${label} must be a non-empty string`];
  return [
    ...(value.length > MAX_NAME_LENGTH ? [`${label} "${value}" exceeds ${MAX_NAME_LENGTH} characters`] : []),
    ...(NAME_PATTERN.test(value)
      ? []
      : [`${label} "${value}" must use lowercase letters, digits and single hyphens, with no hyphen at either end`]),
  ];
}

function checkDescription(value) {
  if (typeof value !== 'string' || value.trim().length === 0) return ['description must be a non-empty string'];
  return value.length > MAX_DESCRIPTION_LENGTH
    ? [`description exceeds ${MAX_DESCRIPTION_LENGTH} characters (${value.length})`]
    : [];
}

function checkOptionalFields(data) {
  const compatibilityOk = data.compatibility === undefined
    || (typeof data.compatibility === 'string' && data.compatibility.length <= MAX_COMPATIBILITY_LENGTH);
  return [
    ...(compatibilityOk ? [] : [`compatibility must be a string of at most ${MAX_COMPATIBILITY_LENGTH} characters`]),
    ...(data.metadata === undefined || isPlainObject(data.metadata) ? [] : ['metadata must be a mapping']),
    ...(data.license === undefined || (typeof data.license === 'string' && data.license.trim())
      ? []
      : ['license must be a non-empty string']),
  ];
}

// skillPath is the skill folder relative to the repo root, e.g. "plugins/a/skills/b".
export function validateSkillFrontmatter(data, skillPath) {
  const dirName = path.posix.basename(skillPath);
  const nameMismatch = typeof data.name === 'string' && data.name !== dirName
    ? [`name "${data.name}" must match its folder name "${dirName}"`]
    : [];
  const errors = [
    ...checkName(data.name, 'name'),
    ...nameMismatch,
    ...checkDescription(data.description),
    ...checkOptionalFields(data),
  ];
  const warnings = typeof data.description === 'string' && PLACEHOLDER_PATTERN.test(data.description)
    ? ['description still contains TODO']
    : [];
  const where = `${skillPath}/SKILL.md`;
  return report(prefixed(where, errors), prefixed(where, warnings));
}

// "./skills/a/" -> "skills/a"; "./" -> ""
function normalizeRelative(p) {
  const normalized = path.posix.normalize(p.replace(/\\/g, '/')).replace(/\/+$/, '');
  return normalized === '.' ? '' : normalized.replace(/^\.\//, '');
}

const isSafeRelativePath = (p) => p.startsWith('./') && !p.replace(/\\/g, '/').split('/').includes('..');

function checkEntrySkills(entry, label, plugin) {
  if (entry.skills === undefined) return [];
  if (!Array.isArray(entry.skills) || entry.skills.some((s) => typeof s !== 'string')) {
    return [`${label}: skills must be an array of paths`];
  }
  const known = new Set(plugin.skills);
  return entry.skills.flatMap((s) => {
    if (!isSafeRelativePath(s)) return [`${label}: skill path "${s}" must start with "./" and must not contain ".."`];
    return known.has(normalizeRelative(path.posix.join(plugin.dir, s)))
      ? []
      : [`${label}: skill path "${s}" is not a skill folder in ${plugin.dir}/${SKILLS_DIR}/`];
  });
}

// Claude Code reads MCP servers from the marketplace entry; they must say what mcp.json says.
function checkEntryMcp(entry, label, plugin) {
  if (plugin.claudeMcpServers === null) return []; // mcp.json is invalid and already reported
  return isDeepStrictEqual(entry.mcpServers ?? {}, plugin.claudeMcpServers ?? {})
    ? []
    : [`${label}: mcpServers must match ${plugin.dir}/${MCP_CONFIG}: ${JSON.stringify(plugin.claudeMcpServers ?? {})}`];
}

function checkLocalEntry(entry, label, pluginsByDir) {
  const plugin = pluginsByDir.get(normalizeRelative(entry.source));
  if (!plugin) return [`${label}: source "${entry.source}" is not a plugin folder in ${PLUGINS_DIR}/`];
  return [
    ...(entry.name === plugin.name ? [] : [`${label}: name must match ${plugin.dir}/${PLUGIN_MANIFEST} ("${plugin.name}")`]),
    ...checkEntrySkills(entry, label, plugin),
    ...checkEntryMcp(entry, label, plugin),
  ];
}

function validatePluginEntry(entry, index, pluginsByDir) {
  if (!isPlainObject(entry)) return report([`plugins[${index}] must be an object`]);
  const label = `plugins[${index}] (${entry.name ?? 'unnamed'})`;
  const nameErrors = checkName(entry.name, `${label} name`);
  const warnings = typeof entry.description === 'string' && PLACEHOLDER_PATTERN.test(entry.description)
    ? [`${label}: description still contains TODO`]
    : [];
  if (isPlainObject(entry.source)) return report(nameErrors, warnings); // remote source (github, url, ...)
  if (typeof entry.source !== 'string' || !isSafeRelativePath(entry.source)) {
    return report([...nameErrors, `${label}: source path must start with "./" and must not contain ".."`], warnings);
  }
  return report([...nameErrors, ...checkLocalEntry(entry, label, pluginsByDir)], warnings);
}

const localEntries = (entries) => entries.filter((p) => isPlainObject(p) && typeof p.source === 'string');

// An entry without a skills list loads every skill in its plugin's skills/ folder.
function listedSkillPaths(entries, pluginsByDir) {
  return new Set(localEntries(entries).flatMap((entry) => {
    const sourceDir = normalizeRelative(entry.source);
    if (!Array.isArray(entry.skills)) return pluginsByDir.get(sourceDir)?.skills ?? [];
    return entry.skills.map((s) => normalizeRelative(path.posix.join(sourceDir || '.', s)));
  }));
}

function findDuplicates(values) {
  return [...new Set(values.filter((v, i) => values.indexOf(v) !== i))];
}

function unlistedWarnings(entries, plugins, pluginsByDir) {
  const sources = new Set(localEntries(entries).map((p) => normalizeRelative(p.source)));
  const listed = listedSkillPaths(entries, pluginsByDir);
  return [
    ...plugins
      .filter((p) => !sources.has(p.dir))
      .map((p) => `${p.dir} has no entry, so Claude Code users cannot install it`),
    ...plugins
      .flatMap((p) => p.skills)
      .filter((s) => !listed.has(s))
      .map((s) => `${s} is not listed in any plugin entry, so Claude Code users cannot install it`),
  ];
}

// plugins: [{ dir, name, skills: [skill paths], claudeMcpServers }] as loadPlugin returns them.
export function validateMarketplace(marketplace, plugins) {
  const prefix = (r) => report(prefixed(MARKETPLACE_PATH, r.errors), prefixed(MARKETPLACE_PATH, r.warnings));
  if (!isPlainObject(marketplace)) return prefix(report(['must be a JSON object']));
  const headerErrors = [
    ...checkName(marketplace.name, 'name'),
    ...(typeof marketplace.owner?.name === 'string' && marketplace.owner.name ? [] : ['owner.name is required']),
  ];
  if (!Array.isArray(marketplace.plugins)) return prefix(report([...headerErrors, 'plugins must be an array']));

  const pluginsByDir = new Map(plugins.map((p) => [p.dir, p]));
  const entryReports = marketplace.plugins.map((entry, i) => validatePluginEntry(entry, i, pluginsByDir));
  const duplicateErrors = findDuplicates(marketplace.plugins.map((p) => p?.name).filter(Boolean))
    .map((name) => `duplicate plugin name "${name}"`);
  const warnings = unlistedWarnings(marketplace.plugins, plugins, pluginsByDir);
  return prefix(mergeReports([report([...headerErrors, ...duplicateErrors], warnings), ...entryReports]));
}

async function listDirs(dir) {
  try {
    const entries = await readdir(dir, { withFileTypes: true });
    return entries.filter((e) => e.isDirectory()).map((e) => e.name).sort();
  } catch (err) {
    if (err.code === 'ENOENT') return [];
    throw err;
  }
}

async function exists(p) {
  try {
    await access(p);
    return true;
  } catch {
    return false;
  }
}

// Reads a JSON file. Returns { missing: true }, { error } or { data }.
async function readJson(file) {
  let text;
  try {
    text = await readFile(file, 'utf8');
  } catch (err) {
    if (err.code === 'ENOENT') return { missing: true };
    throw err;
  }
  try {
    return { data: JSON.parse(text) };
  } catch (err) {
    return { error: `invalid JSON (${err.message})` };
  }
}

async function loadManifest(rootDir, dir, dirName) {
  const { missing, error, data } = await readJson(path.join(rootDir, dir, PLUGIN_MANIFEST));
  if (missing) return { name: dirName, errors: [`${dir}: missing ${PLUGIN_MANIFEST}`] };
  const where = `${dir}/${PLUGIN_MANIFEST}`;
  if (error) return { name: dirName, errors: [`${where}: ${error}`] };
  const errors = prefixed(where, validatePluginManifest(data, dirName));
  const warnings = typeof data?.description === 'string' && PLACEHOLDER_PATTERN.test(data.description)
    ? [`${where}: description still contains TODO`]
    : [];
  return { name: typeof data?.name === 'string' ? data.name : dirName, errors, warnings };
}

// claudeMcpServers: the Claude Code form of mcp.json; undefined when there is no mcp.json and
// null when it is invalid.
async function loadMcp(rootDir, dir) {
  const { missing, error, data } = await readJson(path.join(rootDir, dir, MCP_CONFIG));
  if (missing) return { claudeMcpServers: undefined, errors: [] };
  const where = `${dir}/${MCP_CONFIG}`;
  if (error) return { claudeMcpServers: null, errors: [`${where}: ${error}`] };
  const schemaErrors = validateMcpConfig(data);
  if (schemaErrors.length > 0) return { claudeMcpServers: null, errors: prefixed(where, schemaErrors) };
  const { servers, errors } = toClaudeMcpServers(data.mcpServers);
  return { claudeMcpServers: errors.length > 0 ? null : servers, errors: prefixed(where, errors) };
}

async function isFile(p) {
  try {
    return (await stat(p)).isFile();
  } catch (err) {
    if (err.code === 'ENOENT' || err.code === 'ENOTDIR') return false;
    throw err;
  }
}

// Agent Plugins §7.1: a skill is an immediate child of skills/ that holds a SKILL.md file.
// Symlinked folders count too; other child folders are not skills.
async function listSkillDirs(skillsDir) {
  let entries;
  try {
    entries = await readdir(skillsDir, { withFileTypes: true });
  } catch (err) {
    if (err.code === 'ENOENT') return { skills: [], others: [] };
    throw err;
  }
  const candidates = entries.filter((e) => e.isDirectory() || e.isSymbolicLink()).map((e) => e.name).sort();
  const hasSkillMd = await Promise.all(candidates.map((name) => isFile(path.join(skillsDir, name, 'SKILL.md'))));
  return {
    skills: candidates.filter((_, i) => hasSkillMd[i]),
    others: candidates.filter((_, i) => !hasSkillMd[i]),
  };
}

export async function loadPlugin(rootDir, dirName) {
  const dir = `${PLUGINS_DIR}/${dirName}`;
  const skillsDir = `${dir}/${SKILLS_DIR}`;
  const [manifest, mcp, { skills, others }, hasLicense] = await Promise.all([
    loadManifest(rootDir, dir, dirName),
    loadMcp(rootDir, dir),
    listSkillDirs(path.join(rootDir, skillsDir)),
    exists(path.join(rootDir, dir, 'LICENSE')),
  ]);
  return {
    plugin: {
      dir,
      name: manifest.name,
      skills: skills.map((s) => `${skillsDir}/${s}`),
      claudeMcpServers: mcp.claudeMcpServers,
    },
    report: report(
      [...manifest.errors, ...mcp.errors],
      [
        ...(manifest.warnings ?? []),
        ...(hasLicense ? [] : [`${dir}: no LICENSE; a plugin is installed on its own`]),
        ...others.map((o) => `${skillsDir}/${o}: no SKILL.md, so agents do not load it as a skill`),
      ],
    ),
  };
}

// Only called for folders listSkillDirs found a SKILL.md in.
async function validateSkillDir(rootDir, skillPath) {
  const markdown = await readFile(path.join(rootDir, skillPath, 'SKILL.md'), 'utf8');
  const { data, error } = extractFrontmatter(markdown);
  return error
    ? report([`${skillPath}/SKILL.md: ${error}`])
    : validateSkillFrontmatter(data, skillPath);
}

// Every scripts/*.py the agent runs needs a PEP 723 header. Files starting with "_" are
// helper modules imported by those scripts, so they are skipped.
async function checkPythonScripts(rootDir, skillPath) {
  let entries;
  try {
    entries = await readdir(path.join(rootDir, skillPath, 'scripts'), { withFileTypes: true });
  } catch (err) {
    if (err.code === 'ENOENT') return report();
    throw err;
  }
  const runnable = entries.filter((e) => e.isFile() && e.name.endsWith('.py') && !e.name.startsWith('_'));
  const missing = await Promise.all(runnable.map(async (e) => {
    const source = await readFile(path.join(rootDir, skillPath, 'scripts', e.name), 'utf8');
    return hasPep723Header(source) ? null : e.name;
  }));
  return report(missing
    .filter(Boolean)
    .map((name) => `${skillPath}/scripts/${name}: missing PEP 723 header (# /// script ... # ///)`));
}

// Installs copy the whole skill folder, so tests kept inside it would ship to every user.
async function checkNoTestsFolder(rootDir, skillPath) {
  if (!await exists(path.join(rootDir, skillPath, 'tests'))) return report();
  const skillName = path.posix.basename(skillPath);
  return report([`${skillPath}/tests: installs would ship it; move the tests to ${TESTS_DIR}/${skillName}/`]);
}

async function checkEvalsExist(rootDir, skillPath) {
  const evalPath = `${EVALS_DIR}/${path.posix.basename(skillPath)}/${TRIGGERS_FILE}`;
  return await exists(path.join(rootDir, evalPath))
    ? report()
    : report([], [`${skillPath}: no trigger evals at ${evalPath}`]);
}

// tests/<skill>/ and evals/<skill>/ are keyed by skill name, so names must be unique repo-wide.
function checkUniqueSkillNames(skillPaths) {
  return report(findDuplicates(skillPaths.map((s) => path.posix.basename(s)))
    .map((name) => `skill name "${name}" is used by more than one plugin`));
}

async function validateMarketplaceFile(rootDir, plugins) {
  const { missing, error, data } = await readJson(path.join(rootDir, MARKETPLACE_PATH));
  if (missing) return report([`${MARKETPLACE_PATH}: file is missing`]);
  if (error) return report([`${MARKETPLACE_PATH}: ${error}`]);
  return validateMarketplace(data, plugins);
}

const validateSkill = async (rootDir, skillPath) => mergeReports(await Promise.all([
  validateSkillDir(rootDir, skillPath),
  checkPythonScripts(rootDir, skillPath),
  checkNoTestsFolder(rootDir, skillPath),
  checkEvalsExist(rootDir, skillPath),
]));

export async function validateRepo(rootDir) {
  const loaded = await Promise.all(
    (await listDirs(path.join(rootDir, PLUGINS_DIR))).map((d) => loadPlugin(rootDir, d)),
  );
  const plugins = loaded.map((l) => l.plugin);
  const skillPaths = plugins.flatMap((p) => p.skills);
  const reports = await Promise.all([
    ...loaded.map((l) => l.report),
    ...skillPaths.map((s) => validateSkill(rootDir, s)),
    checkUniqueSkillNames(skillPaths),
    validateMarketplaceFile(rootDir, plugins),
  ]);
  return mergeReports(reports);
}

async function main() {
  const rootDir = path.resolve(fileURLToPath(import.meta.url), '../..');
  const { errors, warnings } = await validateRepo(rootDir);
  warnings.forEach((w) => console.warn(`warning: ${w}`));
  errors.forEach((e) => console.error(`error: ${e}`));
  const summary = errors.length > 0
    ? `${errors.length} error(s), ${warnings.length} warning(s)`
    : `valid, ${warnings.length} warning(s)`;
  console.log(summary);
  process.exitCode = errors.length > 0 ? 1 : 0;
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main().catch((err) => {
    console.error(err);
    process.exitCode = 1;
  });
}
