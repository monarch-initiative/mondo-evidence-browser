// Site config, view spec and the SQLite index, read lazily over HTTP range requests.
//
// The index is opened with sql.js-httpvfs (vendored by the build, loaded as a
// classic script that defines window.createDbWorker). Only the pages a query
// touches are fetched, so a 300K-record index never comes down whole.

const siteRoot = new URL(".", document.baseURI);

export function siteUrl(path) {
  return new URL(path, siteRoot).href;
}

// A file the page's head already asked for (window.mebEarly) is taken from there, once.
export async function loadJSON(path) {
  const early = window.mebEarly?.[path];
  if (early) delete window.mebEarly[path];
  const response = await (early ?? fetch(siteUrl(path), { cache: "no-cache" }));
  if (!response.ok) throw new Error(`${path}: HTTP ${response.status}`);
  return response.json();
}

export async function loadSite() {
  const [spec, config] = await Promise.all([loadJSON("view-spec.json"), loadJSON("config.json")]);
  if (spec.schema.version !== config.schema_version) {
    throw new Error(
      `view-spec.json (schema ${spec.schema.version}) and config.json ` +
        `(schema ${config.schema_version}) come from different builds`,
    );
  }
  return { spec, config };
}

export async function openDb(config) {
  const db = { ...config.db };
  if (db.url) db.url = siteUrl(db.url);
  if (db.urlPrefix) db.urlPrefix = siteUrl(db.urlPrefix);
  const worker = await window.createDbWorker(
    [{ from: "inline", config: db }],
    siteUrl("vendor/sql.js-httpvfs/sqlite.worker.js"),
    siteUrl("vendor/sql.js-httpvfs/sql-wasm.wasm"),
  );
  const handle = {
    query: (sql, params = []) => worker.db.query(sql, params),
    bytesRead: async () => worker.worker.bytesRead,
  };
  // Exposed for the browser smoke tests, which check that reads stay lazy.
  window.__meb = handle;
  return handle;
}

// The database and its metadata, opened the first time something asks for them.
export function lazyIndex(config) {
  let opened = null;
  return () => {
    opened ??= openDb(config).then(async (db) => ({ db, meta: await readMeta(db) }));
    return opened;
  };
}

export async function readMeta(db) {
  const rows = await db.query("SELECT key, value FROM meta");
  return Object.fromEntries(rows.map((r) => [r.key, JSON.parse(r.value)]));
}

// Quote an identifier that comes from the schema.
export function ident(name) {
  return '"' + String(name).replaceAll('"', '""') + '"';
}

// The file (of config.records) that holds a record: named by the first hex digits of its
// id's SHA-256, as the build's shard_of (lookup.py) does.
async function recordFileUrl({ url, shard_width: width }, key) {
  const hash = new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(key)));
  const hex = Array.from(hash, (byte) => byte.toString(16).padStart(2, "0")).join("");
  return siteUrl(`${url}${hex.slice(0, width)}.json.gz`);
}

// One full record, from its small file, without the database; null if there is none.
export async function getRecord(config, key) {
  const response = await fetch(await recordFileUrl(config.records, key));
  if (response.status === 404) return null;
  if (!response.ok) throw new Error(`the record's file: HTTP ${response.status}`);
  const bytes = new Uint8Array(await response.arrayBuffer());
  // A host may already have unpacked a .gz file on the way (Content-Encoding).
  const packed = bytes[0] === 0x1f && bytes[1] === 0x8b;
  const body = new Blob([bytes]).stream();
  const text = await new Response(packed ? body.pipeThrough(new DecompressionStream("gzip")) : body).text();
  return JSON.parse(text)[key] ?? null;
}

// The record that has an earlier record id's statement now (records renamed when the
// packet format changed), or null. Needs the index's alias table (meta.alias_table).
export async function currentKey(db, meta, alias) {
  if (!meta.alias_table) return null;
  const rows = await db.query(`SELECT key FROM ${ident(meta.alias_table)} WHERE alias = ?`, [alias]);
  return rows.length ? rows[0].key : null;
}
