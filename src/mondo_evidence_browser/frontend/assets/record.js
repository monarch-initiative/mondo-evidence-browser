// One evidence record at its stable URL: record.html?id=<record id>. Everything is
// rendered from the view spec: the heading from the root class's title template,
// the summary from the table columns, the body from the schema's classes, and the
// sign-off form and history from the form and history classes.

import { currentUser, login, renderWho } from "./auth.js";
import { currentKey, getRecord, loadSite, openDb, readMeta } from "./db.js";
import { addSupport, castVote, decisions, signOff, withdrawSupport } from "./service.js";
import { LOOKUPS } from "./lookups.js";
import { evidenceMap, recordGauge } from "./charts.js";
import {
  addedSupport,
  byRole,
  el,
  expertSupport,
  fillTemplate,
  fillVotes,
  getPath,
  isEmpty,
  recordContext,
  recordHeading,
  renderObject,
  renderValue,
  slotTitle,
  templatePaths,
} from "./render.js";

// Key facts: the table's columns the heading does not already say, plus the tab
// ("In Mondo?"). Returns the tiles and the record slots they cover.
function summary(spec, record) {
  // The heading's values, and the score when the verdict's gauge shows it.
  const inHeading = new Set(templatePaths(spec.title_template));
  if (spec.roles?.score) inHeading.add(spec.roles.score.join("."));
  const rows = [];
  const covered = new Set();
  const tile = (title, name, content) =>
    rows.push(el("div", { class: "stat" }, el("dt", {}, title), el("dd", { "data-column": name }, content)));
  for (const column of spec.columns) {
    if (inHeading.has(column.path.join("."))) continue;
    const value = getPath(record, column.path);
    if (isEmpty(value)) continue;
    const slot = { ...column, name: column.name, enum: column.enum, layout: null };
    tile(column.title, column.name, renderValue(spec, slot, value));
    if (column.path.length === 1) covered.add(column.path[0]);
  }
  const tab = spec.tabs && spec.classes[spec.root].slots.find((s) => s.name === spec.tabs.slot);
  if (tab && !isEmpty(record[tab.name])) {
    tile(slotTitle(tab), tab.name, renderValue(spec, tab, record[tab.name]));
    covered.add(tab.name);
  }
  return { tiles: el("dl", { class: "summary" }, rows), covered };
}

// Which way the score points, for the verdict's marker: the score-format column's sign.
function tone(spec, record) {
  const score = spec.columns.find((c) => c.format === "score");
  const value = score ? getPath(record, score.path) : null;
  return typeof value !== "number" || value === 0 ? "" : value > 0 ? "pos" : "neg";
}

// The record's own slots, laid out by the schema: sections (browser_section) as panels,
// folds (browser_collapsed) as closed <details>, anything else in a "Details" panel.
// The evidence section (browser_role: evidence) opens with the map of its sources.
// A hidden single-valued object (the statement, which is the heading) still gives the
// page its slots that are marked as a section or a fold (e.g. its evidence lines).
function nestedEntries(spec, record) {
  const entries = [];
  for (const parent of spec.classes[spec.root].slots) {
    if (parent.layout !== "hidden" || parent.kind !== "class" || parent.multivalued) continue;
    const cls = spec.classes[spec.overlays?.[parent.class] ?? parent.class];
    for (const s of cls?.slots || []) {
      const value = record[parent.name]?.[s.name];
      if ((s.section || s.collapsed) && s.layout !== "hidden" && !isEmpty(value)) entries.push({ slot: s, value });
    }
  }
  return entries;
}

function layout(spec, record, covered, ctx) {
  const components = spec.roles?.components ? getPath(record, spec.roles.components) : null;
  const slots = spec.classes[spec.root].slots.filter(
    (s) => s.layout !== "hidden" && !covered.has(s.name) && !isEmpty(record[s.name]),
  );
  const entries = [...slots.map((s) => ({ slot: s, value: record[s.name], top: true })), ...nestedEntries(spec, record)];
  const sections = entries
    .filter(({ slot: s }) => s.section)
    .map(({ slot: s, value }) =>
      el(
        "section",
        { class: `panel section-${s.section.toLowerCase().replace(/[^a-z0-9]+/g, "-")} ${s.role === "evidence" ? "evidence" : ""}`.trim(), "data-slot": s.name },
        el("h2", {}, sectionHeading(s, ctx)),
        s.role === "evidence" && !isEmpty(components) ? evidenceMap(spec, components, ctx) : null,
        renderValue(spec, s, value, 0, ctx),
      ),
    );
  const folds = new Map();
  for (const entry of entries.filter(({ slot: s }) => s.collapsed && !s.section)) {
    folds.set(entry.slot.collapsed, [...(folds.get(entry.slot.collapsed) || []), entry]);
  }
  const folded = [...folds].map(([title, group]) => {
    const top = group.filter((e) => e.top).map((e) => e.slot.name);
    const nested = group.filter((e) => !e.top);
    // A fold of one class-valued slot shows that object directly, without a label.
    const body =
      group.length === 1 && group[0].slot.kind === "class"
        ? renderValue(spec, group[0].slot, group[0].value, 0, ctx)
        : [
            top.length ? renderObject(spec, spec.root, record, 0, { only: top, ctx }) : null,
            nested.length
              ? el(
                  "dl",
                  { class: "object" },
                  nested.flatMap((e) => [
                    el("dt", {}, slotTitle(e.slot)),
                    el("dd", { "data-slot": e.slot.name, class: e.slot.kind === "class" ? "nested" : null }, renderValue(spec, e.slot, e.value, 1, ctx)),
                  ]),
                )
              : null,
          ];
    return el("details", { class: "panel fold" }, el("summary", {}, title), body);
  });
  const rest = slots.filter((s) => !s.section && !s.collapsed).map((s) => s.name);
  const details = rest.length
    ? el("section", { class: "panel detail" }, el("h2", {}, "Details"), renderObject(spec, spec.root, record, 0, { only: rest, ctx }))
    : null;
  return { sections, details, folded };
}

// Who currently says what: each curator's current review (from the service), grouped
// by the option they chose on the form's main field (the one with quick buttons), and
// named by the history class's browser_reviewer template. Reviews given on an older
// version are listed apart, since they do not count towards the status.
function renderCurrentReviews(spec, decisions, current, idSlot) {
  const historyClass = spec.classes[spec.history];
  const fields = spec.form?.fields || [];
  const field = fields.find((f) => f.quick?.length) ?? fields.find((f) => f.options);
  if (!current.length || !field || !idSlot) return null;
  const byId = new Map(decisions.map((d) => [d[idSlot], d]));
  const who = (d) => fillTemplate(historyClass.reviewer_template, d) || "Someone";
  const chosen = (d) => field.options.find((o) => o.value === d[field.name])?.title ?? d[field.name];
  const reviews = current.filter((c) => byId.has(c.decision_id));
  const groups = field.options.map((o) => ({
    title: o.title,
    names: reviews.filter((c) => !c.out_of_date && byId.get(c.decision_id)[field.name] === o.value).map((c) => who(byId.get(c.decision_id))),
  }));
  const older = reviews.filter((c) => c.out_of_date).map((c) => byId.get(c.decision_id));
  groups.push({ title: "On an older version", names: older.map((d) => `${who(d)} (${chosen(d)})`) });
  return el(
    "div",
    { class: "current-reviews" },
    el("h3", {}, "Current reviews"),
    el(
      "ul",
      {},
      groups.filter((g) => g.names.length).map((g) => el("li", {}, el("strong", {}, g.title), ` (${g.names.length}): ${g.names.join(", ")}`)),
    ),
  );
}

// Each decision, newest first: a heading from the history class's title template, the
// values the curator entered (the form's fields), and the full decision on demand.
function renderHistory(container, spec, decisions, current = []) {
  container.replaceChildren(el("h2", {}, spec.history_title || "History"));
  if (!decisions.length) {
    container.append(el("p", { class: "muted" }, "No sign-offs yet."));
    return;
  }
  const historyClass = spec.classes[spec.history];
  const template = historyClass?.title_template;
  // A curator's earlier review stays in the history, marked as replaced: any decision
  // that is not someone's current review (from the service, which goes by who signed
  // and when, so decisions from before #16 count too), or that a later decision names
  // in its "replaces" slot (browser_role: replaces).
  const roleSlot = (role) => historyClass?.slots.find((s) => s.role === role)?.name;
  const [idSlot, replacesSlot] = [roleSlot("id"), roleSlot("replaces")];
  const currentIds = new Set(current.map((c) => c.decision_id));
  const replaced = new Set([
    ...(idSlot && current.length ? decisions.map((d) => d[idSlot]).filter((id) => !currentIds.has(id)) : []),
    ...(replacesSlot ? decisions.map((d) => d[replacesSlot]).filter(Boolean) : []),
  ]);
  const entered = (decision) =>
    (spec.form?.fields || [])
      .filter((field) => !isEmpty(decision[field.name]))
      .map((field) =>
        el("div", { class: "stat" }, el("dt", {}, slotTitle(field)), el("dd", {}, renderValue(spec, { ...field, layout: null }, decision[field.name]))),
      );
  container.append(
    renderCurrentReviews(spec, decisions, current, idSlot) || "",
    el(
      "ol",
      { class: "history" },
      [...decisions].reverse().map((d) =>
        el(
          "li",
          { class: replaced.has(d[idSlot]) ? "decision replaced" : "decision" },
          template ? el("p", { class: "decision-title" }, fillTemplate(template, d)) : null,
          replaced.has(d[idSlot]) ? el("p", { class: "replaced-mark" }, "Replaced by a later review") : null,
          el("dl", { class: "summary compact" }, entered(d)),
          el("details", { class: "more" }, el("summary", {}, "Full decision"), renderObject(spec, spec.history, d)),
        ),
      ),
    ),
  );
}

// A form field. A radio option with a meaning (browser_meaning) has it spelled out from
// the record under the options, as the option's accessible description.
function formField(spec, field, record, prefix = "field") {
  const id = `${prefix}-${field.name}`;
  if (field.widget === "hidden") return el("input", { type: "hidden", id, name: field.name });
  const label = el("span", { class: "field-label" }, slotTitle(field), field.required ? null : el("span", { class: "muted" }, " (optional)"));
  const hint = field.description ? el("span", { class: "hint" }, field.description) : null;
  if (field.widget === "radio" && field.options) {
    const meaningId = (o) => `${id}-${o.value}-meaning`;
    const meanings = field.options.filter((o) => o.meaning);
    return el(
      "fieldset",
      { class: "field radio-group", "data-field": field.name },
      el("legend", {}, label),
      field.options.map((o) =>
        el(
          "label",
          { class: "radio", title: o.meaning ? null : o.description || null },
          el("input", {
            type: "radio",
            id: `${id}-${o.value}`,
            name: field.name,
            value: o.value,
            required: field.required,
            "aria-describedby": o.meaning ? meaningId(o) : null,
          }),
          " ",
          o.title || o.value,
        ),
      ),
      meanings.length
        ? el(
            "ul",
            { class: "option-meanings" },
            meanings.map((o) =>
              el("li", {}, el("strong", {}, `${o.title}: `), el("span", { id: meaningId(o) }, fillTemplate(o.meaning, record))),
            ),
          )
        : null,
      hint,
    );
  }
  let input;
  if (field.options) {
    input = el(
      "select",
      { id, name: field.name, required: field.required },
      el("option", { value: "" }, "—"),
      field.options.map((o) => el("option", { value: o.value }, o.title || o.value)),
    );
  } else if (field.widget === "textarea") {
    input = el("textarea", { id, name: field.name, rows: 2, required: field.required });
  } else {
    input = el("input", { id, name: field.name, required: field.required });
  }
  return el("label", { class: "field", for: id, "data-field": field.name }, label, input, hint);
}

// The "Add support" form (#44), from the view spec's addition form: a field with a
// browser_lookup shows what the typed id names as it is typed (a paper's title), and
// keeps it in the field with the lookup's role (publication_title). Sent on the
// version the curator saw; ``onAdded`` reloads the decisions.
function addSupportForm(spec, config, record, user, onAdded) {
  const form = spec.addition;
  // Takes the form-message look only once it says something: the sign-off panel's
  // message is the page's one .form-message until then.
  const message = el("p", { class: "add-support-message", role: "status" });
  const fields = form.fields.map((f) => formField(spec, f, record, "add"));
  const node = el(
    "form",
    { class: "add-support" },
    el(
      "details",
      {},
      el("summary", {}, form.title || `Add support: ${form.support_title ? form.support_title.toLowerCase() : "evidence"}`),
      fields,
      el("p", { class: "muted" }, `Added as ${user.name || user.orcid}. Not counted in the score; you can withdraw it later.`),
      el("button", { class: "button", type: "submit" }, "Add support"),
      message,
    ),
  );
  const titleField = form.fields.find((f) => f.role === "publication_title");
  for (const field of form.fields.filter((f) => LOOKUPS[f.lookup])) {
    const lookup = LOOKUPS[field.lookup];
    const input = node.querySelector(`[name="${field.name}"]`);
    const result = el("span", { class: "lookup-result", "aria-live": "polite" });
    input.after(result);
    let asked = 0;
    let timer = null;
    input.addEventListener("input", () => {
      clearTimeout(timer);
      const hidden = titleField && node.querySelector(`[name="${titleField.name}"]`);
      if (hidden) hidden.value = "";
      result.textContent = "";
      result.className = "lookup-result";
      if (!input.value.trim()) return;
      timer = setTimeout(async () => {
        const ask = ++asked;
        const found = await lookup.find(lookup.normalise(input.value));
        if (ask !== asked) return; // a later keystroke asked again
        result.textContent = found.text;
        result.className = `lookup-result ${found.found ? "found" : found.found === false ? "error" : "muted"}`;
        if (hidden && found.found) hidden.value = found.text;
      }, 300);
    });
  }
  node.addEventListener("submit", async (event) => {
    event.preventDefault();
    const data = new FormData(node);
    const values = {};
    for (const field of form.fields) {
      let value = data.get(field.name);
      if (value && LOOKUPS[field.lookup]) value = LOOKUPS[field.lookup].normalise(value);
      if (value) values[field.name] = String(value);
    }
    const sent = await addSupport(config, spec, user, record[spec.key], { record, values });
    if (!sent.ok) {
      message.textContent = sent.body.detail || `Adding support failed (HTTP ${sent.status}).`;
      message.className = "add-support-message form-message error";
      return;
    }
    node.reset();
    node.querySelectorAll(".lookup-result").forEach((n) => (n.textContent = ""));
    message.textContent = "Support added.";
    message.className = "add-support-message form-message ok";
    await onAdded();
  });
  return node;
}

// `live.seen` is the latest decision this page has shown; a sign-off sends it, so the
// service refuses it if another curator has decided since, and the page shows theirs.
function renderSignOff(container, spec, config, record, live, loadHistory) {
  container.replaceChildren(el("h2", {}, "Sign-off"));
  if (!spec.form) return;
  if (!config.service) {
    container.append(el("p", { class: "note" }, "Sign-off is not available on this deployment (no sign-off service is configured)."));
    return;
  }
  const user = currentUser();
  if (!user) {
    container.append(
      config.orcid
        ? el("button", { class: "button", type: "button", onclick: () => login(config) }, "Log in with ORCID to sign off")
        : el("p", { class: "note" }, "ORCID login is not configured for this deployment."),
    );
    return;
  }
  const at = (role) => byRole(spec, record, role);
  const score = at("score");
  const message = el("p", { class: "form-message", role: "status" });
  const form = el(
    "form",
    { class: "signoff-form" },
    spec.form.fields.map((f) => formField(spec, f, record)),
    el(
      "p",
      { class: "muted" },
      `You are signing off version ${at("version")}, score ${typeof score === "number" ? score.toFixed(3) : "unscored"} ` +
        `(${at("rule")} ${at("rule_version")}), as ${user.name || user.orcid}. ` +
        "Sign-offs are permanent; a later decision is added on top.",
    ),
    el("button", { class: "button", type: "submit" }, "Record sign-off"),
    message,
  );
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const data = new FormData(form);
    const values = {};
    for (const field of spec.form.fields) {
      const value = data.get(field.name);
      if (value) values[field.name] = String(value);
    }
    const result = await signOff(config, spec, user, record[spec.key], { record, seenDecision: live.seen, values });
    if (!result.ok) {
      message.textContent = result.body.detail || `Sign-off failed (HTTP ${result.status}).`;
      message.className = "form-message error";
      // Someone else decided meanwhile: show their decision, keep this curator's input.
      if (result.status === 409) await loadHistory();
      return;
    }
    message.textContent = "Sign-off recorded.";
    message.className = "form-message ok";
    form.reset();
    await loadHistory();
  });
  container.append(form);
}

async function main() {
  const status = document.getElementById("status");
  const article = document.getElementById("record");
  try {
    const { spec, config } = await loadSite();
    renderWho(document.getElementById("who"), config, el);
    const id = new URLSearchParams(location.search).get("id");
    const db = await openDb(config);
    const meta = await readMeta(db);
    const record = id ? await getRecord(db, id) : null;
    if (!record && id) {
      // A link to an id the record had in an older packet format: go to its record now.
      const key = await currentKey(db, meta, id);
      if (key) {
        location.replace(`record.html?id=${encodeURIComponent(key)}${location.hash}`);
        return;
      }
    }
    status.remove();
    if (!record) {
      document.title = "No evidence record";
      article.replaceChildren(
        el("h1", {}, "No evidence record"),
        el("p", {}, id ? `No evidence record ${id} is in this index (${meta.record_count.toLocaleString()} records, built ${meta.built_at}).` : "No record id was given."),
        el("p", {}, el("a", { href: "index.html" }, "Back to the records")),
      );
      return;
    }
    const heading = recordHeading(spec, record);
    document.title = heading.map((part) => (typeof part === "string" ? part : part.textContent)).join("");
    const lede = spec.lede ? getPath(record, spec.lede) : null;
    const signoff = el("section", { class: "panel", id: "signoff" });
    const history = el("section", { class: "panel", id: "history" });
    const ctx = recordContext(spec, record);
    const { tiles, covered } = summary(spec, record);
    const { sections, details, folded } = layout(spec, record, covered, ctx);
    article.replaceChildren(
      el("p", { class: "crumbs" }, el("a", { href: "index.html" }, "Records"), " › ", el("code", {}, record[spec.key])),
      el("h1", {}, heading),
      el(
        "div",
        { class: "verdict" },
        recordGauge(spec, record),
        isEmpty(lede) ? null : el("p", { class: `lede ${tone(spec, record)}`.trim() }, String(lede)),
      ),
      tiles,
      el("div", { class: "main-col" }, sections, details),
      el("aside", { class: "side-col" }, signoff, history),
      ...folded,
      el("details", { class: "raw-record" }, el("summary", {}, "Raw record"), el("pre", { class: "raw" }, JSON.stringify(record, null, 2))),
    );
    const live = { seen: null };
    // Curators' reviews (#43) and the support they added (#44) follow the sources'
    // boxes, then the form to add support.
    const evidence = article.querySelector("section.evidence");
    const expertBoxes = el("div", { class: "expert-support" });
    const addedBoxes = el("div", { class: "added-support" });
    evidence?.append(expertBoxes, addedBoxes);
    // The vote form (#45): its one-click field (agree / disagree) and its note.
    const voteField = spec.vote?.fields.find((f) => f.quick?.length);
    const noteField = spec.vote?.fields.find((f) => f.role === "rationale");
    async function loadHistory() {
      const result = await decisions(config, record[spec.key]);
      if (!result.ok) {
        history.replaceChildren(
          el("h2", {}, "History"),
          el("p", { class: "form-message error" }, `Could not load the sign-off history: ${result.body.detail || `HTTP ${result.status}`}`),
        );
        return;
      }
      const list = result.body.decisions;
      live.seen = list.length ? list[list.length - 1].decision_id : null;
      renderHistory(history, spec, list, result.body.current_reviews || []);
      // Curators' current reviews as expert support, after the sources' boxes (#43).
      expertBoxes.replaceChildren(...expertSupport(spec, list, result.body.current_reviews || []));
      // Support curators added (#44); the curator who added one can withdraw it.
      const user = currentUser();
      addedBoxes.replaceChildren(
        ...addedSupport(spec, result.body.added_supports || [], {
          user,
          onWithdraw: async (support) => {
            const sent = await withdrawSupport(config, user, record[spec.key], support);
            if (!sent.ok) return sent.body.detail || `Withdrawing failed (HTTP ${sent.status}).`;
            await loadHistory();
            return null;
          },
        }),
      );
      // Curators' votes on each part of each support (#45); a curator can vote too.
      fillVotes(spec, article, result.body.support_votes || [], {
        user,
        onVote: async (item, aspect, value, note) => {
          const values = { [voteField.name]: value, ...(note && noteField ? { [noteField.name]: note } : {}) };
          const sent = await castVote(config, spec, user, record[spec.key], { record, item, aspect, values });
          if (!sent.ok) return sent.body.detail || `The vote failed (HTTP ${sent.status}).`;
          await loadHistory();
          return null;
        },
      });
      // The status in this build may predate recent sign-offs; show the live one.
      const column = spec.columns.find((c) => c.name === spec.status);
      const cell = article.querySelector(`dd[data-column="${spec.status}"]`);
      if (column && cell && result.body.status) {
        cell.replaceChildren(renderValue(spec, { ...column, layout: null }, result.body.status));
      }
    }
    renderSignOff(signoff, spec, config, record, live, loadHistory);
    const user = currentUser();
    if (evidence && spec.addition && config.service && user) {
      evidence.append(addSupportForm(spec, config, record, user, loadHistory));
    }
    if (config.service && spec.history) {
      await loadHistory();
    } else {
      history.remove();
    }
  } catch (error) {
    status.textContent = `Could not load the record: ${error.message}`;
    status.classList.add("error");
    throw error;
  }
}

main();

// A panel's heading: its section_title (browser_section_title) with {statement} as the
// record's sentence, so it says what the panel is about; else its section title.
function sectionHeading(slot, ctx) {
  if (!slot.section_title) return slot.section;
  return slot.section_title.split("{statement}").flatMap((part, i) => (i ? [...(ctx?.statement?.() ?? []), part] : [part]));
}
