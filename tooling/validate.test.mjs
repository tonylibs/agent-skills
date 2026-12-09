import { test, describe } from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp, mkdir, writeFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import {
  checkName,
  extractFrontmatter,
  hasPep723Header,
  validateMarketplace,
  validateRepo,
  validateSkillFrontmatter,
} from './validate.mjs';
import { MCP_SCHEMA_ID, PLUGIN_SCHEMA_ID } from './agent-plugin.mjs';

const validMarketplace = () => ({
  name: 'agent-skills',
  owner: { name: 'someone' },
  plugins: [{ name: 'alpha', description: 'Alpha plugin', source: './plugins/alpha', skills: ['./skills/alpha'] }],
});

const withEntry = (overrides) => ({ ...validMarketplace(), plugins: [{ ...validMarketplace().plugins[0], ...overrides }] });

describe('extractFrontmatter', () => {
  test('parses a YAML mapping between --- fences', () => {
    const result = extractFrontmatter('---\nname: alpha\ndescription: Does alpha\n---\n# Body');
    assert.deepEqual(result, { data: { name: 'alpha', description: 'Does alpha' } });
  });

  test('accepts Windows line endings', () => {
    const result = extractFrontmatter('---\r\nname: alpha\r\n---\r\nbody');
    assert.deepEqual(result.data, { name: 'alpha' });
  });

  test('reports missing frontmatter', () => {
    assert.match(extractFrontmatter('# Just a heading').error, /missing YAML frontmatter/);
  });

  test('reports invalid YAML', () => {
    assert.match(extractFrontmatter('---\nname: [unclosed\n---\n').error, /invalid YAML/);
  });

  test('rejects frontmatter that is not a mapping', () => {
    assert.match(extractFrontmatter('---\n- a\n- b\n---\n').error, /must be a YAML mapping/);
  });
});

describe('checkName', () => {
  test('accepts lowercase words joined by single hyphens', () => {
    assert.deepEqual(checkName('code-sandbox2', 'name'), []);
  });

  for (const bad of ['Code', '-lead', 'trail-', 'double--hyphen', 'under_score', 'sp ace']) {
    test(`rejects "${bad}"`, () => {
      assert.equal(checkName(bad, 'name').length, 1);
    });
  }

  test('rejects names longer than 64 characters', () => {
    assert.match(checkName('a'.repeat(65), 'name')[0], /exceeds 64/);
  });

  test('rejects empty and non-string values', () => {
    assert.match(checkName('', 'name')[0], /non-empty string/);
    assert.match(checkName(undefined, 'name')[0], /non-empty string/);
  });
});

describe('validateSkillFrontmatter', () => {
  const valid = { name: 'alpha', description: 'Does alpha things. Use when alpha is needed.' };

  test('accepts valid frontmatter', () => {
    assert.deepEqual(validateSkillFrontmatter(valid, 'alpha'), { errors: [], warnings: [] });
  });

  test('requires name to match the folder name', () => {
    const { errors } = validateSkillFrontmatter(valid, 'beta');
    assert.match(errors[0], /must match its folder name "beta"/);
  });

  test('requires a description', () => {
    const { errors } = validateSkillFrontmatter({ name: 'alpha' }, 'alpha');
    assert.match(errors[0], /description must be a non-empty string/);
  });

  test('limits description to 1024 characters', () => {
    const { errors } = validateSkillFrontmatter({ ...valid, description: 'x'.repeat(1025) }, 'alpha');
    assert.match(errors[0], /description exceeds 1024/);
  });

  test('limits compatibility to 500 characters', () => {
    const { errors } = validateSkillFrontmatter({ ...valid, compatibility: 'x'.repeat(501) }, 'alpha');
    assert.match(errors[0], /compatibility/);
  });

  test('requires metadata to be a mapping', () => {
    const { errors } = validateSkillFrontmatter({ ...valid, metadata: 'v1' }, 'alpha');
    assert.match(errors[0], /metadata must be a mapping/);
  });

  test('accepts a license string', () => {
    assert.deepEqual(validateSkillFrontmatter({ ...valid, license: 'MIT' }, 'alpha').errors, []);
  });

  test('requires license to be a non-empty string', () => {
    const { errors } = validateSkillFrontmatter({ ...valid, license: ['MIT'] }, 'alpha');
    assert.match(errors[0], /license must be a non-empty string/);
  });

  test('warns when the description is still a TODO placeholder', () => {
    const result = validateSkillFrontmatter({ ...valid, description: 'TODO: fill in' }, 'alpha');
    assert.deepEqual(result.errors, []);
    assert.match(result.warnings[0], /TODO/);
  });
});

describe('hasPep723Header', () => {
  test('finds the script block', () => {
    assert.equal(hasPep723Header('#!/usr/bin/env python3\n# /// script\n# dependencies = []\n# ///\n'), true);
  });

  test('rejects a file without the block', () => {
    assert.equal(hasPep723Header('# just a comment\nprint(1)\n'), false);
  });

  test('rejects an unclosed block', () => {
    assert.equal(hasPep723Header('# /// script\n# dependencies = []\nprint(1)\n'), false);
  });
});

describe('validateMarketplace', () => {
  const plugins = () => [{ dir: 'plugins/alpha', name: 'alpha', skills: ['plugins/alpha/skills/alpha'] }];

  test('accepts a valid marketplace', () => {
    assert.deepEqual(validateMarketplace(validMarketplace(), plugins()), { errors: [], warnings: [] });
  });

  test('rejects a non-object', () => {
    assert.match(validateMarketplace([], plugins()).errors[0], /must be a JSON object/);
  });

  test('requires owner.name', () => {
    const { errors } = validateMarketplace({ ...validMarketplace(), owner: {} }, plugins());
    assert.match(errors[0], /owner\.name is required/);
  });

  test('requires plugins to be an array', () => {
    const { errors } = validateMarketplace({ ...validMarketplace(), plugins: {} }, plugins());
    assert.match(errors[0], /plugins must be an array/);
  });

  test('requires a local source to be a plugin folder', () => {
    const marketplace = withEntry({ source: './' });
    assert.match(validateMarketplace(marketplace, plugins()).errors[0], /source "\.\/" is not a plugin folder in plugins\//);
  });

  test('requires the entry name to match plugin.json', () => {
    const marketplace = withEntry({ name: 'other' });
    assert.match(validateMarketplace(marketplace, plugins()).errors[0], /name must match plugins\/alpha\/plugin\.json \("alpha"\)/);
  });

  test('rejects skill paths that are not skill folders of the plugin', () => {
    const marketplace = withEntry({ skills: ['./skills/alpha', './skills/missing'] });
    const { errors } = validateMarketplace(marketplace, plugins());
    assert.equal(errors.length, 1);
    assert.match(errors[0], /skills\/missing.*not a skill folder/);
  });

  test('accepts trailing slashes in skill paths', () => {
    assert.deepEqual(validateMarketplace(withEntry({ skills: ['./skills/alpha/'] }), plugins()).errors, []);
  });

  for (const bad of ['skills/alpha', '/skills/alpha', './skills/../skills/alpha']) {
    test(`rejects the skill path "${bad}", which is not a plain "./" path`, () => {
      const { errors } = validateMarketplace(withEntry({ skills: [bad] }), plugins());
      assert.match(errors.join('\n'), /must start with "\.\/" and must not contain ".."/);
    });
  }

  test('rejects sources that leave the repo', () => {
    const marketplace = withEntry({ source: './../x', skills: [] });
    assert.match(validateMarketplace(marketplace, plugins()).errors[0], /must start with "\.\/" and must not contain ".."/);
  });

  test('allows non-path sources such as GitHub objects', () => {
    const remote = { name: 'remote', source: { source: 'github', repo: 'org/repo' } };
    const marketplace = { ...validMarketplace(), plugins: [...validMarketplace().plugins, remote] };
    assert.deepEqual(validateMarketplace(marketplace, plugins()).errors, []);
  });

  test('rejects duplicate plugin names', () => {
    const entry = validMarketplace().plugins[0];
    const marketplace = { ...validMarketplace(), plugins: [entry, entry] };
    assert.match(validateMarketplace(marketplace, plugins()).errors[0], /duplicate plugin name "alpha"/);
  });

  test('requires mcpServers to match the plugin mcp.json', () => {
    const withMcp = [{ ...plugins()[0], claudeMcpServers: { s: { command: 'uvx', args: ['a'] } } }];
    assert.deepEqual(validateMarketplace(withEntry({ mcpServers: { s: { command: 'uvx', args: ['a'] } } }), withMcp).errors, []);
    const { errors } = validateMarketplace(withEntry({ mcpServers: { s: { command: 'uvx' } } }), withMcp);
    assert.match(errors[0], /mcpServers must match plugins\/alpha\/mcp\.json/);
  });

  test('rejects mcpServers on a plugin without mcp.json', () => {
    const { errors } = validateMarketplace(withEntry({ mcpServers: { s: { command: 'uvx' } } }), plugins());
    assert.match(errors[0], /mcpServers must match plugins\/alpha\/mcp\.json/);
  });

  test('warns about plugins and skills no entry lists', () => {
    const extra = [...plugins(), { dir: 'plugins/beta', name: 'beta', skills: ['plugins/beta/skills/beta'] }];
    const { warnings } = validateMarketplace(validMarketplace(), extra);
    assert.match(warnings.join('\n'), /plugins\/beta has no entry/);
    assert.match(warnings.join('\n'), /plugins\/beta\/skills\/beta is not listed/);
  });

  test('warns when a plugin description is still a TODO placeholder', () => {
    assert.match(validateMarketplace(withEntry({ description: 'TODO' }), plugins()).warnings[0], /TODO/);
  });
});

describe('validateRepo', () => {
  const SKILL_MD = '---\nname: alpha\ndescription: Does alpha.\n---\n';
  const MANIFEST = { $schema: PLUGIN_SCHEMA_ID, name: 'alpha', description: 'Alpha plugin' };

  async function makeRepo({ skillMd = SKILL_MD, manifest = MANIFEST, marketplace = validMarketplace(), withEvals = true } = {}) {
    const root = await mkdtemp(path.join(tmpdir(), 'validate-'));
    const pluginDir = path.join(root, 'plugins', 'alpha');
    await mkdir(path.join(pluginDir, 'skills', 'alpha'), { recursive: true });
    await mkdir(path.join(root, '.claude-plugin'));
    await writeFile(path.join(pluginDir, 'LICENSE'), 'MIT');
    if (manifest !== null) await writeFile(path.join(pluginDir, 'plugin.json'), JSON.stringify(manifest));
    if (skillMd !== null) await writeFile(path.join(pluginDir, 'skills', 'alpha', 'SKILL.md'), skillMd);
    await writeFile(path.join(root, '.claude-plugin', 'marketplace.json'), JSON.stringify(marketplace));
    if (withEvals) {
      await mkdir(path.join(root, 'evals', 'alpha'), { recursive: true });
      await writeFile(path.join(root, 'evals', 'alpha', 'triggers.json'), '{}');
    }
    return root;
  }

  const skillDir = (root) => path.join(root, 'plugins', 'alpha', 'skills', 'alpha');

  test('passes a well-formed repo', async (t) => {
    const root = await makeRepo();
    t.after(() => rm(root, { recursive: true, force: true }));
    assert.deepEqual(await validateRepo(root), { errors: [], warnings: [] });
  });

  test('treats a skills/ folder without SKILL.md as not a skill, as the spec does', async (t) => {
    const root = await makeRepo({ skillMd: null });
    t.after(() => rm(root, { recursive: true, force: true }));
    const { errors, warnings } = await validateRepo(root);
    assert.match(warnings.join('\n'), /plugins\/alpha\/skills\/alpha: no SKILL\.md, so agents do not load it as a skill/);
    assert.match(errors.join('\n'), /skill path "\.\/skills\/alpha" is not a skill folder/);
  });

  test('reports a plugin.json that is not an object instead of crashing', async (t) => {
    const root = await makeRepo({ manifest: 'null-json' });
    t.after(() => rm(root, { recursive: true, force: true }));
    await writeFile(path.join(root, 'plugins', 'alpha', 'plugin.json'), 'null');
    const { errors } = await validateRepo(root);
    assert.match(errors.join('\n'), /plugins\/alpha\/plugin\.json: \(root\): must be object/);
  });

  test('reports a plugin folder without plugin.json', async (t) => {
    const root = await makeRepo({ manifest: null });
    t.after(() => rm(root, { recursive: true, force: true }));
    const { errors } = await validateRepo(root);
    assert.match(errors.join('\n'), /plugins\/alpha: missing plugin\.json/);
  });

  test('reports a plugin.json that breaks the Agent Plugins schema', async (t) => {
    const root = await makeRepo({ manifest: { ...MANIFEST, skills: [] } });
    t.after(() => rm(root, { recursive: true, force: true }));
    const { errors } = await validateRepo(root);
    assert.match(errors.join('\n'), /plugins\/alpha\/plugin\.json: \(root\): unknown field "skills"/);
  });

  test('checks mcp.json and that the marketplace entry matches it', async (t) => {
    const marketplace = withEntry({ mcpServers: { s: { command: 'uvx', args: ['tool'] } } });
    const root = await makeRepo({ marketplace });
    t.after(() => rm(root, { recursive: true, force: true }));
    const mcpPath = path.join(root, 'plugins', 'alpha', 'mcp.json');
    await writeFile(mcpPath, JSON.stringify({ $schema: MCP_SCHEMA_ID, mcpServers: { s: { type: 'stdio', command: 'uvx', args: ['tool'] } } }));
    assert.deepEqual((await validateRepo(root)).errors, []);

    await writeFile(mcpPath, JSON.stringify({ $schema: MCP_SCHEMA_ID, mcpServers: { s: { command: 'uvx' } } }));
    assert.match((await validateRepo(root)).errors.join('\n'), /plugins\/alpha\/mcp\.json: \/mcpServers\/s/);
  });

  test('reports an unparseable marketplace.json', async (t) => {
    const root = await makeRepo();
    t.after(() => rm(root, { recursive: true, force: true }));
    await writeFile(path.join(root, '.claude-plugin', 'marketplace.json'), '{ not json');
    const { errors } = await validateRepo(root);
    assert.match(errors[0], /marketplace\.json: invalid JSON/);
  });

  test('requires a PEP 723 header in Python scripts', async (t) => {
    const root = await makeRepo();
    t.after(() => rm(root, { recursive: true, force: true }));
    const scripts = path.join(skillDir(root), 'scripts');
    await mkdir(scripts);
    await writeFile(path.join(scripts, 'good.py'), '# /// script\r\n# requires-python = ">=3.11"\r\n# ///\r\nprint(1)\n');
    await writeFile(path.join(scripts, 'bad.py'), 'print(1)\n');
    await writeFile(path.join(scripts, '_shared.py'), 'X = 1\n');
    const { errors } = await validateRepo(root);
    assert.equal(errors.length, 1);
    assert.match(errors[0], /plugins\/alpha\/skills\/alpha\/scripts\/bad\.py: missing PEP 723/);
  });

  test('rejects a tests folder inside a skill, since installs would ship it', async (t) => {
    const root = await makeRepo();
    t.after(() => rm(root, { recursive: true, force: true }));
    await mkdir(path.join(skillDir(root), 'tests'));
    const { errors } = await validateRepo(root);
    assert.equal(errors.length, 1);
    assert.match(errors[0], /skills\/alpha\/tests: .*tests\/alpha\//);
  });

  test('rejects a skill name used by two plugins', async (t) => {
    const marketplace = { ...validMarketplace(), plugins: [...validMarketplace().plugins, { name: 'beta', source: './plugins/beta', skills: ['./skills/alpha'] }] };
    const root = await makeRepo({ marketplace });
    t.after(() => rm(root, { recursive: true, force: true }));
    const beta = path.join(root, 'plugins', 'beta');
    await mkdir(path.join(beta, 'skills', 'alpha'), { recursive: true });
    await writeFile(path.join(beta, 'LICENSE'), 'MIT');
    await writeFile(path.join(beta, 'plugin.json'), JSON.stringify({ ...MANIFEST, name: 'beta' }));
    await writeFile(path.join(beta, 'skills', 'alpha', 'SKILL.md'), SKILL_MD);
    const { errors } = await validateRepo(root);
    assert.match(errors.join('\n'), /skill name "alpha" is used by more than one plugin/);
  });

  test('warns when a plugin has no LICENSE', async (t) => {
    const root = await makeRepo();
    t.after(() => rm(root, { recursive: true, force: true }));
    await rm(path.join(root, 'plugins', 'alpha', 'LICENSE'));
    assert.match((await validateRepo(root)).warnings[0], /plugins\/alpha: no LICENSE/);
  });

  test('warns when a skill has no trigger evals', async (t) => {
    const root = await makeRepo({ withEvals: false });
    t.after(() => rm(root, { recursive: true, force: true }));
    const { warnings } = await validateRepo(root);
    assert.match(warnings[0], /evals\/alpha\/triggers\.json/);
  });
});
