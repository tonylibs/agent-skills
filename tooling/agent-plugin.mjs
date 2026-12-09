// Agent Plugins (https://github.com/agentplugins/agent-plugins-spec) checks for plugin.json and
// mcp.json, using the spec's own JSON schemas from tooling/schemas/, plus the rules the schemas
// cannot express. Also maps mcp.json servers to the Claude Code marketplace format.
import { readFileSync } from 'node:fs';
import Ajv2020 from 'ajv/dist/2020.js';

export const SPEC_VERSION = '1.1.0';
export const PLUGIN_MANIFEST = 'plugin.json';
export const MCP_CONFIG = 'mcp.json';
export const PLUGIN_SCHEMA_ID = `https://agent-plugins.org/schemas/${SPEC_VERSION}/plugin.schema.json`;
export const MCP_SCHEMA_ID = `https://agent-plugins.org/schemas/${SPEC_VERSION}/mcp.schema.json`;
export const INITIAL_PLUGIN_VERSION = '0.1.0';

const loadSchema = (file) => JSON.parse(readFileSync(
  new URL(`./schemas/agent-plugins/${SPEC_VERSION}/${file}`, import.meta.url),
  'utf8',
));

const ajv = new Ajv2020({ allErrors: true });
const checkPluginSchema = ajv.compile(loadSchema('plugin.schema.json'));
const checkMcpSchema = ajv.compile(loadSchema('mcp.schema.json'));

function formatSchemaError(err) {
  const where = err.instancePath || '(root)';
  if (err.keyword === 'additionalProperties') {
    return `${where}: unknown field "${err.params.additionalProperty}"`;
  }
  return `${where}: ${err.message}`;
}

const schemaErrors = (check, data) => (check(data)
  ? []
  : [...new Set(check.errors.map(formatSchemaError))]);

export function validatePluginManifest(data, dirName) {
  const nameMismatch = typeof data?.name === 'string' && data.name !== dirName
    ? [`name "${data.name}" must match its folder name "${dirName}"`]
    : [];
  return [...schemaErrors(checkPluginSchema, data), ...nameMismatch];
}

const hasParentSegment = (p) => p.replace(/\\/g, '/').split('/').includes('..');

// A stdio command is one executable token: a bare name found on PATH, or "./..." inside the plugin.
function checkStdioPaths(name, server) {
  const { command, cwd } = server;
  const singleToken = !/\s/.test(command);
  const bareName = !/[\\/]/.test(command) && command !== '.';
  const insidePlugin = command.startsWith('./') && command.length > 2 && !hasParentSegment(command);
  return [
    ...(singleToken && (bareName || insidePlugin)
      ? []
      : [`/mcpServers/${name}: command "${command}" must be one bare executable name or "./" path inside the plugin; put arguments in args`]),
    ...(typeof cwd === 'string' && hasParentSegment(cwd)
      ? [`/mcpServers/${name}: cwd "${cwd}" must stay inside the plugin root or data folder`]
      : []),
  ];
}

export function validateMcpConfig(data) {
  const errors = schemaErrors(checkMcpSchema, data);
  if (errors.length > 0) return errors;
  return Object.entries(data.mcpServers)
    .filter(([, server]) => server.type === 'stdio')
    .flatMap(([name, server]) => checkStdioPaths(name, server));
}

const CLAUDE_VARIABLES = [
  ['${PLUGIN_ROOT}', '${CLAUDE_PLUGIN_ROOT}'],
  ['${PLUGIN_DATA}', '${CLAUDE_PLUGIN_DATA}'],
];
const toClaudeString = (value) => CLAUDE_VARIABLES.reduce((s, [from, to]) => s.replaceAll(from, to), value);
const mapValues = (obj, fn) => Object.fromEntries(Object.entries(obj).map(([k, v]) => [k, fn(v)]));
const CLAUDE_TRANSPORTS = { 'streamable-http': 'http', sse: 'sse' };

function toClaudeStdio(server) {
  const command = server.command.startsWith('./')
    ? `\${CLAUDE_PLUGIN_ROOT}/${server.command.slice(2)}`
    : server.command;
  return {
    command,
    ...(server.args ? { args: server.args.map(toClaudeString) } : {}),
    ...(server.env ? { env: mapValues(server.env, toClaudeString) } : {}),
  };
}

const toClaudeRemote = (server) => ({
  type: CLAUDE_TRANSPORTS[server.type],
  url: server.url,
  ...(server.headers ? { headers: server.headers } : {}),
});

// Claude Code reads plugin MCP servers from the marketplace entry, not from mcp.json. This gives the
// entry that matches mcp.json, so the two cannot drift apart. Extension data is not carried over.
export function toClaudeMcpServers(mcpServers) {
  const entries = Object.entries(mcpServers);
  return {
    servers: Object.fromEntries(entries.map(([name, server]) => [
      name,
      server.type === 'stdio' ? toClaudeStdio(server) : toClaudeRemote(server),
    ])),
    errors: entries
      .filter(([, server]) => server.cwd !== undefined)
      .map(([name]) => `${name}: cwd has no Claude Code equivalent; drop it from ${MCP_CONFIG}`),
  };
}

export function buildPluginManifest({ name, description, author, repository, license = 'MIT' }) {
  return {
    $schema: PLUGIN_SCHEMA_ID,
    name,
    version: INITIAL_PLUGIN_VERSION,
    description,
    ...(author ? { author: { name: author } } : {}),
    ...(repository ? { repository } : {}),
    license,
  };
}
