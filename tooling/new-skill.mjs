#!/usr/bin/env node
// Creates skills/<name>/ from template/, adds evals/<name>/triggers.json and
// adds a plugin entry for the skill to .claude-plugin/marketplace.json.
// Usage: npm run new-skill -- <name>
import { access, cp, mkdir, readFile, rename, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { checkName, EVALS_DIR, MARKETPLACE_PATH, SKILLS_DIR, TRIGGERS_FILE } from './validate.mjs';

export const TEMPLATE_DIR = 'template';
export const TEMPLATE_FILE = 'SKILL.md.tmpl';
export const PLACEHOLDER_DESCRIPTION = 'TODO: describe what this skill does and when to use it.';

const toJson = (value) => `${JSON.stringify(value, null, 2)}\n`;

export const toTitle = (name) => name
  .split('-')
  .map((word) => word.charAt(0).toUpperCase() + word.slice(1))
  .join(' ');

export const renderTemplate = (text, name) => text
  .replaceAll('{{name}}', name)
  .replaceAll('{{title}}', toTitle(name));

export function addPluginEntry(marketplace, name) {
  if (marketplace.plugins.some((p) => p.name === name)) {
    throw new Error(`plugin "${name}" already exists in ${MARKETPLACE_PATH}`);
  }
  const entry = {
    name,
    description: PLACEHOLDER_DESCRIPTION,
    source: './',
    skills: [`./${SKILLS_DIR}/${name}`],
  };
  return { ...marketplace, plugins: [...marketplace.plugins, entry] };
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

export async function createSkill(rootDir, name) {
  const nameErrors = checkName(name, 'skill name');
  if (nameErrors.length > 0) throw new Error(nameErrors.join('; '));

  const skillDir = path.join(rootDir, SKILLS_DIR, name);
  if (await pathExists(skillDir)) throw new Error(`${SKILLS_DIR}/${name} already exists`);

  // Build the new marketplace first so a duplicate plugin fails before any file is written.
  const marketplacePath = path.join(rootDir, MARKETPLACE_PATH);
  const updatedMarketplace = addPluginEntry(JSON.parse(await readFile(marketplacePath, 'utf8')), name);

  await cp(path.join(rootDir, TEMPLATE_DIR), skillDir, { recursive: true });
  const templatePath = path.join(skillDir, TEMPLATE_FILE);
  const skillMdPath = path.join(skillDir, 'SKILL.md');
  await rename(templatePath, skillMdPath);
  await writeFile(skillMdPath, renderTemplate(await readFile(skillMdPath, 'utf8'), name));

  const evalDir = path.join(rootDir, EVALS_DIR, name);
  await mkdir(evalDir, { recursive: true });
  await writeFile(path.join(evalDir, TRIGGERS_FILE), toJson(buildTriggerEvals(name)));
  await writeFile(marketplacePath, toJson(updatedMarketplace));
  return skillDir;
}

async function main() {
  const name = process.argv[2];
  if (!name) {
    console.error('usage: npm run new-skill -- <name>');
    process.exitCode = 1;
    return;
  }
  const rootDir = path.resolve(fileURLToPath(import.meta.url), '../..');
  const skillDir = await createSkill(rootDir, name);
  console.log(`created ${path.relative(rootDir, skillDir)}: fill in the TODOs in SKILL.md, ${EVALS_DIR}/${name}/${TRIGGERS_FILE} and ${MARKETPLACE_PATH}`);
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main().catch((err) => {
    console.error(`error: ${err.message}`);
    process.exitCode = 1;
  });
}
