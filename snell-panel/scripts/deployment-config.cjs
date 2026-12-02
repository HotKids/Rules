// Keep deployment-specific D1 state outside Git. Refresh all other settings
// from the tracked template, including changes pulled on later updates.
const { spawnSync } = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');

const server = path.resolve(__dirname, '../apps/server');
const template = path.join(server, 'wrangler.jsonc');
const local = path.join(server, 'wrangler.local.jsonc');
const placeholder = 'replace-with-your-d1-database-id';
const uuid = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;

function binding(source) {
  // Mask JSONC comments without moving offsets or touching quoted URLs.
  const json = source.replace(/"(?:\\.|[^"\\])*"|\/\/[^\r\n]*|\/\*[\s\S]*?\*\//g,
    token => token.startsWith('/') ? ' '.repeat(token.length) : token);
  // Annotate each ID with its source interval before parsing. This selects
  // d1_databases[binding=DB] even when other bindings share the same UUID.
  const fields = [];
  const annotated = json.replace(/("database_id"\s*:\s*)("(?:\\.|[^"\\])*")|"(?:\\.|[^"\\])*"|,(?=\s*[\]}])/g,
    (token, key, value, offset) => {
      if (!key) return token === ',' ? ' ' : token;
      const index = fields.length;
      fields.push({ id: JSON.parse(value), start: offset + key.length, end: offset + token.length });
      return key + JSON.stringify({ offsetIndex: index });
    });
  const databases = JSON.parse(annotated).d1_databases || [];
  // Wrangler resolves remote CLI targets by name OR binding. Reject ambiguity
  // rather than applying a migration or restore to a different database.
  const matches = databases.filter(db => db.binding === 'DB' || db.database_name === 'DB');
  const field = matches.length === 1 && matches[0].binding === 'DB' && fields[matches[0].database_id?.offsetIndex];
  if (!field || (field.id !== placeholder && !uuid.test(field.id))) {
    throw new Error('Expected one D1 binding named DB with a database UUID or the template placeholder.');
  }
  return field;
}

function withId(source, id) {
  const { start, end } = binding(source);
  return source.slice(0, start) + JSON.stringify(id) + source.slice(end);
}

function writeAtomic(file, text, mode = 0o600) {
  const temp = file + '.tmp-' + process.pid;
  try {
    fs.writeFileSync(temp, text, { mode, flag: 'wx' });
    fs.renameSync(temp, file);
  } finally {
    fs.rmSync(temp, { force: true });
  }
}

function git(args, input) {
  return spawnSync('git', args, { cwd: server, encoding: 'utf8', input });
}

function main(command, value) {
  let source = fs.readFileSync(template, 'utf8');
  if (command === 'import') {
    // A non-Git installation has no base revision. If its normalized template
    // is an upstream Git blob, take the new defaults. Otherwise preserve its
    // customized template as an ordinary, reviewable worktree change.
    const previous = fs.readFileSync(path.join(value, 'wrangler.jsonc'), 'utf8');
    const clean = withId(previous, placeholder);
    const hash = git(['hash-object', '--stdin'], clean);
    if (hash.status !== 0) throw new Error('Could not verify the previous configuration.');
    if (git(['cat-file', '-e', hash.stdout.trim()]).status !== 0) {
      writeAtomic(template, clean, fs.statSync(template).mode);
      source = clean;
    }
    const previousLocal = path.join(value, 'wrangler.local.jsonc');
    value = binding(fs.existsSync(previousLocal) ? fs.readFileSync(previousLocal, 'utf8') : previous).id;
    if (value === placeholder) return template;
    command = 'set';
  }
  const templateId = binding(source).id;
  const previous = fs.existsSync(local) ? fs.readFileSync(local, 'utf8') : '';
  const localId = previous && binding(previous).id;
  if (localId && templateId !== placeholder && localId !== templateId && command !== 'set') {
    throw new Error('Conflicting D1 bindings in wrangler.local.jsonc and wrangler.jsonc.');
  }
  const id = command === 'set' ? value : localId || templateId;
  if (command === 'id') return id === placeholder ? '' : id;
  if (command !== 'set' && id === placeholder) return template;
  if (!uuid.test(id)) throw new Error('Expected a D1 database UUID.');

  let migrated;
  if (command === 'migrate' && templateId !== placeholder) {
    const head = git(['show', 'HEAD:./wrangler.jsonc']);
    // Leave staged edits and any settings other than the D1 UUID intact.
    if (head.status === 0 && binding(head.stdout).id === placeholder &&
        git(['diff', '--cached', '--quiet', '--', 'wrangler.jsonc']).status === 0) {
      migrated = withId(source, placeholder);
      source = migrated;
    }
  }
  const rendered = withId(source, id);
  if (rendered !== previous) writeAtomic(local, rendered);
  if (migrated) writeAtomic(template, migrated, fs.statSync(template).mode);
  return local;
}

try {
  const command = process.argv[2] || 'path';
  if (!['path', 'set', 'migrate', 'import', 'id'].includes(command)) throw new Error('Unknown configuration operation.');
  console.log(main(command, process.argv[3]));
} catch (error) {
  console.error(error instanceof SyntaxError ? "Invalid Wrangler JSONC configuration." : error.message);
  process.exitCode = 1;
}
