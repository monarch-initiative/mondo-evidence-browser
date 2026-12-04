// A Mondo term's page: every evidence record about one term (the slot with
// browser_role: term), grouped by tab, at a stable URL (term.html?id=MONDO:…) that
// Mondo or OLS can link to. Each row says its statement without the subject, which is
// the page's term, and its verdict line (#24: the view spec's term_page). Rows come
// from the index's term table, clustered on term, tab and order, so a term with
// thousands of records still reads a few pages. Under the records, the term's Mondo
// synonyms that no record backs (#23), said the way the rows are.

import { renderWho } from "./auth.js";
import { ident, loadSite, openDb, readMeta } from "./db.js";
import { applyLive, columnCell, curieUrl, el, viewEvidenceCell, viewEvidenceHeader } from "./render.js";
import { recentStatuses } from "./service.js";

const LIMIT = 200; // rows per tab; the list's search shows the rest

function samePath(a, b) {
  return Boolean(a && b) && a.length === b.length && a.every((step, i) => step === b[i]);
}

// A row's statement without its subject: the term_page template for the value at its
// path (e.g. the predicate's code), filled from the row; without one, the values the
// sentence would have said (e.g. the predicate's label and the value).
function sentence(spec, row) {
  const page = spec.term_page;
  const name = (path) => path.join("__");
  const template = page.path ? page.templates[row[name(page.path)]] : null;
  if (template) return template.replace(/\{([\w.]+)\}/g, (_, p) => String(row[name(p.split("."))] ?? ""));
  const term = [spec.roles?.term, spec.roles?.term_label].filter(Boolean).map(name);
  return page.covered
    .filter((c) => !term.includes(c))
    .map((c) => row[c])
    .filter((v) => v !== null && v !== undefined && v !== "")
    .join(" ");
}

// The term's Mondo synonyms no evidence record backs (#23), from the index's table of
// them (one lookup on the term), each said as a row would be: its predicate picks the
// sentence, and its text is the statement's value (browser_role: value).
async function mondoOnly(spec, db, meta, id) {
  const page = spec.term_page;
  const value = spec.roles?.value;
  if (!meta.mondo_synonyms || !page.path || !value) return null;
  const rows = await db.query(`SELECT predicate, text FROM ${ident(meta.mondo_synonyms)} WHERE term = ?`, [id]);
  if (!rows.length) return null;
  const order = Object.keys(page.templates);
  const rank = (p) => (order.includes(p) ? order.indexOf(p) : order.length);
  rows.sort((a, b) => rank(a.predicate) - rank(b.predicate) || a.text.localeCompare(b.text));
  const said = rows.map((r) => sentence(spec, { [page.path.join("__")]: r.predicate, [value.join("__")]: r.text }));
  return el(
    "section",
    { class: "panel mondo-only" },
    el("h2", {}, "In Mondo, no evidence record ", el("span", { class: "count" }, `(${rows.length.toLocaleString()})`)),
    el("p", { class: "muted" }, "Synonyms this term has in the Mondo release that no evidence record here backs."),
    el("ul", { class: "mondo-only-list" }, said.map((text) => el("li", {}, el("span", { class: "term-sentence" }, text)))),
  );
}

// A column's name on this tab: its tab title where the schema gives one (#36).
function table(spec, tab, columns, rows) {
  const title = (c) => c.tab_titles?.[tab] ?? c.title;
  const lede = spec.term_page.lede ? spec.term_page.lede.join("__") : null;
  const head = el(
    "tr",
    {},
    el("th", { scope: "col", class: "term-statement-col" }, "Statement"),
    columns.map((c) => el("th", { scope: "col", "data-column": c.name, title: c.description || null }, title(c))),
    viewEvidenceHeader(),
  );
  const body = rows.map((row) =>
    el(
      "tr",
      { "data-key": row.key },
      el(
        "td",
        { class: "term-statement", "data-label": "Statement" },
        el("span", { class: "term-sentence" }, sentence(spec, row)),
        lede && row[lede] ? el("span", { class: "term-verdict" }, String(row[lede])) : null,
      ),
      columns.map((c) =>
        el(
          "td",
          {
            "data-column": c.name,
            "data-label": title(c),
            class: [`k-${c.kind}`, c.format ? `f-${c.format}` : ""].join(" ").trim(),
          },
          columnCell(spec, c, row[c.name]),
        ),
      ),
      viewEvidenceCell(row.key),
    ),
  );
  return el("table", { class: "records" }, el("thead", {}, head), el("tbody", {}, body));
}

async function main() {
  const status = document.getElementById("status");
  const article = document.getElementById("term");
  try {
    const { spec, config } = await loadSite();
    renderWho(document.getElementById("who"), config, el);
    const id = (new URLSearchParams(location.search).get("id") || "").trim();
    const db = await openDb(config);
    const meta = await readMeta(db);
    const termColumn = spec.columns.find((c) => samePath(c.path, spec.roles?.term));
    if (!termColumn || meta.term_column !== termColumn.name || !meta.term_table || !spec.term_page) {
      throw new Error("this index has no term lookup (a column with browser_role: term)");
    }
    const labelColumn = spec.columns.find((c) => samePath(c.path, spec.roles?.term_label));
    const shown = spec.columns.filter((c) => !spec.term_page.covered.includes(c.name));
    const names = meta.term_columns;
    const where = "term = ? AND tab = ?";
    const from = ident(meta.term_table);

    // Each tab with records in this build: its top rows, and how many there are.
    const tabs = spec.tabs.values.filter((t) => meta.tab_counts?.[t.value]);
    const found = [];
    for (const tab of tabs) {
      const rows = await db.query(
        `SELECT ${names.map(ident).join(", ")} FROM ${from} WHERE ${where} ORDER BY row LIMIT ${LIMIT}`,
        [id, tab.value],
      );
      const count = rows.length < LIMIT ? rows.length : (await db.query(`SELECT count(*) AS n FROM ${from} WHERE ${where}`, [id, tab.value]))[0].n;
      found.push({ tab, rows, count });
    }
    const unbacked = id ? await mondoOnly(spec, db, meta, id) : null;
    status.remove();
    const total = found.reduce((sum, f) => sum + f.count, 0);
    const label = labelColumn ? found.flatMap((f) => f.rows).find((r) => r[labelColumn.name])?.[labelColumn.name] : null;
    const url = curieUrl(spec, id);
    const idPart = url ? el("a", { href: url, rel: "noopener", target: "_blank", class: "term-id" }, id) : el("span", { class: "term-id" }, id);
    document.title = label ? `${label} (${id})` : id || "Mondo term";
    const crumbs = el("p", { class: "crumbs" }, el("a", { href: "index.html" }, "Records"), " › ", el("code", {}, id || "—"));
    if (!total) {
      article.replaceChildren(
        crumbs,
        el("h1", {}, idPart),
        el("p", {}, id ? `No evidence records for ${id} in this index (${meta.record_count.toLocaleString()} records, built ${meta.built_at}).` : "No Mondo term was given."),
        unbacked,
        el("p", {}, el("a", { href: "index.html" }, "Back to the records")),
      );
      return;
    }
    const counts = found.filter((f) => f.count).map((f) => `${f.tab.title} ${f.count.toLocaleString()}`);
    article.replaceChildren(
      crumbs,
      el("h1", {}, label ? `${label} ` : "", "(", idPart, ")"),
      el("p", { class: "lede" }, `${total.toLocaleString()} evidence ${total === 1 ? "record" : "records"} about this term (${counts.join(" · ")}).`),
      ...found.map(({ tab, rows, count }) =>
        el(
          "section",
          { class: "panel term-tab", "data-tab": tab.value },
          el("h2", {}, tab.title, " ", el("span", { class: "count" }, `(${count.toLocaleString()})`)),
          tab.description ? el("p", { class: "muted" }, tab.description) : null,
          rows.length ? el("div", { class: "table-scroll" }, table(spec, tab.value, shown, rows)) : el("p", { class: "empty" }, "None."),
          count > rows.length
            ? el(
                "a",
                { class: "term-more", href: `index.html?tab=${encodeURIComponent(tab.value)}&q=${encodeURIComponent(id)}` },
                `Showing the top ${rows.length.toLocaleString()} of ${count.toLocaleString()}: see them all in the list`,
              )
            : null,
        ),
      ),
      unbacked,
    );
    recentStatuses(config).then((live) => applyLive(article, spec, live));
  } catch (error) {
    status.textContent = `Could not load the term: ${error.message}`;
    status.classList.add("error");
    throw error;
  } finally {
    document.body.dataset.loading = "false";
  }
}

main();
