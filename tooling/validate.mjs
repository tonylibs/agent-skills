#!/usr/bin/env node
// Checks every skill in skills/ against the Agent Skills format and checks
// .claude-plugin/marketplace.json against the skills that exist.
// Usage: npm run validate   (exit code 1 when any error is found)
import { access, readdir, readFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { parse as parseYaml } from 'yaml';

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

export function validateSkillFrontmatter(data, dirName) {
  const where = `${SKILLS_DIR}/${dirName}/SKILL.md`;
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
  return report(errors.map((e) => `${where}: ${e}`), warnings.map((w) => `${where}: ${w}`));
}

// "./skills/a/" -> "skills/a"; "./" -> ""
function normalizeRelative(p) {
  const normalized = path.posix.normalize(p.replace(/\\/g, '/')).replace(/\/+$/, '');
  return normalized === '.' ? '' : normalized.replace(/^\.\//, '');
}

const isSafeRelativePath = (p) => p.startsWith('./') && !p.replace(/\\/g, '/').split('/').includes('..');

function checkPluginSkills(entry, label, knownSkills) {
  const sourceDir = normalizeRelative(entry.source);
  if (entry.skills === undefined) {
    return sourceDir === ''
      ? [`${label}: a plugin whose source is the repo root must list its skills, or it loads every skill in ${SKILLS_DIR}/`]
      : [];
  }
  if (!Array.isArray(entry.skills) || entry.skills.some((s) => typeof s !== 'string')) {
    return [`${label}: skills must be an array of paths`];
  }
  return entry.skills
    .filter((s) => !knownSkills.has(normalizeRelative(path.posix.join(sourceDir || '.', s))))
    .map((s) => `${label}: skill path "${s}" is not a skill folder in ${SKILLS_DIR}/`);
}

function validatePluginEntry(entry, index, knownSkills) {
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
  return report([...nameErrors, ...checkPluginSkills(entry, label, knownSkills)], warnings);
}

function listedSkillPaths(plugins) {
  return new Set(plugins
    .filter((p) => isPlainObject(p) && typeof p.source === 'string' && Array.isArray(p.skills))
    .flatMap((p) => p.skills.map((s) => normalizeRelative(path.posix.join(normalizeRelative(p.source) || '.', s)))));
}

function findDuplicates(values) {
  return [...new Set(values.filter((v, i) => values.indexOf(v) !== i))];
}

export function validateMarketplace(marketplace, skillPaths) {
  const prefix = (r) => report(r.errors.map((e) => `${MARKETPLACE_PATH}: ${e}`), r.warnings.map((w) => `${MARKETPLACE_PATH}: ${w}`));
  if (!isPlainObject(marketplace)) return prefix(report(['must be a JSON object']));
  const headerErrors = [
    ...checkName(marketplace.name, 'name'),
    ...(typeof marketplace.owner?.name === 'string' && marketplace.owner.name ? [] : ['owner.name is required']),
  ];
  if (!Array.isArray(marketplace.plugins)) return prefix(report([...headerErrors, 'plugins must be an array']));

  const knownSkills = new Set(skillPaths);
  const pluginReports = marketplace.plugins.map((entry, i) => validatePluginEntry(entry, i, knownSkills));
  const duplicateErrors = findDuplicates(marketplace.plugins.map((p) => p?.name).filter(Boolean))
    .map((name) => `duplicate plugin name "${name}"`);
  const listed = listedSkillPaths(marketplace.plugins);
  const unlistedWarnings = skillPaths
    .filter((s) => !listed.has(s))
    .map((s) => `${s} is not listed in any plugin, so Claude Code users cannot install it`);

  return prefix(mergeReports([report([...headerErrors, ...duplicateErrors], unlistedWarnings), ...pluginReports]));
}

async function listSkillDirs(rootDir) {
  try {
    const entries = await readdir(path.join(rootDir, SKILLS_DIR), { withFileTypes: true });
    return entries.filter((e) => e.isDirectory()).map((e) => e.name).sort();
  } catch (err) {
    if (err.code === 'ENOENT') return [];
    throw err;
  }
}

async function validateSkillDir(rootDir, dirName) {
  let markdown;
  try {
    markdown = await readFile(path.join(rootDir, SKILLS_DIR, dirName, 'SKILL.md'), 'utf8');
  } catch (err) {
    if (err.code === 'ENOENT') return report([`${SKILLS_DIR}/${dirName}: missing SKILL.md`]);
    throw err;
  }
  const { data, error } = extractFrontmatter(markdown);
  return error
    ? report([`${SKILLS_DIR}/${dirName}/SKILL.md: ${error}`])
    : validateSkillFrontmatter(data, dirName);
}

// Every scripts/*.py the agent runs needs a PEP 723 header. Files starting with "_" are
// helper modules imported by those scripts, so they are skipped.
async function checkPythonScripts(rootDir, dirName) {
  const scriptsDir = path.join(rootDir, SKILLS_DIR, dirName, 'scripts');
  let entries;
  try {
    entries = await readdir(scriptsDir, { withFileTypes: true });
  } catch (err) {
    if (err.code === 'ENOENT') return report();
    throw err;
  }
  const runnable = entries.filter((e) => e.isFile() && e.name.endsWith('.py') && !e.name.startsWith('_'));
  const missing = await Promise.all(runnable.map(async (e) => {
    const source = await readFile(path.join(scriptsDir, e.name), 'utf8');
    return hasPep723Header(source) ? null : e.name;
  }));
  return report(missing
    .filter(Boolean)
    .map((name) => `${SKILLS_DIR}/${dirName}/scripts/${name}: missing PEP 723 header (# /// script ... # ///)`));
}

// Installs copy the whole skill folder, so tests kept inside it would ship to every user.
async function checkNoTestsFolder(rootDir, dirName) {
  try {
    await access(path.join(rootDir, SKILLS_DIR, dirName, 'tests'));
  } catch {
    return report();
  }
  return report([`${SKILLS_DIR}/${dirName}/tests: installs would ship it; move the tests to ${TESTS_DIR}/${dirName}/`]);
}

async function checkEvalsExist(rootDir, dirName) {
  const evalPath = `${EVALS_DIR}/${dirName}/${TRIGGERS_FILE}`;
  try {
    await access(path.join(rootDir, evalPath));
    return report();
  } catch {
    return report([], [`${SKILLS_DIR}/${dirName}: no trigger evals at ${evalPath}`]);
  }
}

async function validateMarketplaceFile(rootDir, skillPaths) {
  let text;
  try {
    text = await readFile(path.join(rootDir, MARKETPLACE_PATH), 'utf8');
  } catch (err) {
    if (err.code === 'ENOENT') return report([`${MARKETPLACE_PATH}: file is missing`]);
    throw err;
  }
  try {
    return validateMarketplace(JSON.parse(text), skillPaths);
  } catch (err) {
    if (err instanceof SyntaxError) return report([`${MARKETPLACE_PATH}: invalid JSON (${err.message})`]);
    throw err;
  }
}

export async function validateRepo(rootDir) {
  const skillDirs = await listSkillDirs(rootDir);
  const reports = await Promise.all([
    ...skillDirs.map((d) => validateSkillDir(rootDir, d)),
    ...skillDirs.map((d) => checkPythonScripts(rootDir, d)),
    ...skillDirs.map((d) => checkNoTestsFolder(rootDir, d)),
    validateMarketplaceFile(rootDir, skillDirs.map((d) => `${SKILLS_DIR}/${d}`)),
    ...skillDirs.map((d) => checkEvalsExist(rootDir, d)),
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
