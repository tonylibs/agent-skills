import { test, describe } from 'node:test';
import assert from 'node:assert/strict';
import {
  MCP_SCHEMA_ID,
  PLUGIN_SCHEMA_ID,
  buildPluginManifest,
  toClaudeMcpServers,
  validateMcpConfig,
  validatePluginManifest,
} from './agent-plugin.mjs';

const manifest = (overrides = {}) => ({ $schema: PLUGIN_SCHEMA_ID, name: 'alpha', ...overrides });
const mcp = (servers) => ({ $schema: MCP_SCHEMA_ID, mcpServers: servers });

describe('validatePluginManifest', () => {
  test('accepts the minimal manifest', () => {
    assert.deepEqual(validatePluginManifest(manifest(), 'alpha'), []);
  });

  test('accepts every metadata field', () => {
    const full = manifest({
      displayName: 'Alpha',
      version: '1.0.0',
      description: 'Does alpha.',
      author: { name: 'someone', url: 'https://example.com' },
      homepage: 'https://example.com',
      repository: 'https://example.com/repo',
      license: 'MIT',
      keywords: ['a'],
      extensions: { 'com.example.client': { on: true } },
    });
    assert.deepEqual(validatePluginManifest(full, 'alpha'), []);
  });

  test('requires $schema to be the 1.1.0 manifest schema', () => {
    const errors = validatePluginManifest(manifest({ $schema: 'https://agent-plugins.org/schemas/1.0.0/plugin.schema.json' }), 'alpha');
    assert.match(errors.join('\n'), /\$schema/);
  });

  test('rejects a top-level field the spec does not define', () => {
    const errors = validatePluginManifest(manifest({ skills: ['./skills/a'] }), 'alpha');
    assert.match(errors.join('\n'), /unknown field "skills"/);
  });

  test('rejects an author field the spec does not define', () => {
    const errors = validatePluginManifest(manifest({ author: { name: 'a', github: 'a' } }), 'alpha');
    assert.match(errors.join('\n'), /author/);
  });

  for (const bad of ['Alpha', '-alpha', 'alpha-', 'al--pha', 'al..pha', '']) {
    test(`rejects the plugin name "${bad}"`, () => {
      assert.notDeepEqual(validatePluginManifest(manifest({ name: bad }), bad || 'x'), []);
    });
  }

  test('allows periods in plugin names', () => {
    assert.deepEqual(validatePluginManifest(manifest({ name: 'acme.tools' }), 'acme.tools'), []);
  });

  test('requires the name to match the plugin folder', () => {
    assert.match(validatePluginManifest(manifest(), 'beta').join('\n'), /must match its folder name "beta"/);
  });
});

describe('validateMcpConfig', () => {
  test('accepts a stdio server with a bare command', () => {
    const config = mcp({ s: { type: 'stdio', command: 'uvx', args: ['tool', '${PLUGIN_DATA}/x'] } });
    assert.deepEqual(validateMcpConfig(config), []);
  });

  test('accepts an empty server list', () => {
    assert.deepEqual(validateMcpConfig(mcp({})), []);
  });

  test('requires the 1.1.0 MCP schema', () => {
    const errors = validateMcpConfig({ $schema: PLUGIN_SCHEMA_ID, mcpServers: {} });
    assert.match(errors.join('\n'), /\$schema/);
  });

  test('requires a type on each server', () => {
    const errors = validateMcpConfig(mcp({ s: { command: 'uvx' } }));
    assert.match(errors.join('\n'), /mcpServers\/s/);
  });

  test('rejects a reserved env name', () => {
    const errors = validateMcpConfig(mcp({ s: { type: 'stdio', command: 'x', env: { PLUGIN_ROOT: '/' } } }));
    assert.match(errors.join('\n'), /mcpServers\/s/);
  });

  for (const command of ['../bin/server', 'bin/server', './bin/../../server', 'uvx opensandbox-mcp', './']) {
    test(`rejects the command "${command}", which is neither a bare name nor a path inside the plugin`, () => {
      const errors = validateMcpConfig(mcp({ s: { type: 'stdio', command } }));
      assert.match(errors.join('\n'), /command/);
    });
  }

  test('rejects a cwd that leaves the plugin root', () => {
    const errors = validateMcpConfig(mcp({ s: { type: 'stdio', command: 'x', cwd: './a/../../b' } }));
    assert.match(errors.join('\n'), /cwd/);
  });
});

describe('toClaudeMcpServers', () => {
  test('maps stdio servers to Claude Code entries and its plugin variables', () => {
    const servers = {
      s: { type: 'stdio', command: 'uvx', args: ['${PLUGIN_ROOT}/a'], env: { D: '${PLUGIN_DATA}' } },
      local: { type: 'stdio', command: './bin/server' },
    };
    assert.deepEqual(toClaudeMcpServers(servers), {
      servers: {
        s: { command: 'uvx', args: ['${CLAUDE_PLUGIN_ROOT}/a'], env: { D: '${CLAUDE_PLUGIN_DATA}' } },
        local: { command: '${CLAUDE_PLUGIN_ROOT}/bin/server' },
      },
      errors: [],
    });
  });

  test('maps remote servers to Claude Code transport names', () => {
    const servers = {
      h: { type: 'streamable-http', url: 'https://x/mcp', headers: { A: 'b' } },
      e: { type: 'sse', url: 'https://x/sse' },
    };
    assert.deepEqual(toClaudeMcpServers(servers).servers, {
      h: { type: 'http', url: 'https://x/mcp', headers: { A: 'b' } },
      e: { type: 'sse', url: 'https://x/sse' },
    });
  });

  test('reports cwd, which Claude Code plugin servers have no field for', () => {
    const { errors } = toClaudeMcpServers({ s: { type: 'stdio', command: 'x', cwd: './data' } });
    assert.match(errors[0], /s: cwd/);
  });
});

describe('buildPluginManifest', () => {
  test('builds a manifest that passes validation', () => {
    const built = buildPluginManifest({ name: 'beta', description: 'Does beta.', author: 'someone', repository: 'https://x' });
    assert.deepEqual(validatePluginManifest(built, 'beta'), []);
    assert.equal(built.$schema, PLUGIN_SCHEMA_ID);
    assert.equal(built.version, '0.1.0');
    assert.deepEqual(built.author, { name: 'someone' });
  });
});
