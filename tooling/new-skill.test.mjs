import { test, describe } from 'node:test';
import assert from 'node:assert/strict';
import { cp, mkdtemp, mkdir, readFile, rm, stat, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { addPluginEntry, createSkill, renderTemplate, toTitle } from './new-skill.mjs';
import { validateRepo } from './validate.mjs';

const REPO_TEMPLATE = path.resolve(fileURLToPath(import.meta.url), '../../template');

describe('toTitle', () => {
  test('turns a kebab-case name into a title', () => {
    assert.equal(toTitle('code-sandbox'), 'Code Sandbox');
  });
});

describe('renderTemplate', () => {
  test('fills every name and title placeholder', () => {
    assert.equal(renderTemplate('{{name}} / {{title}} / {{name}}', 'my-skill'), 'my-skill / My Skill / my-skill');
  });
});

describe('addPluginEntry', () => {
  const marketplace = { name: 'm', owner: { name: 'o' }, plugins: [{ name: 'alpha', source: './' }] };

  test('returns a new marketplace with the plugin appended', () => {
    const updated = addPluginEntry(marketplace, 'beta');
    assert.equal(updated.plugins.length, 2);
    assert.deepEqual(updated.plugins[1].skills, ['./skills/beta']);
    assert.equal(updated.plugins[1].source, './');
  });

  test('does not change the original', () => {
    addPluginEntry(marketplace, 'beta');
    assert.equal(marketplace.plugins.length, 1);
  });

  test('refuses a plugin name that already exists', () => {
    assert.throws(() => addPluginEntry(marketplace, 'alpha'), /already exists/);
  });
});

describe('createSkill', () => {
  async function makeRepo() {
    const root = await mkdtemp(path.join(tmpdir(), 'new-skill-'));
    await cp(REPO_TEMPLATE, path.join(root, 'template'), { recursive: true });
    await mkdir(path.join(root, 'skills'));
    await mkdir(path.join(root, '.claude-plugin'));
    const marketplace = { name: 'agent-skills', owner: { name: 'o' }, plugins: [] };
    await writeFile(path.join(root, '.claude-plugin', 'marketplace.json'), JSON.stringify(marketplace));
    return root;
  }

  test('creates a skill that passes validation with only TODO warnings', async (t) => {
    const root = await makeRepo();
    t.after(() => rm(root, { recursive: true, force: true }));

    await createSkill(root, 'my-skill');

    const skillMd = await readFile(path.join(root, 'skills', 'my-skill', 'SKILL.md'), 'utf8');
    assert.match(skillMd, /^---\nname: my-skill\n/);
    assert.match(skillMd, /# My Skill/);
    await assert.rejects(stat(path.join(root, 'skills', 'my-skill', 'SKILL.md.tmpl')));
    await stat(path.join(root, 'skills', 'my-skill', 'scripts'));
    await stat(path.join(root, 'evals', 'my-skill', 'triggers.json'));

    const { errors, warnings } = await validateRepo(root);
    assert.deepEqual(errors, []);
    assert.ok(warnings.every((w) => /TODO/.test(w)), warnings.join('\n'));
  });

  test('rejects an invalid name before writing anything', async (t) => {
    const root = await makeRepo();
    t.after(() => rm(root, { recursive: true, force: true }));
    await assert.rejects(createSkill(root, 'Bad_Name'), /skill name/);
    await assert.rejects(stat(path.join(root, 'skills', 'Bad_Name')));
  });

  test('rejects a skill that already exists', async (t) => {
    const root = await makeRepo();
    t.after(() => rm(root, { recursive: true, force: true }));
    await createSkill(root, 'my-skill');
    await assert.rejects(createSkill(root, 'my-skill'), /already exists/);
  });
});
