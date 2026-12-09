import { test, describe } from 'node:test';
import assert from 'node:assert/strict';
import { cp, mkdtemp, mkdir, readFile, rm, stat, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { addPluginEntry, addSkillToEntry, createSkill, renderTemplate, toTitle } from './new-skill.mjs';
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
  const marketplace = { name: 'm', owner: { name: 'o' }, plugins: [{ name: 'alpha', source: './plugins/alpha' }] };

  test('returns a new marketplace with an entry for the plugin folder', () => {
    const updated = addPluginEntry(marketplace, 'beta', 'beta-skill');
    assert.equal(updated.plugins.length, 2);
    assert.equal(updated.plugins[1].source, './plugins/beta');
    assert.deepEqual(updated.plugins[1].skills, ['./skills/beta-skill']);
  });

  test('does not change the original', () => {
    addPluginEntry(marketplace, 'beta', 'beta');
    assert.equal(marketplace.plugins.length, 1);
  });

  test('refuses a plugin name that already exists', () => {
    assert.throws(() => addPluginEntry(marketplace, 'alpha', 'alpha'), /already exists/);
  });
});

describe('addSkillToEntry', () => {
  test('appends the skill to the entry of its plugin', () => {
    const marketplace = { plugins: [{ name: 'alpha', source: './plugins/alpha', skills: ['./skills/a'] }] };
    const updated = addSkillToEntry(marketplace, 'alpha', 'b');
    assert.deepEqual(updated.plugins[0].skills, ['./skills/a', './skills/b']);
    assert.deepEqual(marketplace.plugins[0].skills, ['./skills/a']);
  });

  test('leaves an entry without a skills list alone, since it loads every skill', () => {
    const marketplace = { plugins: [{ name: 'alpha', source: './plugins/alpha' }] };
    assert.deepEqual(addSkillToEntry(marketplace, 'alpha', 'b'), marketplace);
  });
});

describe('createSkill', () => {
  async function makeRepo() {
    const root = await mkdtemp(path.join(tmpdir(), 'new-skill-'));
    await cp(REPO_TEMPLATE, path.join(root, 'template'), { recursive: true });
    await mkdir(path.join(root, '.claude-plugin'));
    await writeFile(path.join(root, 'LICENSE'), 'MIT License');
    const marketplace = { name: 'agent-skills', owner: { name: 'o' }, plugins: [] };
    await writeFile(path.join(root, '.claude-plugin', 'marketplace.json'), JSON.stringify(marketplace));
    return root;
  }

  const readJson = async (...parts) => JSON.parse(await readFile(path.join(...parts), 'utf8'));

  async function assertValidWithTodos(root) {
    const { errors, warnings } = await validateRepo(root);
    assert.deepEqual(errors, []);
    assert.ok(warnings.every((w) => /TODO/.test(w)), warnings.join('\n'));
  }

  test('creates a plugin named after the skill by default', async (t) => {
    const root = await makeRepo();
    t.after(() => rm(root, { recursive: true, force: true }));

    await createSkill(root, 'my-skill');

    const pluginDir = path.join(root, 'plugins', 'my-skill');
    const skillMd = await readFile(path.join(pluginDir, 'skills', 'my-skill', 'SKILL.md'), 'utf8');
    assert.match(skillMd, /^---\nname: my-skill\n/);
    assert.match(skillMd, /# My Skill/);
    await assert.rejects(stat(path.join(pluginDir, 'skills', 'my-skill', 'SKILL.md.tmpl')));
    await stat(path.join(pluginDir, 'skills', 'my-skill', 'scripts'));
    await stat(path.join(root, 'evals', 'my-skill', 'triggers.json'));
    assert.equal(await readFile(path.join(pluginDir, 'LICENSE'), 'utf8'), 'MIT License');
    const manifest = await readJson(pluginDir, 'plugin.json');
    assert.equal(manifest.name, 'my-skill');
    assert.deepEqual(manifest.author, { name: 'o' });
    const marketplace = await readJson(root, '.claude-plugin', 'marketplace.json');
    assert.equal(marketplace.plugins[0].source, './plugins/my-skill');

    await assertValidWithTodos(root);
  });

  test('adds a skill to an existing plugin with --plugin', async (t) => {
    const root = await makeRepo();
    t.after(() => rm(root, { recursive: true, force: true }));

    await createSkill(root, 'first', { plugin: 'group' });
    await createSkill(root, 'second', { plugin: 'group' });

    await stat(path.join(root, 'plugins', 'group', 'skills', 'second', 'SKILL.md'));
    const marketplace = await readJson(root, '.claude-plugin', 'marketplace.json');
    assert.equal(marketplace.plugins.length, 1);
    assert.deepEqual(marketplace.plugins[0].skills, ['./skills/first', './skills/second']);
    await assertValidWithTodos(root);
  });

  test('refuses to add a skill to a plugin folder that has no marketplace entry', async (t) => {
    const root = await makeRepo();
    t.after(() => rm(root, { recursive: true, force: true }));
    await mkdir(path.join(root, 'plugins', 'orphan'), { recursive: true });
    await assert.rejects(createSkill(root, 'x', { plugin: 'orphan' }), /no entry for \.\/plugins\/orphan/);
    await assert.rejects(stat(path.join(root, 'plugins', 'orphan', 'skills')));
  });

  test('rejects an invalid name before writing anything', async (t) => {
    const root = await makeRepo();
    t.after(() => rm(root, { recursive: true, force: true }));
    await assert.rejects(createSkill(root, 'Bad_Name'), /skill name/);
    await assert.rejects(createSkill(root, 'ok', { plugin: 'Bad_Plugin' }), /plugin name/);
    await assert.rejects(stat(path.join(root, 'plugins')));
  });

  test('rejects a skill name that any plugin already uses', async (t) => {
    const root = await makeRepo();
    t.after(() => rm(root, { recursive: true, force: true }));
    await createSkill(root, 'my-skill');
    await assert.rejects(createSkill(root, 'my-skill'), /already exists/);
    await assert.rejects(createSkill(root, 'my-skill', { plugin: 'other' }), /already exists/);
    await assert.rejects(stat(path.join(root, 'plugins', 'other')));
  });
});
