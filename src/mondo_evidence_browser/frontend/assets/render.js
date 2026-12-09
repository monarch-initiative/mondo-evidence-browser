// Generic, schema-driven rendering. Nothing here knows any slot by name: values are
// rendered from the view spec (slot kind, range, format and layout annotations).

import { contributionChart } from "./charts.js";

export function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value === null || value === undefined || value === false) continue;
    if (key === "class") node.className = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value === true ? "" : value);
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

export function isEmpty(value) {
  return (
    value === null ||
    value === undefined ||
    value === "" ||
    (Array.isArray(value) && value.length === 0) ||
    (typeof value === "object" && !Array.isArray(value) && Object.keys(value).length === 0)
  );
}

// A record's value for a browser_role (see the schema), undefined without that role.
export function byRole(spec, record, role) {
  return spec.roles?.[role] ? getPath(record, spec.roles[role]) : undefined;
}

export function getPath(obj, path) {
  let value = obj;
  for (const step of path) {
    if (value === null || typeof value !== "object") return undefined;
    value = value[step];
  }
  return value;
}

export function enumEntry(spec, enumName, value) {
  return (spec.enums[enumName] || []).find((v) => v.value === value);
}

// The term page of a Mondo term (browser_role: term): all its evidence records.
export function termHref(value) {
  return `term.html?id=${encodeURIComponent(value)}`;
}

function termLink(value) {
  return el("a", { href: termHref(value), class: "term-link", title: `All evidence for ${value}` }, String(value));
}

function isTermPath(spec, path) {
  const term = spec.roles?.term;
  return Boolean(term) && term.length === path.length && term.every((step, i) => step === path[i]);
}

// Where an id links to (#38): its prefix's template from config/links.yaml (in the spec
// as `links`), which goes straight to the source; any other prefix goes through the
// default (bioregistry.io). Plain URLs link to themselves.
export function curieUrl(spec, value) {
  if (typeof value !== "string") return null;
  if (/^https?:\/\//.test(value)) return value;
  const match = /^([A-Za-z][\w.-]*):([^\s/]+)$/.exec(value);
  if (!match || !spec.links) return null;
  const [, prefix, id] = match;
  const key = Object.keys(spec.links.prefixes).find((p) => p.toLowerCase() === prefix.toLowerCase());
  const template = key ? spec.links.prefixes[key] : spec.links.default;
  return template.replaceAll("{prefix}", prefix).replaceAll("{id}", id);
}

export function formatNumber(value, format) {
  if (value === null || value === undefined) return format === "score" ? "unscored" : "—";
  if (format === "score") return (value >= 0 ? "+" : "") + value.toFixed(3);
  return Number.isInteger(value) ? String(value) : String(Math.round(value * 1000) / 1000);
}

export function scoreMeter(value) {
  const cls = value > 0 ? "pos" : value < 0 ? "neg" : "none";
  const fill = el("span", { class: "meter-fill" });
  if (value !== null && value !== undefined) {
    const half = Math.abs(value) * 50;
    fill.style.left = value >= 0 ? "50%" : `${50 - half}%`;
    fill.style.width = `${half}%`;
  }
  return el(
    "span",
    { class: `meter ${cls}` },
    el("span", { class: "meter-track" }, fill),
    el("span", { class: "meter-num" }, formatNumber(value, "score")),
  );
}

// A scalar (non-class) value, for both table cells and the detail view.
export function renderScalar(spec, kind, value, { format = null, enumName = null, labels = null } = {}) {
  if (value === null || value === undefined) return el("span", { class: "muted" }, "—");
  if (format === "score") return scoreMeter(value);
  // Ids the schema marks with browser_labels read by name (e.g. "Disease Ontology").
  const name = labels ? spec.labels?.[labels]?.[value] : null;
  if (name) return el("span", { title: value }, name);
  if (kind === "enum") {
    const entry = enumEntry(spec, enumName, value);
    return el(
      "span",
      { class: `badge badge-${String(value).toLowerCase()}`, title: entry?.description || null },
      entry?.title || value,
    );
  }
  if (format === "badge") return el("span", { class: "badge" }, value);
  if (kind === "boolean") return document.createTextNode(value ? "yes" : "no");
  if (kind === "number" || kind === "integer") {
    return document.createTextNode(formatNumber(value, format));
  }
  // CURIE-typed values and plain URLs become links.
  const url = curieUrl(spec, value);
  const linkable = kind === "curie" || format === "curie" || /^https?:\/\//.test(String(value));
  if (url && linkable) return el("a", { href: url, rel: "noopener", target: "_blank" }, value);
  return document.createTextNode(String(value));
}

export function renderList(spec, kind, values, opts) {
  return el(
    "span",
    { class: "chips" },
    values.map((v) => el("span", { class: "chip" }, renderScalar(spec, kind, v, opts))),
  );
}

// The class to render an object as: the more specific class named by its `type`
// designator when it is a descendant of the declared range, else the declared range;
// then the browser's overlay of that class, if the schema has one (browser_overlay).
export function resolveClass(spec, declared, obj) {
  let name = declared;
  const named = obj && typeof obj === "object" ? obj.type : null;
  if (named && named !== declared && spec.classes[named]?.ancestors.includes(declared)) name = named;
  return spec.overlays?.[name] ?? name;
}

// The record-level values renderers need (the record's Mondo term), from the spec's roles,
// and its statement as a sentence (fresh nodes on each call: its ids are links).
export function recordContext(spec, record) {
  const at = (role) => byRole(spec, record, role);
  return { term: at("term"), termLabel: at("term_label"), statement: () => recordHeading(spec, record) };
}

function slotWithRole(cls, role) {
  return cls.slots.find((s) => s.role === role);
}

// A slot's value by role; for an object-valued slot with browser_field, that field of it
// (a predicate shows by its label).
function valueWithRole(cls, obj, role) {
  const slot = slotWithRole(cls, role);
  const value = slot ? obj[slot.name] : undefined;
  return slot?.field && value && typeof value === "object" ? value[slot.field] : value;
}

// A role's value on an object or, failing that, on the objects it holds (the first of
// a list), e.g. the label of the record a source's claim was found in.
function deepValueWithRole(spec, cls, obj, role, depth = 0) {
  const direct = valueWithRole(cls, obj, role);
  if (!isEmpty(direct) || depth > 2 || !obj || typeof obj !== "object") return direct;
  for (const slot of cls.slots) {
    if (slot.kind !== "class" || isEmpty(obj[slot.name])) continue;
    const value = obj[slot.name];
    const first = Array.isArray(value) ? value[0] : value;
    const inner = spec.classes[resolveClass(spec, slot.class, first)];
    const found = inner ? deepValueWithRole(spec, inner, first, role, depth + 1) : undefined;
    if (!isEmpty(found)) return found;
  }
  return undefined;
}

// An item's slots that its card does not show (those without a role), or null.
function restOf(spec, className, item, depth, ctx) {
  const cls = spec.classes[className];
  // A slot shown up front by one of its fields (browser_field: a predicate's label) is
  // shown in full here too, so nothing in it is only in the raw record.
  const used = cls.slots.filter((s) => s.role && !s.field).map((s) => s.name);
  const left = cls.slots.some((s) => !used.includes(s.name) && s.layout !== "hidden" && !isEmpty(item[s.name]));
  return left ? renderObject(spec, className, item, depth, { skip: used, ctx }) : null;
}

// Everything a box does not show up front, one click away.
function fullEvidence(content) {
  return el("details", { class: "more" }, el("summary", {}, "Full evidence"), content);
}

function linkOrText(spec, value, kind = "curie") {
  return isEmpty(value) ? null : renderScalar(spec, kind, value, { format: "curie" });
}

// The arrow between a source's term and the Mondo term, saying how the packet resolved
// one to the other: the step's predicate (by its label: "exact match") and the mapping
// set it comes from (by file name, linked).
function mappingLink(spec, cls, item) {
  const stepSlot = (role) => {
    for (const c of Object.values(spec.classes)) {
      const slot = c.slots.find((s) => s.role === role);
      if (slot) return slot;
    }
    return null;
  };
  const predicate = deepValueWithRole(spec, cls, item, "mapping_predicate");
  const labels = stepSlot("mapping_predicate")?.labels;
  const how = isEmpty(predicate) ? null : spec.labels?.[labels]?.[predicate] || predicate;
  const via = deepValueWithRole(spec, cls, item, "via");
  const file = isEmpty(via) ? null : String(via).replace(/\/+$/, "").split("/").pop();
  const words = [how || "mapped to", file ? `(${file})` : null].filter(Boolean).join(" ");
  return el(
    "span",
    { class: "mapping-link", "aria-label": words },
    how ? el("span", { class: "mapping-how" }, how) : null,
    el("span", { class: "mapping-arrow", "aria-hidden": "true" }, "⟷"),
    file
      ? el("a", { class: "mapping-via", href: String(via), rel: "noopener", target: "_blank", title: String(via) }, file)
      : null,
  );
}

function term(spec, id, label, origin) {
  return el(
    "div",
    { class: "term" },
    el("span", { class: "term-origin" }, origin),
    el("span", { class: "term-label" }, label || "—"),
    id ? el("span", { class: "term-id" }, linkOrText(spec, id)) : null,
  );
}

// Renderers a class can ask for with browser_renderer. Each reads slots by their
// browser_role, never by name, and shows any other visible slots generically.
const RENDERERS = {
  // A source's own claim (#6): its record ⟷ the Mondo term, and what it asserts; the
  // rest (resolution chain, release, …) folded.
  mapping(spec, className, item, depth, ctx) {
    const cls = spec.classes[className];
    const role = (r) => deepValueWithRole(spec, cls, item, r);
    const sourceId = role("source_id");
    const source = role("source_name") || spec.labels?.resources?.[sourceId] || sourceId || "Another source";
    const predicate = role("source_predicate");
    const assertion = role("source_assertion");
    // Inside an evidence line's box the line names the source and the kind of evidence,
    // and folds the rest.
    const inLine = Boolean(ctx?.inLine);
    const rest = inLine ? null : restOf(spec, className, item, depth, ctx);
    const claim = isEmpty(assertion) ? null : [predicate, assertion].filter((x) => !isEmpty(x)).join(": ");
    // Drawn as the argument the curators' mockup makes (#6): the source's term maps to the
    // Mondo term (⟷), and what the source says hangs off its own term, joined by a line.
    // What each part a curator can vote on (#45) is about, by the part's role, and the
    // box's parts its statement can name (browser_statement).
    const about = {
      mapping: [role("source_term"), "⟷", ctx?.term].filter((x) => !isEmpty(x)).join(" "),
      source_assertion: claim,
    };
    const named = (id, label) => (isEmpty(id) ? null : isEmpty(label) ? String(id) : `${id} (${label})`);
    const mappingPredicate = deepValueWithRole(spec, cls, item, "mapping_predicate");
    const mappingLabels = Object.values(spec.classes)
      .flatMap((c) => c.slots)
      .find((s) => s.role === "mapping_predicate")?.labels;
    const parts = {
      source,
      source_term: named(role("source_term"), role("source_term_label")),
      source_label: role("source_term_label") || role("source_term"),
      term: named(ctx?.term, ctx?.termLabel),
      mapping_predicate: isEmpty(mappingPredicate)
        ? null
        : spec.labels?.[mappingLabels]?.[mappingPredicate] || mappingPredicate,
      source_predicate: predicate,
      source_assertion: assertion,
    };
    return el(
      "article",
      { class: "mapping", "data-class": className, "data-item": isEmpty(item.id) ? null : item.id },
      inLine
        ? null
        : el("header", {}, el("span", { class: "kind" }, cls.title || className), el("span", { class: "source" }, source)),
      el(
        "div",
        { class: "mapping-pair" },
        el(
          "div",
          { class: "source-side" },
          term(spec, role("source_term"), role("source_term_label"), source),
          claim ? el("span", { class: "connector", "aria-hidden": "true" }) : null,
          claim ? el("p", { class: "assertion" }, claim) : null,
        ),
        mappingLink(spec, cls, item),
        term(spec, ctx?.term, ctx?.termLabel, "Mondo"),
      ),
      voteRows(spec, cls, about, parts),
      rest ? fullEvidence(rest) : null,
    );
  },
  // An evidence line (#6: one "Supported by" box): its source, which way and how
  // strongly, what it says, its evidence items, and the rest folded.
  line(spec, className, line, depth, ctx) {
    const cls = spec.classes[className];
    const direction = valueWithRole(cls, line, "direction");
    const strength = valueWithRole(cls, line, "strength");
    const summary = valueWithRole(cls, line, "line_summary");
    const sourceId = deepValueWithRole(spec, cls, line, "source_id");
    const source = sourceId ? spec.labels?.resources?.[sourceId] || sourceId : null;
    const itemsSlot = slotWithRole(cls, "items");
    const items = itemsSlot ? line[itemsSlot.name] || [] : [];
    const used = cls.slots.filter((s) => s.role).map((s) => s.name);
    const anchor = valueWithRole(cls, line, "anchor");
    const inLine = { ...ctx, inLine: true };
    // Items with a card of their own (a source's claim) show up front; the rest of every
    // item, the items without one (a record, a computed score) and the line's own
    // details go in one fold.
    const classOf = (item) => resolveClass(spec, itemsSlot.class, item);
    const carded = items.filter((item) => spec.classes[classOf(item)]?.renderer);
    // The kind of evidence, from the carded items' classes (e.g. "Mapping").
    const kinds = [...new Set(carded.map((item) => spec.classes[classOf(item)]?.title).filter(Boolean))];
    const folded = [
      ...items.map((item) =>
        spec.classes[classOf(item)]?.renderer
          ? restOf(spec, classOf(item), item, depth + 1, inLine)
          : renderObject(spec, classOf(item), item, depth + 1, { ctx: inLine }),
      ),
      renderObject(spec, className, line, depth, { skip: used, ctx }),
    ].filter(Boolean);
    return el(
      "section",
      { class: "line", "data-class": className, id: isEmpty(anchor) ? null : `line-${anchor}` },
      el(
        "p",
        { class: `line-head dir-${String(direction || "").toLowerCase()}` },
        source ? el("span", { class: "line-source" }, source) : null,
        kinds.map((kind) => el("span", { class: "kind" }, kind)),
        direction ? el("span", { class: "dir" }, String(direction)) : null,
        strength ? el("span", { class: "strength" }, `${strength} evidence`) : null,
      ),
      // What the line says, then its supports (and the votes on them, #45).
      isEmpty(summary) ? null : el("p", { class: "line-summary" }, String(summary)),
      carded.map((item) => rendered(spec, classOf(item), item, depth + 1, inLine)),
      fullEvidence(folded),
    );
  },
  // A score: each line's contribution drawn as a bar, then every number as usual.
  score(spec, className, score, depth, ctx) {
    return el(
      "div",
      { class: "score-maths", "data-class": className },
      contributionChart(spec, className, score),
      renderObject(spec, className, score, depth, { ctx }),
    );
  },
};

function rendered(spec, className, obj, depth, ctx) {
  const renderer = RENDERERS[spec.classes[className]?.renderer];
  return renderer ? renderer(spec, className, obj, depth, ctx) : renderObject(spec, className, obj, depth, { ctx });
}

export function slotTitle(slot) {
  return slot.title || slot.name.replaceAll("_", " ");
}

function rawValue(value) {
  return el("pre", { class: "raw-inline" }, JSON.stringify(value, null, 2));
}

function renderTable(spec, className, items) {
  const cls = spec.classes[className];
  const slots = cls.slots.filter((s) => items.some((item) => !isEmpty(item?.[s.name])));
  const wrap = el(
    "div",
    { class: "detail-wrap" },
    el(
      "table",
      { class: "detail-table", "data-class": className },
      el(
        "thead",
        {},
        el(
          "tr",
          {},
          slots.map((s) =>
            el("th", { title: s.description || null, class: s.description ? "has-help" : null }, slotTitle(s)),
          ),
        ),
      ),
      el(
        "tbody",
        {},
        items.map((item) =>
          el(
            "tr",
            {},
            slots.map((s) =>
              el(
                "td",
                {
                  "data-slot": s.name,
                  "data-label": slotTitle(s),
                  title: s.description ? `${slotTitle(s)}: ${s.description}` : null,
                  class: s.kind === "number" || s.kind === "integer" ? "num" : null,
                },
                renderValue(spec, s, item?.[s.name], 2),
              ),
            ),
          ),
        ),
      ),
    ),
  );
  // Stack rows into label-value pairs only when the table really does not fit, so the
  // decision holds for any font and any width (re-checked whenever the width changes).
  const fit = () => {
    wrap.classList.remove("stacked");
    if (wrap.scrollWidth > wrap.clientWidth + 1) wrap.classList.add("stacked");
  };
  new ResizeObserver(fit).observe(wrap);
  return wrap;
}

// Any value of a slot, recursively. `depth` only limits nesting of headings; `ctx` is
// what renderers need from the record (see recordContext).
export function renderValue(spec, slot, value, depth = 0, ctx = null) {
  if (isEmpty(value)) return el("span", { class: "muted" }, "—");
  if (slot.layout === "hidden") return null;
  // A reference to an object by its id (e.g. a source, "infores:omim"): the id, linked.
  const isRef = (v) => typeof v === "string";
  if (slot.kind === "class" && (Array.isArray(value) ? value.every(isRef) : isRef(value))) {
    const refs = Array.isArray(value) ? value : [value];
    return refs.length === 1
      ? renderScalar(spec, "curie", refs[0], { format: "curie" })
      : renderList(spec, "curie", refs, { format: "curie" });
  }
  if (slot.kind === "class") {
    const items = slot.multivalued ? (Array.isArray(value) ? value : [value]) : null;
    if (items) {
      if (slot.layout === "table") return renderTable(spec, slot.class, items);
      return el(
        "ol",
        { class: "cards" },
        items.map((item) => {
          const cls = resolveClass(spec, slot.class, item);
          const plain = !spec.classes[cls]?.renderer;
          return el("li", { class: plain ? "card" : "card-rendered" }, rendered(spec, cls, item, depth + 1, ctx));
        }),
      );
    }
    return rendered(spec, resolveClass(spec, slot.class, value), value, depth + 1, ctx);
  }
  const opts = { format: slot.format, enumName: slot.enum, labels: slot.labels };
  if (Array.isArray(value)) return renderList(spec, slot.kind, value, opts);
  if (typeof value === "object") return rawValue(value);
  return renderScalar(spec, slot.kind, value, opts);
}

// An object as a definition list of its class's slots, in schema order. Fields the
// schema does not know (a newer source schema) are shown raw, never dropped.
export function renderObject(spec, className, obj, depth = 0, { skip = [], only = null, ctx = null } = {}) {
  const cls = spec.classes[className];
  if (!cls || typeof obj !== "object" || obj === null) return rawValue(obj);
  const known = new Set(cls.slots.map((s) => s.name));
  const rows = [];
  for (const slot of cls.slots) {
    if (only && !only.includes(slot.name)) continue;
    if (skip.includes(slot.name) || slot.layout === "hidden" || isEmpty(obj[slot.name])) continue;
    // Lists of objects (tables, cards) get the full width under their label.
    const wide = slot.kind === "class" && slot.multivalued;
    const ddClass = wide ? "wide" : slot.kind === "class" ? "nested" : null;
    rows.push(
      el(
        "dt",
        {
          title: slot.description || null,
          class: [wide ? "wide" : "", slot.description ? "has-help" : ""].join(" ").trim() || null,
        },
        slotTitle(slot),
      ),
      el("dd", { "data-slot": slot.name, class: ddClass }, renderValue(spec, slot, obj[slot.name], depth, ctx)),
    );
  }
  // Fields the schema does not know: shown raw, never dropped (not when picking `only`).
  const unknown = only ? [] : Object.keys(obj).filter((k) => !known.has(k) && !isEmpty(obj[k]));
  for (const key of unknown) {
    rows.push(el("dt", { class: "unknown", title: "Not in the schema" }, key), el("dd", {}, rawValue(obj[key])));
  }
  return el("dl", { class: "object", "data-class": className }, rows);
}

// Fill a "{a.b} ... {c}" template from a record.
// "2026-10-21T18:49:55+00:00" reads as "21 Oct 2026, 18:49 UTC" in headings.
export function readableTime(value) {
  if (typeof value !== "string" || !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/.test(value)) return value;
  const time = new Date(value);
  if (Number.isNaN(time.getTime())) return value;
  const text = time.toLocaleString("en-GB", {
    day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", timeZone: "UTC",
  });
  return `${text} UTC`;
}

export function fillTemplate(template, record) {
  if (!template) return null;
  return template.replace(/\{([\w.]+)\}/g, (_, path) => {
    const value = getPath(record, path.split("."));
    return value === undefined || value === null ? "" : String(readableTime(value));
  });
}

// The slot at a path from the root class, or null.
export function slotAtPath(spec, path) {
  let className = spec.root;
  let slot = null;
  for (const step of path) {
    slot = spec.classes[className]?.slots.find((s) => s.name === step) ?? null;
    if (!slot) return null;
    className = spec.overlays?.[slot.class] ?? slot.class;
  }
  return slot;
}

// The paths a template uses, e.g. ["statement.subject", ...].
export function templatePaths(template) {
  return [...(template || "").matchAll(/\{([\w.]+)\}/g)].map((m) => m[1]);
}

// A template as page content: identifiers (curie slots) become links.
export function fillHeading(spec, template, record) {
  if (!template) return [];
  const parts = [];
  let last = 0;
  for (const match of template.matchAll(/\{([\w.]+)\}/g)) {
    parts.push(template.slice(last, match.index));
    const path = match[1].split(".");
    const value = getPath(record, path);
    const slot = slotAtPath(spec, path);
    const curie = slot && (slot.kind === "curie" || slot.format === "curie");
    if (value !== undefined && value !== null) {
      if (isTermPath(spec, path)) parts.push(termLink(value));
      else parts.push(curie ? renderScalar(spec, "curie", value, { format: "curie" }) : String(readableTime(value)));
    }
    last = match.index + match[0].length;
  }
  parts.push(template.slice(last));
  return parts;
}

// Curators' current reviews as evidence (#43): one box per review whose outcome says
// which way it points (browser_support on the option), under the history class's
// browser_support title ("Expert knowledge"): who, their ORCID, their rationale. Not
// part of the score, which is the packet's. Returns the boxes ([] if none).
export function expertSupport(spec, decisions, current) {
  const cls = spec.classes[spec.history];
  const field = (spec.form?.fields || []).find((f) => f.options?.some((o) => o.support));
  const idSlot = cls?.slots.find((s) => s.role === "id")?.name;
  if (!cls?.support_title || !field || !idSlot) return [];
  const byId = new Map(decisions.map((d) => [d[idSlot], d]));
  return current.flatMap(({ decision_id: id, out_of_date: outOfDate }) => {
    const decision = byId.get(id);
    const option = decision && field.options.find((o) => o.value === decision[field.name]);
    if (!option?.support) return [];
    const role = (r) => deepValueWithRole(spec, cls, decision, r);
    const orcid = role("reviewer_id");
    const rationale = role("rationale");
    const when = role("decided_at");
    return [
      el(
        "section",
        { class: "line expert", "data-decision": id },
        el(
          "p",
          { class: `line-head dir-${option.support}` },
          el("span", { class: "line-source" }, fillTemplate(cls.reviewer_template, decision) || String(orcid || "A curator")),
          el("span", { class: "kind" }, cls.support_title),
          el("span", { class: "dir" }, option.support),
        ),
        el(
          "p",
          { class: "expert-who" },
          isEmpty(orcid) ? null : renderScalar(spec, "curie", orcid, { format: "curie" }),
          ` · ${option.title}`,
          isEmpty(when) ? null : ` · ${readableTime(when)}`,
        ),
        isEmpty(rationale) ? null : el("blockquote", { class: "expert-rationale" }, String(rationale)),
        el(
          "p",
          { class: "line-summary" },
          outOfDate ? "Given on an older version of this evidence. " : "",
          "Not counted in the score, which is mondo-ai's, from the evidence packet.",
        ),
      ),
    ];
  });
}

// Support curators added (#44): one box per addition, as the addition form's
// browser_support kind ("Reported in literature"), pointing the way its direction
// option says (browser_support): the paper (linked) and its title, who confirmed it
// and when, their note. Not part of the score, which is the packet's. The curator who
// added one can withdraw it (``onWithdraw(id)`` resolves to an error message or null).
// Returns the boxes ([] if none).
export function addedSupport(spec, additions, { user = null, onWithdraw = null } = {}) {
  const form = spec.addition;
  const cls = form && spec.classes[form.record_class];
  if (!cls) return [];
  const direction = form.fields.find((f) => f.options?.some((o) => o.support));
  const me = orcidId(user?.orcid);
  return additions.flatMap((addition) => {
    const role = (r) => deepValueWithRole(spec, cls, addition, r);
    const option = direction?.options.find((o) => o.value === addition[direction.name]);
    const paper = role("publication");
    const title = role("publication_title");
    const note = role("rationale");
    const when = role("decided_at");
    const id = role("id");
    const curator = addition.curator || {};
    const mine = me && orcidId(curator.orcid) === me;
    const problem = el("p", { class: "withdraw-error error", role: "alert", hidden: true });
    const withdraw =
      mine && onWithdraw
        ? el(
            "button",
            {
              type: "button",
              class: "link withdraw",
              onclick: async () => {
                const error = await onWithdraw(id);
                if (error) Object.assign(problem, { hidden: false, textContent: error });
              },
            },
            "Withdraw",
          )
        : null;
    return [
      el(
        "section",
        { class: "line added", "data-addition": id },
        el(
          "p",
          { class: `line-head dir-${option?.support || ""}`.trim() },
          el("span", { class: "line-source" }, isEmpty(paper) ? "A paper" : renderScalar(spec, "curie", paper, { format: "curie" })),
          form.support_title ? el("span", { class: "kind" }, form.support_title) : null,
          option?.support ? el("span", { class: "dir" }, option.support) : null,
        ),
        isEmpty(title) ? null : el("p", { class: "added-title" }, String(title)),
        el(
          "p",
          { class: "expert-who" },
          `Confirmed by ${curator.name || "a curator"}`,
          isEmpty(curator.orcid) ? null : [" · ", renderScalar(spec, "curie", curator.orcid, { format: "curie" })],
          isEmpty(when) ? null : ` · ${readableTime(when)}`,
          withdraw ? [" · ", withdraw] : null,
        ),
        isEmpty(note) ? null : el("blockquote", { class: "expert-rationale" }, String(note)),
        problem,
        el(
          "p",
          { class: "line-summary" },
          addition.out_of_date ? "Added to an older version of this evidence. " : "",
          "Not counted in the score, which is mondo-ai's, from the evidence packet.",
        ),
      ),
    ];
  });
}

// The parts of a support curators can agree or disagree with (#45: the class's
// browser_votes, e.g. the mapping and what the source asserts), one row each, saying
// what the part is about: its statement (browser_statement) when the box has every part
// the statement names, else its title and what it is about. The record page fills in the
// votes (fillVotes).
function voteRows(spec, cls, about, parts = {}) {
  const aspects = (spec.vote?.aspects || []).filter((a) => cls.votes?.includes(a.value));
  if (!aspects.length) return null;
  return el(
    "div",
    { class: "support-votes" },
    aspects.map((aspect) =>
      el(
        "div",
        { class: "vote-row", "data-aspect": aspect.value },
        el(
          "p",
          { class: "vote-about" },
          ...(statement(aspect.statement, parts) !== null
            ? [el("span", { class: "vote-statement", title: aspect.description || null }, statement(aspect.statement, parts))]
            : [
                el("span", { class: "vote-aspect", title: aspect.description || null }, aspect.title),
                isEmpty(about[aspect.role]) ? null : el("span", { class: "vote-quote" }, about[aspect.role]),
              ]),
        ),
        el("span", { class: "vote-buttons" }),
        el("span", { class: "vote-tally" }),
        el("ul", { class: "vote-notes" }),
        el("div", { class: "vote-note-form" }),
      ),
    ),
  );
}

// A vote's statement filled in from a box's parts ("{a x}": x after a or an), or null
// when the box lacks a part it names.
function statement(template, parts) {
  if (!template) return null;
  let missing = false;
  const text = template.replace(/\{(a )?(\w+)\}/g, (_, article, name) => {
    const value = parts[name];
    if (isEmpty(value)) missing = true;
    const word = String(value ?? "");
    return article ? `${/^[aeiou]/i.test(word) ? "an" : "a"} ${word}` : word;
  });
  return missing ? null : text;
}

// "1 agrees, 2 disagree": a tally of current votes by the vote field's options, in
// their order, each option's title as a verb.
function tally(field, votes) {
  const parts = field.options
    .map((o) => [o, votes.filter((v) => v[field.name] === o.value).length])
    .filter(([, n]) => n)
    .map(([o, n]) => `${n} ${o.title.toLowerCase()}${n === 1 ? "s" : ""}`);
  return parts.length ? parts.join(", ") : "No votes yet";
}

// The 16-digit iD in any spelling of an ORCID (bare, ORCID:…, https://orcid.org/…).
function orcidId(value) {
  return String(value || "").match(/\d{4}-\d{4}-\d{4}-\d{3}[\dX]/)?.[0] ?? null;
}

// Fill each part's row with the curators' current votes (from the service): the tally,
// who voted which way and their notes, and for a curator who can vote, a button per
// quick option (👍 / 👎, by the option's browser_support) and a note to add after.
// ``onVote(item, aspect, value, note)`` records a vote and resolves to an error
// message, or null.
export function fillVotes(spec, root, votes, { user = null, onVote = null } = {}) {
  const field = spec.vote?.fields.find((f) => f.quick?.length);
  const noteField = spec.vote?.fields.find((f) => f.role === "rationale");
  if (!field) return;
  const icons = { supports: "👍", disputes: "👎" };
  for (const box of root.querySelectorAll("[data-item]")) {
    const item = box.dataset.item;
    for (const row of box.querySelectorAll(".vote-row")) {
      const aspect = row.dataset.aspect;
      const here = votes.filter((v) => v.item_id === item && v.aspect === aspect);
      const current = here.filter((v) => !v.out_of_date);
      const older = here.length - current.length;
      const me = orcidId(user?.orcid);
      const mine = me ? current.find((v) => orcidId(v.curator?.orcid) === me) : null;
      const who = (v) => v.curator?.name || v.curator?.orcid || "A curator";
      const optionOf = (v) => field.options.find((o) => o.value === v[field.name]);
      row.querySelector(".vote-tally").textContent = tally(field, current);
      row.querySelector(".vote-tally").title = current.map((v) => `${who(v)}: ${optionOf(v)?.title}`).join("\n");
      if (older) row.querySelector(".vote-tally").title += `${current.length ? "\n" : ""}${older} on an older version`;
      row.querySelector(".vote-notes").replaceChildren(
        ...current
          .filter((v) => noteField && !isEmpty(v[noteField.name]))
          .map((v) => el("li", {}, el("span", { class: "vote-who" }, `${who(v)} (${optionOf(v)?.title}): `), String(v[noteField.name]))),
      );
      // A refused vote says why, under the row (only then: the page has one sign-off
      // message, and this is not it).
      const record = async (value, note) => {
        const problem = await onVote(item, aspect, value, note);
        row.querySelector(".vote-error")?.remove();
        if (problem) row.append(el("p", { class: "vote-error error", role: "alert" }, problem));
      };
      row.querySelector(".vote-buttons").replaceChildren(
        ...(user && onVote
          ? [
              ...field.quick.map((value) => {
                const option = field.options.find((o) => o.value === value);
                return el(
                  "button",
                  {
                    type: "button",
                    class: `vote vote-${option.support || value}`,
                    "aria-pressed": String(mine?.[field.name] === value),
                    title: option.description || null,
                    onclick: () => record(value, mine?.[field.name] === value ? mine[noteField?.name] : null),
                  },
                  icons[option.support] ? el("span", { "aria-hidden": "true" }, `${icons[option.support]} `) : null,
                  option.title,
                );
              }),
            ]
          : []),
      );
      const form = row.querySelector(".vote-note-form");
      form.replaceChildren();
      if (user && onVote && mine && noteField) {
        const open = el("button", { type: "button", class: "link" }, isEmpty(mine[noteField.name]) ? "Add a note" : "Edit your note");
        open.addEventListener("click", () => {
          const text = el("textarea", { rows: 2, "aria-label": noteField.title, placeholder: noteField.description || "" });
          text.value = mine[noteField.name] || "";
          const save = el("button", { type: "button" }, "Save note");
          save.addEventListener("click", () => record(mine[field.name], text.value.trim()));
          form.replaceChildren(text, save);
          text.focus();
        });
        form.append(open);
      }
    }
  }
}

// A record's heading: the title template when every value it names is there (its
// identifiers as links), else the record's own sentence (browser_role: statement_text),
// else its id.
export function recordHeading(spec, record) {
  // In words for the record's predicate (browser_titles), else the class's template.
  const by = spec.title_templates;
  const template = (by && by.templates[getPath(record, by.path)]) || spec.title_template;
  const paths = templatePaths(template);
  if (paths.length && paths.every((p) => !isEmpty(getPath(record, p.split("."))))) {
    return fillHeading(spec, template, record);
  }
  const text = spec.roles?.statement_text ? getPath(record, spec.roles.statement_text) : null;
  return [isEmpty(text) ? String(record[spec.key]) : String(text)];
}

// What an expanded table row shows: the spec's preview slots, then a link onwards.
export function renderPreview(spec, record, href) {
  const items = spec.preview || [];
  const ctx = recordContext(spec, record);
  // What the record page opens with: the statement as a sentence (its heading) and the
  // verdict line (browser_role: lede), read only when a row is opened.
  const lede = spec.lede ? getPath(record, spec.lede) : null;
  return el(
    "div",
    { class: "preview-body" },
    el("p", { class: "preview-statement" }, recordHeading(spec, record)),
    isEmpty(lede) ? null : el("p", { class: "preview-verdict" }, String(lede)),
    items.map((item) => {
      const value = getPath(record, item.path);
      if (isEmpty(value)) return null;
      return el(
        "section",
        { class: "preview-item", "data-preview": item.name },
        el("h4", { title: item.description || null }, item.title),
        renderValue(spec, item, value, 0, ctx),
      );
    }),
    el("p", { class: "preview-open" }, el("a", { href, class: "button small" }, "Open the full record")),
  );
}

// The list page's explanation of a class (the score): its description, then what each
// of its slots means, including the slots of the classes it lists (the components).
export function renderExplainer(spec, className, ruleNote) {
  const cls = spec.classes[className];
  if (!cls) return null;
  const definitions = (c) =>
    el(
      "dl",
      { class: "definitions", "data-class": c.name },
      c.slots
        .filter((s) => s.description)
        .flatMap((s) => [
          el("dt", { "data-slot": s.name }, slotTitle(s)),
          el("dd", { "data-slot": s.name }, s.description),
        ]),
    );
  const nested = cls.slots
    .filter((s) => s.kind === "class" && s.multivalued && spec.classes[s.class])
    .map((s) => el("section", {}, el("h4", {}, slotTitle(s)), definitions(spec.classes[s.class])));
  return el(
    "details",
    { class: "explainer panel" },
    el("summary", {}, `How the ${(cls.slots.find((s) => s.format === "score") ? "score" : cls.title).toLowerCase()} is calculated`),
    cls.description ? el("p", {}, cls.description) : null,
    ruleNote ? el("p", { class: "muted" }, ruleNote) : null,
    definitions(cls),
    nested,
  );
}

// Long unbroken words (chemical names) get break points, so they never widen a table.
const LONG_WORD = 20;

function breakable(node) {
  if (!(node instanceof Text) || !/\S{21,}/.test(node.data)) return node;
  const out = document.createDocumentFragment();
  for (const part of node.data.split(/(\s+)/)) {
    if (part.length <= LONG_WORD) {
      out.append(part);
      continue;
    }
    for (let i = 0; i < part.length; i += 8) {
      if (i) out.append(document.createElement("wbr"));
      out.append(part.slice(i, i + 8));
    }
  }
  return out;
}

// A table cell's content for a column of the index (multivalued columns are JSON lists);
// the record's Mondo term links to its term page.
export function columnCell(spec, column, value) {
  if (column.multivalued) {
    const values = value ? JSON.parse(value) : [];
    return renderList(spec, column.kind, values, { format: column.format, enumName: column.enum, labels: column.labels });
  }
  if (column.kind === "boolean" && value !== null) value = Boolean(value);
  if (!isEmpty(value) && isTermPath(spec, column.path)) return termLink(value);
  return breakable(renderScalar(spec, column.kind, value, { format: column.format, enumName: column.enum, labels: column.labels }));
}

// Show the status of records signed off since this build in the rows on screen
// (tr[data-key] > td[data-column]). It runs when the service answers, so a slow or
// sleeping service never holds up a table. The status reads like any other, with no
// "new" mark (#20); hovering says who signed off and when.
export function applyLive(container, spec, live) {
  const column = spec.columns.find((c) => c.name === spec.status);
  if (!column) return;
  for (const [key, recent] of Object.entries(live)) {
    const td = container.querySelector(`tr[data-key="${CSS.escape(key)}"] td[data-column="${CSS.escape(column.name)}"]`);
    if (!td) continue;
    td.replaceChildren(columnCell(spec, column, recent.status));
    td.dataset.live = "true";
    td.title = `Signed off by ${recent.curator} at ${readableTime(recent.decided_at)}`;
  }
}

// A table row's one link to its record page: a "View evidence" cell at the row's end.
// The other cells are plain values (the Mondo term links to its own page), so nothing
// else in a row looks like it opens the record (#17).
// With sign-off buttons (the list, for a logged-in curator) the link shares their
// column, so the table gets no wider for curators.
export function viewEvidenceHeader(title = null) {
  return el(
    "th",
    { scope: "col", class: title ? "view-col actions-col" : "view-col" },
    title || el("span", { class: "visually-hidden" }, "Evidence record"),
  );
}

export function viewEvidenceCell(key, actions = null) {
  return el(
    "td",
    actions ? { class: "view-cell actions-cell", "data-label": "Sign off" } : { class: "view-cell" },
    // Narrow tables show just "View"; the full name stays for screen readers.
    el("a", { class: "view-evidence", href: `record.html?id=${encodeURIComponent(key)}` }, "View", el("span", { class: "view-more" }, " evidence")),
    actions,
  );
}
