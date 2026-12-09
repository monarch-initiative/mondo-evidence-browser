// Forms generated from the view spec: the sign-off form, the "Add support" form and a
// reviewer's profile (#65). A field is drawn by its widget (radio, textarea, select,
// text, hidden); a multivalued field with browser_lookup: mondo_terms is a term picker
// over the index's Mondo terms.

import { ident } from "./db.js";
import { el, fillTemplate, slotTitle } from "./render.js";

// A form field. A radio option with a meaning (browser_meaning) has it spelled out from
// the record under the options, as the option's accessible description.
export function formField(spec, field, record, prefix = "field") {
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


// A form's values by its fields: text for a single field, a list for a multivalued one.
export function formValues(form, fields) {
  const data = new FormData(form);
  const values = {};
  for (const field of fields) {
    if (field.multivalued) {
      values[field.name] = data.getAll(field.name).map(String);
      continue;
    }
    const value = data.get(field.name);
    if (value) values[field.name] = String(value);
  }
  return values;
}

// Mondo terms matching what was typed (#65): a Mondo ID ("MONDO:0004992", "mondo_0004992")
// looks the term up; anything else searches the labels, every word a prefix.
export async function findTerms(db, meta, text) {
  const typed = String(text).trim();
  if (!typed || !meta.mondo_terms) return [];
  const terms = ident(meta.mondo_terms);
  const id = typed.match(/^mondo[:_ ]?(\d{7})$/i);
  if (id) return db.query(`SELECT id, label FROM ${terms} WHERE id = ?`, [`MONDO:${id[1]}`]);
  const words = typed
    .split(/\s+/)
    .map((w) => w.replaceAll('"', ""))
    .filter(Boolean)
    .map((w) => `"${w}"*`)
    .join(" ");
  if (!words) return [];
  const search = ident(meta.mondo_terms_search);
  return db.query(
    `SELECT t.id, t.label FROM ${search} s JOIN ${terms} t ON t.rowid = s.rowid ` +
      `WHERE ${search} MATCH ? ORDER BY s.rank LIMIT 8`,
    [words],
  );
}

// The labels of Mondo terms, by id; ids the release no longer has are left out.
export async function termLabels(db, meta, ids) {
  if (!ids?.length || !meta.mondo_terms) return {};
  const rows = await db.query(
    `SELECT id, label FROM ${ident(meta.mondo_terms)} WHERE id IN (${ids.map(() => "?").join(", ")})`,
    ids,
  );
  return Object.fromEntries(rows.map((r) => [r.id, r.label]));
}

// A multivalued field picked from Mondo (browser_lookup: mondo_terms): type a name or a
// Mondo ID, pick from the matches; each picked term is a hidden input of the field.
export function termPicker(field, { db, meta, value = [], prefix = "field" }) {
  const id = `${prefix}-${field.name}`;
  const picked = el("ul", { class: "picked" });
  const suggestions = el("ul", { class: "term-suggestions", "aria-live": "polite" });
  const search = el("input", {
    id,
    type: "search",
    "aria-label": "Search Mondo terms",
    placeholder: "Type a disease name or a Mondo ID",
    autocomplete: "off",
  });
  const chosen = () => [...picked.querySelectorAll("input")].map((i) => i.value);
  const add = (term) => {
    if (chosen().includes(term.id)) return;
    picked.append(
      el(
        "li",
        {},
        el("span", { class: "term-label" }, term.label || term.id),
        " ",
        el("code", {}, term.id),
        el("input", { type: "hidden", name: field.name, value: term.id }),
        el(
          "button",
          {
            type: "button",
            class: "link remove",
            "aria-label": `Remove ${term.label || term.id}`,
            onclick: (event) => event.currentTarget.closest("li").remove(),
          },
          "×",
        ),
      ),
    );
  };
  let asked = 0;
  let timer = null;
  search.addEventListener("keydown", (event) => {
    if (event.key === "Enter") event.preventDefault(); // picking, not submitting
  });
  search.addEventListener("input", () => {
    clearTimeout(timer);
    const typed = search.value;
    if (!typed.trim()) {
      suggestions.replaceChildren();
      return;
    }
    timer = setTimeout(async () => {
      const ask = ++asked;
      const found = await findTerms(db, meta, typed);
      if (ask !== asked) return; // a later keystroke asked again
      suggestions.replaceChildren(
        ...(found.length
          ? found.map((term) =>
              el(
                "li",
                {},
                el(
                  "button",
                  {
                    type: "button",
                    class: "suggestion",
                    onclick: () => {
                      add(term);
                      search.value = "";
                      suggestions.replaceChildren();
                      search.focus();
                    },
                  },
                  `${term.label} (${term.id})`,
                ),
              ),
            )
          : [el("li", { class: "muted" }, `No Mondo term matches “${typed.trim()}”.`)]),
      );
    }, 200);
  });
  termLabels(db, meta, value).then((labels) => value.forEach((v) => add({ id: v, label: labels[v] })));
  const label = el("span", { class: "field-label" }, slotTitle(field), field.required ? null : el("span", { class: "muted" }, " (optional)"));
  return el(
    "fieldset",
    { class: "field term-picker", "data-field": field.name },
    el("legend", {}, label),
    picked,
    search,
    suggestions,
    field.description ? el("span", { class: "hint" }, field.description) : null,
  );
}
