#!/usr/bin/env node
// Creates plugins/<plugin>/skills/<name>/ from template/ and evals/<name>/triggers.json.
// When plugins/<plugin>/ does not exist yet it also creates the plugin: its Agent Plugins
// plugin.json, a copy of the repo LICENSE and an entry in .claude-plugin/marketplace.json.
// Usage: npm run new-skill -- <name> [--plugin <plugin>]   (the plugin defaults to <name>)
import { access, copyFile, cp, mkdir, readdir, readFile, rename, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { parseArgs } from 'node:util';
import { buildPluginManifest, PLUGIN_MANIFEST } from './agent-plugin.mjs';
import { checkName, EVALS_DIR, MARKETPLACE_PATH, PLUGINS_DIR, SKILLS_DIR, TRIGGERS_FILE } from './validate.mjs';

export const TEMPLATE_DIR = 'template';
export const TEMPLATE_FILE = 'SKILL.md.tmpl';
export const PLACEHOLDER_DESCRIPTION = 'TODO: describe what this plugin does and when to use it.';

const toJson = (value) => `${JSON.stringify(value, null, 2)}\n`;
const pluginSource = (plugin) => `./${PLUGINS_DIR}/${plugin}`;

export const toTitle = (name) => name
  .split('-')
  .map((word) => word.charAt(0).toUpperCase() + word.slice(1))
  .join(' ');

export const renderTemplate = (text, name) => text
  .replaceAll('{{name}}', name)
  .replaceAll('{{title}}', toTitle(name));

export function addPluginEntry(marketplace, plugin, skill) {
  if (marketplace.plugins.some((p) => p.name === plugin)) {
    throw new Error(`plugin "${plugin}" already exists in ${MARKETPLACE_PATH}`);
  }
  const entry = {
    name: plugin,
    description: PLACEHOLDER_DESCRIPTION,
    source: pluginSource(plugin),
    skills: [`./${SKILLS_DIR}/${skill}`],
  };
  return { ...marketplace, plugins: [...marketplace.plugins, entry] };
}

// An entry without a skills list already loads every skill in its plugin, so it is left alone.
export function addSkillToEntry(marketplace, plugin, skill) {
  if (!marketplace.plugins.some((entry) => entry.source === pluginSource(plugin))) {
    throw new Error(`${MARKETPLACE_PATH} has no entry for ${pluginSource(plugin)}; add one before adding skills to it`);
  }
  return {
    ...marketplace,
    plugins: marketplace.plugins.map((entry) => (entry.source === pluginSource(plugin) && Array.isArray(entry.skills)
      ? { ...entry, skills: [...entry.skills, `./${SKILLS_DIR}/${skill}`] }
      : entry)),
  };
}

export const buildTriggerEvals = (name) => ({
  skill: name,
  should_trigger: ['TODO: a prompt that should load this skill'],
  should_not_trigger: ['TODO: a similar prompt that should not load it'],
});

async function pathExists(p) {
  try {
    await access(p);
    return true;
  } catch {
    return false;
  }
}

// tests/<skill>/ and evals/<skill>/ are keyed by skill name, so it must be unused in every plugin.
async function skillNameTaken(rootDir, name) {
  const plugins = await readdir(path.join(rootDir, PLUGINS_DIR)).catch(() => []);
  const taken = await Promise.all(plugins.map((p) => pathExists(path.join(rootDir, PLUGINS_DIR, p, SKILLS_DIR, name))));
  return taken.some(Boolean);
}

async function createPluginFiles(rootDir, plugin, marketplace) {
  const pluginDir = path.join(rootDir, PLUGINS_DIR, plugin);
  await mkdir(pluginDir, { recursive: true });
  const manifest = buildPluginManifest({ name: plugin, description: PLACEHOLDER_DESCRIPTION, author: marketplace.owner?.name });
  await writeFile(path.join(pluginDir, PLUGIN_MANIFEST), toJson(manifest));
  const license = path.join(rootDir, 'LICENSE');
  if (await pathExists(license)) await copyFile(license, path.join(pluginDir, 'LICENSE'));
}

async function copySkillTemplate(rootDir, skillDir, name) {
  await cp(path.join(rootDir, TEMPLATE_DIR), skillDir, { recursive: true });
  const skillMdPath = path.join(skillDir, 'SKILL.md');
  await rename(path.join(skillDir, TEMPLATE_FILE), skillMdPath);
  await writeFile(skillMdPath, renderTemplate(await readFile(skillMdPath, 'utf8'), name));
}

export async function createSkill(rootDir, name, { plugin = name } = {}) {
  const nameErrors = [...checkName(name, 'skill name'), ...checkName(plugin, 'plugin name')];
  if (nameErrors.length > 0) throw new Error(nameErrors.join('; '));
  if (await skillNameTaken(rootDir, name)) throw new Error(`a skill named "${name}" already exists in ${PLUGINS_DIR}/`);

  // Build the new marketplace first so a duplicate plugin fails before any file is written.
  const marketplacePath = path.join(rootDir, MARKETPLACE_PATH);
  const marketplace = JSON.parse(await readFile(marketplacePath, 'utf8'));
  const isNewPlugin = !await pathExists(path.join(rootDir, PLUGINS_DIR, plugin));
  const updatedMarketplace = isNewPlugin
    ? addPluginEntry(marketplace, plugin, name)
    : addSkillToEntry(marketplace, plugin, name);

  if (isNewPlugin) await createPluginFiles(rootDir, plugin, marketplace);
  const skillDir = path.join(rootDir, PLUGINS_DIR, plugin, SKILLS_DIR, name);
  await copySkillTemplate(rootDir, skillDir, name);

  const evalDir = path.join(rootDir, EVALS_DIR, name);
  await mkdir(evalDir, { recursive: true });
  await writeFile(path.join(evalDir, TRIGGERS_FILE), toJson(buildTriggerEvals(name)));
  await writeFile(marketplacePath, toJson(updatedMarketplace));
  return skillDir;
}

async function main() {
  const { positionals, values } = parseArgs({ allowPositionals: true, options: { plugin: { type: 'string' } } });
  const [name] = positionals;
  if (!name) {
    console.error('usage: npm run new-skill -- <name> [--plugin <plugin>]');
    process.exitCode = 1;
    return;
  }
  const rootDir = path.resolve(fileURLToPath(import.meta.url), '../..');
  const skillDir = await createSkill(rootDir, name, { plugin: values.plugin ?? name });
  console.log(`created ${path.relative(rootDir, skillDir)}: fill in the TODOs in SKILL.md, ${EVALS_DIR}/${name}/${TRIGGERS_FILE}, `
    + `its plugin's ${PLUGIN_MANIFEST} and ${MARKETPLACE_PATH}`);
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main().catch((err) => {
    console.error(`error: ${err.message}`);
    process.exitCode = 1;
  });
}
