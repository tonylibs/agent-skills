import { test, describe } from 'node:test';
import assert from 'node:assert/strict';
import {
  checkInstalledPlugin,
  isShippable,
  quoteWindowsArg,
  runnableScripts,
  skillDirs,
} from './install-smoke.mjs';

const entry = () => ({
  name: 'alpha',
  source: './plugins/alpha',
  skills: ['./skills/alpha-one', './skills/alpha-two'],
  mcpServers: { alpha: { command: 'uvx', args: ['alpha-mcp'] } },
});

const listed = (overrides = {}) => ({
  id: 'alpha@market',
  enabled: true,
  installPath: '/cache/alpha',
  mcpServers: { alpha: { command: 'uvx', args: ['alpha-mcp'] } },
  ...overrides,
});

const installedFiles = () => [
  'plugin.json',
  'skills/alpha-one/SKILL.md',
  'skills/alpha-one/scripts/run.py',
  'skills/alpha-two/SKILL.md',
];

describe('skillDirs', () => {
  test('drops the leading ./ from marketplace skill paths', () => {
    assert.deepEqual(skillDirs(entry()), ['skills/alpha-one', 'skills/alpha-two']);
  });

  test('returns no skills when the entry lists none', () => {
    assert.deepEqual(skillDirs({ name: 'alpha' }), []);
  });
});

describe('runnableScripts', () => {
  test('returns the Python scripts in the skill scripts folder', () => {
    const files = ['skills/a/SKILL.md', 'skills/a/scripts/check.py', 'skills/a/scripts/start.py'];
    assert.deepEqual(runnableScripts(files, 'skills/a'), ['skills/a/scripts/check.py', 'skills/a/scripts/start.py']);
  });

  test('skips helper modules, non-Python files, nested folders and other skills', () => {
    const files = [
      'skills/a/scripts/_helpers.py',
      'skills/a/scripts/README.md',
      'skills/a/scripts/sub/deep.py',
      'skills/b/scripts/other.py',
      'skills/a/scripts/run.py',
    ];
    assert.deepEqual(runnableScripts(files, 'skills/a'), ['skills/a/scripts/run.py']);
  });
});

describe('isShippable', () => {
  test('keeps skill files', () => {
    assert.equal(isShippable('skills/a/scripts/run.py'), true);
    assert.equal(isShippable('skills/a/SKILL.md'), true);
  });

  test('drops Python bytecode that git ignores', () => {
    assert.equal(isShippable('skills/a/scripts/__pycache__/run.cpython-311.pyc'), false);
    assert.equal(isShippable('skills/a/scripts/run.pyc'), false);
  });
});

describe('checkInstalledPlugin', () => {
  const check = (overrides = {}) => checkInstalledPlugin({
    listed: listed(), entry: entry(), files: installedFiles(), sourceFiles: installedFiles(), ...overrides,
  });

  test('passes when the plugin is enabled, complete and its MCP servers match', () => {
    assert.deepEqual(check(), []);
  });

  test('reports a plugin missing from claude plugin list', () => {
    assert.deepEqual(check({ listed: undefined, files: [] }), ['alpha: not in `claude plugin list` after install']);
  });

  test('reports a disabled plugin', () => {
    assert.deepEqual(check({ listed: listed({ enabled: false }) }), ['alpha: installed but not enabled']);
  });

  test('reports MCP servers that differ from the marketplace entry', () => {
    const errors = check({ listed: listed({ mcpServers: {} }) });
    assert.equal(errors.length, 1);
    assert.match(errors[0], /^alpha: MCP servers after install are \{\}, marketplace entry has /);
  });

  test('treats a plugin without MCP servers as matching an entry without them', () => {
    const noMcp = { ...entry(), mcpServers: undefined };
    assert.deepEqual(check({ listed: listed({ mcpServers: undefined }), entry: noMcp }), []);
  });

  test('reports every source file that did not install, scripts included', () => {
    const files = installedFiles().filter((f) => !f.startsWith('skills/alpha-one/'));
    assert.deepEqual(check({ files }), [
      'alpha: skills/alpha-one/SKILL.md is in the source but missing from the installed copy',
      'alpha: skills/alpha-one/scripts/run.py is in the source but missing from the installed copy',
    ]);
  });

  test('reports a listed skill with no SKILL.md in the installed copy', () => {
    const files = installedFiles().filter((f) => f !== 'skills/alpha-two/SKILL.md');
    const sourceFiles = files;
    assert.deepEqual(check({ files, sourceFiles }), ['alpha: skills/alpha-two/SKILL.md missing from the installed copy']);
  });

  test('reports tests that shipped with the install', () => {
    const files = [...installedFiles(), 'skills/alpha-one/tests/test_run.py'];
    assert.deepEqual(check({ files }), ['alpha: skills/alpha-one/tests/test_run.py is a test file in the installed copy']);
  });
});

describe('quoteWindowsArg', () => {
  test('leaves plain arguments alone', () => {
    assert.equal(quoteWindowsArg('opensandbox@tonylibs'), 'opensandbox@tonylibs');
    assert.equal(quoteWindowsArg('--scope'), '--scope');
  });

  test('quotes arguments with spaces', () => {
    assert.equal(quoteWindowsArg('C:\\Program Files\\x'), '"C:\\Program Files\\x"');
  });

  test('quotes empty arguments', () => {
    assert.equal(quoteWindowsArg(''), '""');
  });

  test('rejects arguments cmd.exe would interpret', () => {
    assert.throws(() => quoteWindowsArg('a"b'), /cannot pass/);
    assert.throws(() => quoteWindowsArg('a&b'), /cannot pass/);
  });
});
