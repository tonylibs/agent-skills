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

const validMarketplace = () => ({
  name: 'agent-skills',
  owner: { name: 'someone' },
  plugins: [{ name: 'alpha', description: 'Alpha skill', source: './', skills: ['./skills/alpha'] }],
});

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
  const skills = ['skills/alpha'];

  test('accepts a valid marketplace', () => {
    assert.deepEqual(validateMarketplace(validMarketplace(), skills), { errors: [], warnings: [] });
  });

  test('rejects a non-object', () => {
    assert.match(validateMarketplace([], skills).errors[0], /must be a JSON object/);
  });

  test('requires owner.name', () => {
    const { errors } = validateMarketplace({ ...validMarketplace(), owner: {} }, skills);
    assert.match(errors[0], /owner\.name is required/);
  });

  test('requires plugins to be an array', () => {
    const { errors } = validateMarketplace({ ...validMarketplace(), plugins: {} }, skills);
    assert.match(errors[0], /plugins must be an array/);
  });

  test('requires skills on a plugin whose source is the repo root', () => {
    const marketplace = { ...validMarketplace(), plugins: [{ name: 'alpha', source: './' }] };
    const { errors } = validateMarketplace(marketplace, skills);
    assert.match(errors[0], /must list its skills/);
  });

  test('rejects skill paths that are not skill folders', () => {
    const marketplace = {
      ...validMarketplace(),
      plugins: [{ name: 'alpha', source: './', skills: ['./skills/alpha', './skills/missing'] }],
    };
    const { errors } = validateMarketplace(marketplace, skills);
    assert.deepEqual(errors.length, 1);
    assert.match(errors[0], /skills\/missing.*not a skill folder/);
  });

  test('accepts trailing slashes in skill paths', () => {
    const marketplace = { ...validMarketplace(), plugins: [{ name: 'alpha', source: './', skills: ['./skills/alpha/'] }] };
    assert.deepEqual(validateMarketplace(marketplace, skills).errors, []);
  });

  test('rejects sources that leave the repo', () => {
    const marketplace = { ...validMarketplace(), plugins: [{ name: 'alpha', source: './../x', skills: [] }] };
    assert.match(validateMarketplace(marketplace, skills).errors[0], /must start with "\.\/" and must not contain ".."/);
  });

  test('allows non-path sources such as GitHub objects', () => {
    const plugin = { name: 'remote', source: { source: 'github', repo: 'org/repo' } };
    const marketplace = { ...validMarketplace(), plugins: [...validMarketplace().plugins, plugin] };
    assert.deepEqual(validateMarketplace(marketplace, skills).errors, []);
  });

  test('rejects duplicate plugin names', () => {
    const plugin = validMarketplace().plugins[0];
    const marketplace = { ...validMarketplace(), plugins: [plugin, plugin] };
    assert.match(validateMarketplace(marketplace, skills).errors[0], /duplicate plugin name "alpha"/);
  });

  test('warns about skills no plugin lists', () => {
    const { warnings } = validateMarketplace(validMarketplace(), ['skills/alpha', 'skills/beta']);
    assert.match(warnings[0], /skills\/beta is not listed/);
  });

  test('warns when a plugin description is still a TODO placeholder', () => {
    const marketplace = { ...validMarketplace(), plugins: [{ ...validMarketplace().plugins[0], description: 'TODO' }] };
    assert.match(validateMarketplace(marketplace, skills).warnings[0], /TODO/);
  });
});

describe('validateRepo', () => {
  async function makeRepo({ skillMd, marketplace = validMarketplace(), withEvals = true }) {
    const root = await mkdtemp(path.join(tmpdir(), 'skills-repo-'));
    await mkdir(path.join(root, 'skills', 'alpha'), { recursive: true });
    await mkdir(path.join(root, '.claude-plugin'));
    if (skillMd !== undefined) await writeFile(path.join(root, 'skills', 'alpha', 'SKILL.md'), skillMd);
    await writeFile(path.join(root, '.claude-plugin', 'marketplace.json'), JSON.stringify(marketplace));
    if (withEvals) {
      await mkdir(path.join(root, 'evals', 'alpha'), { recursive: true });
      await writeFile(path.join(root, 'evals', 'alpha', 'triggers.json'), '{}');
    }
    return root;
  }

  test('passes a well-formed repo', async (t) => {
    const root = await makeRepo({ skillMd: '---\nname: alpha\ndescription: Does alpha.\n---\n' });
    t.after(() => rm(root, { recursive: true, force: true }));
    assert.deepEqual(await validateRepo(root), { errors: [], warnings: [] });
  });

  test('reports a skill folder without SKILL.md', async (t) => {
    const root = await makeRepo({ skillMd: undefined });
    t.after(() => rm(root, { recursive: true, force: true }));
    const { errors } = await validateRepo(root);
    assert.match(errors[0], /skills\/alpha: missing SKILL\.md/);
  });

  test('reports an unparseable marketplace.json', async (t) => {
    const root = await makeRepo({ skillMd: '---\nname: alpha\ndescription: Does alpha.\n---\n' });
    t.after(() => rm(root, { recursive: true, force: true }));
    await writeFile(path.join(root, '.claude-plugin', 'marketplace.json'), '{ not json');
    const { errors } = await validateRepo(root);
    assert.match(errors[0], /marketplace\.json: invalid JSON/);
  });

  test('requires a PEP 723 header in Python scripts', async (t) => {
    const root = await makeRepo({ skillMd: '---\nname: alpha\ndescription: Does alpha.\n---\n' });
    t.after(() => rm(root, { recursive: true, force: true }));
    const scripts = path.join(root, 'skills', 'alpha', 'scripts');
    await mkdir(scripts);
    await writeFile(path.join(scripts, 'good.py'), '# /// script\r\n# requires-python = ">=3.11"\r\n# ///\r\nprint(1)\n');
    await writeFile(path.join(scripts, 'bad.py'), 'print(1)\n');
    await writeFile(path.join(scripts, '_shared.py'), 'X = 1\n');
    const { errors } = await validateRepo(root);
    assert.equal(errors.length, 1);
    assert.match(errors[0], /skills\/alpha\/scripts\/bad\.py: missing PEP 723/);
  });

  test('rejects a tests folder inside a skill, since installs would ship it', async (t) => {
    const root = await makeRepo({ skillMd: '---\nname: alpha\ndescription: Does alpha.\n---\n' });
    t.after(() => rm(root, { recursive: true, force: true }));
    await mkdir(path.join(root, 'skills', 'alpha', 'tests'));
    const { errors } = await validateRepo(root);
    assert.equal(errors.length, 1);
    assert.match(errors[0], /skills\/alpha\/tests: .*tests\/alpha\//);
  });

  test('warns when a skill has no trigger evals', async (t) => {
    const root = await makeRepo({ skillMd: '---\nname: alpha\ndescription: Does alpha.\n---\n', withEvals: false });
    t.after(() => rm(root, { recursive: true, force: true }));
    const { warnings } = await validateRepo(root);
    assert.match(warnings[0], /evals\/alpha\/triggers\.json/);
  });
});
