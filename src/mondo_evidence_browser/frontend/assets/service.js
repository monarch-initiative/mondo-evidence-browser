// Calls to the sign-off service, shared by the record page and the list's quick sign-off.

import { byRole } from "./render.js";

// A JSON call; a service that cannot be reached comes back as a failed result, not an
// exception, so pages can say so plainly.
export async function service(config, path, options = {}) {
  let response;
  try {
    // The sign-off service is another system: say so plainly when it cannot be reached.
    response = await fetch(`${config.service.url}${path}`, options);
  } catch (error) {
    return { ok: false, status: 0, body: { detail: `The sign-off service could not be reached (${error.message}).` } };
  }
  const body = await response.json().catch(() => ({}));
  return { ok: response.ok, status: response.status, body };
}

// A record's decisions, oldest first, and its live review status.
export function decisions(config, key) {
  return service(config, `/api/records/${encodeURIComponent(key)}/decisions`);
}

// Record a sign-off on what the curator saw: the record's version and score rule, and
// the latest decision they were shown (null for none). The service refuses it if any
// of those changed meanwhile. The version and rule are read by role (version, rule_version).
export function signOff(config, spec, user, key, { record, seenDecision, values }) {
  return service(config, `/api/records/${encodeURIComponent(key)}/sign-off`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${user.token}` },
    body: JSON.stringify({
      seen_version: byRole(spec, record, "version"),
      seen_rule_version: byRole(spec, record, "rule_version") ?? null,
      seen_decision: seenDecision,
      values,
    }),
  });
}

// Record a vote on one part of one support (#45): the support (evidence item), the part
// (aspect) and the vote form's values, on the record version and score rule seen.
export function castVote(config, spec, user, key, { record, item, aspect, values }) {
  return service(config, `/api/records/${encodeURIComponent(key)}/votes`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${user.token}` },
    body: JSON.stringify({
      seen_version: byRole(spec, record, "version"),
      seen_rule_version: byRole(spec, record, "rule_version") ?? null,
      item,
      aspect,
      values,
    }),
  });
}

// Add support to a record (#44), e.g. a paper the curator confirms: the "Add support"
// form's values, on the version and score rule the curator saw.
export function addSupport(config, spec, user, key, { record, values }) {
  return service(config, `/api/records/${encodeURIComponent(key)}/supports`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${user.token}` },
    body: JSON.stringify({
      seen_version: byRole(spec, record, "version"),
      seen_rule_version: byRole(spec, record, "rule_version") ?? null,
      values,
    }),
  });
}

// Withdraw support the curator added (#44); the addition stays on record.
export function withdrawSupport(config, user, key, support) {
  return service(config, `/api/records/${encodeURIComponent(key)}/withdrawals`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${user.token}` },
    body: JSON.stringify({ support }),
  });
}

// Sign-offs made after this build: {record id: {status, curator, decided_at}}, cached
// briefly so curators working in parallel see each other's decisions without a
// rebuild. The service is another system: without it, pages still work.
const LIVE_TTL_MS = 30_000;
let liveCache = null;

export async function recentStatuses(config, { fresh = false } = {}) {
  if (!config.service) return {};
  if (!fresh && liveCache && Date.now() - liveCache.at < LIVE_TTL_MS) return liveCache.statuses;
  const since = config.decisions?.as_of;
  const query = since ? `?since=${encodeURIComponent(since)}` : "";
  let statuses = liveCache?.statuses ?? {};
  try {
    const response = await fetch(`${config.service.url}/api/decisions/recent${query}`);
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    statuses = (await response.json()).statuses;
  } catch (error) {
    console.warn(`Recent sign-offs are unavailable: ${error.message}`);
  }
  liveCache = { at: Date.now(), statuses };
  return statuses;
}

// After this page records a sign-off, the next read asks the service afresh.
export function forgetRecent() {
  liveCache = null;
}

// A reviewer's current profile (#65), or null.
export function getProfile(config, orcid) {
  return service(config, `/api/profiles/${encodeURIComponent(orcid)}`);
}

// Save the logged-in reviewer's profile (#65): the profile form's values.
export function saveProfile(config, user, values) {
  return service(config, "/api/profile", {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${user.token}` },
    body: JSON.stringify({ values }),
  });
}
