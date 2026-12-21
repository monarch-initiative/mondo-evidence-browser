// A reviewer's profile (#65), linked to their ORCID: profile.html. The form comes from
// the view spec's profile form; each decision the reviewer gives records the profile
// as it is then.

import { currentUser, login, renderWho, safeBack } from "./auth.js";
import { loadSite, openDb, readMeta } from "./db.js";
import { formField, formValues, termPicker } from "./forms.js";
import { el, readableTime } from "./render.js";
import { getProfile, saveProfile } from "./service.js";

// Show a saved profile in the form: check its option, or fill its text.
function fill(node, fields, profile) {
  for (const field of fields) {
    const value = profile?.[field.name];
    if (field.multivalued || value == null) continue;
    for (const input of node.querySelectorAll(`[name="${field.name}"]`)) {
      if (input.type === "radio") input.checked = input.value === value;
      else input.value = value;
    }
  }
}

async function main() {
  const status = document.getElementById("status");
  const root = document.getElementById("profile");
  try {
    const { spec, config } = await loadSite();
    renderWho(document.getElementById("who"), config, el);
    status.remove();
    const form = spec.profile;
    if (!form || !config.service) {
      root.replaceChildren(
        el("h1", {}, "Reviewer profile"),
        el("p", { class: "note" }, "Reviewer profiles are not available on this deployment (no sign-off service is configured)."),
      );
      return;
    }
    document.title = form.title;
    const about = spec.classes[form.class]?.description;
    const user = currentUser();
    if (!user) {
      root.replaceChildren(
        el("h1", {}, form.title),
        about ? el("p", { class: "about" }, about) : null,
        config.orcid
          ? el("button", { class: "button", type: "button", onclick: () => login(config) }, "Log in with ORCID to make your profile")
          : el("p", { class: "note" }, "ORCID login is not configured for this deployment."),
      );
      return;
    }
    const db = await openDb(config);
    const meta = await readMeta(db);
    const found = await getProfile(config, user.orcid);
    const current = found.ok ? found.body.profile : null;
    // Sent here by a first login (#65): say why, offer to skip, and go back once saved.
    const back = safeBack(new URLSearchParams(location.search).get("back"));
    const welcome = back
      ? el(
          "p",
          { class: "welcome note" },
          "Welcome. Before you review, say who you are as a reviewer; your reviews are recorded with this profile. ",
          el("a", { href: back }, "Skip for now"),
        )
      : null;
    const message = el("p", { class: "form-message", role: "status" });
    const updated = el("p", { class: "muted updated" }, current ? `Last saved ${readableTime(current.decided_at)}.` : "");
    const node = el(
      "form",
      { class: "profile-form" },
      form.fields.map((f) =>
        f.lookup === "mondo_terms"
          ? termPicker(f, { db, meta, value: current?.[f.name] || [], prefix: "profile" })
          : formField(spec, f, null, "profile"),
      ),
      el("p", { class: "muted" }, `Linked to your ORCID ${user.orcid} (${user.name || "no name given"}). Saving keeps your earlier profile on record; reviews already given keep the profile they were given with.`),
      el("button", { class: "button", type: "submit" }, "Save profile"),
      message,
    );
    fill(node, form.fields, current);
    node.addEventListener("submit", async (event) => {
      event.preventDefault();
      const saved = await saveProfile(config, user, formValues(node, form.fields));
      if (!saved.ok) {
        message.textContent = saved.body.detail || `Saving failed (HTTP ${saved.status}).`;
        message.className = "form-message error";
        return;
      }
      message.textContent = "Profile saved.";
      message.className = "form-message ok";
      if (back) {
        location.assign(back);
        return;
      }
      updated.textContent = `Last saved ${readableTime(saved.body.profile.decided_at)}.`;
    });
    // replaceChildren would write a missing part out as the text "null": leave it out.
    const parts = [el("h1", {}, form.title), welcome, about ? el("p", { class: "about" }, about) : null, updated, node];
    root.replaceChildren(...parts.filter(Boolean));
  } catch (error) {
    status.textContent = `Could not load your profile: ${error.message}`;
    status.classList.add("error");
  }
}

main();
