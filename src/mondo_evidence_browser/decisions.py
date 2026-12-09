"""Sign-offs: the human assertion decisions that put a statement into Mondo.

A sign-off (D-048) records who decided (ORCID, role and trust as of signing, D-049,
D-051), the outcome and the other form fields (D-053), and exactly what was signed:
the record version and the score with its rule version. Recorded sign-offs are
``Decision`` instances (``schema/browser.yaml``); the form's fields and their rules
come from the view spec, so a field added to the schema flows through unchanged.

The decision log is an append-only JSONL file: decisions are never edited or
deleted, rejected claims stay on record. Each curator has one current review per
record: a later decision of theirs replaces (and names) their earlier one, and the
record's status is the consensus of the current reviews (``records.review_status``).

Curators can also agree or disagree with one part of one support (#45): a source's
mapping to the Mondo term, or what the source asserts. Those votes are kept in the
same store, in their own format (``records.VOTE_FORMAT``), but are not sign-offs: they
leave the record's status alone, and each curator has one current vote per part.

Curators can add support too (#44): a paper (PMID) they confirm, for or against the
statement (``records.ADDITION_FORMAT``), and withdraw it later with a withdrawal of
its own (``records.WITHDRAWAL_FORMAT``). Neither is a sign-off, and the score stays
mondo-ai's.

Reviewers keep a profile too (#65): who they are as a reviewer, linked to their ORCID
(``records.PROFILE_FORMAT``), in the same store under ``records.profile_key``. Every
decision records the reviewer's profile as it was then, with the curator.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import threading
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

from mondo_evidence_browser.lookup import evidence_items
from mondo_evidence_browser.records import (
    ADDITION_FORMAT,
    PROFILE_FORMAT,
    VOTE_FORMAT,
    WITHDRAWAL_FORMAT,
    current_additions,
    profile_key,
    review_status,
    sign_offs,
)
from mondo_evidence_browser.registry import Registry

DECISION_FORMAT = "mondo-evidence-browser/decision/v1"


class RecordSource(Protocol):
    """Where sign-offs look records up: a local index, or per-record lookup shards."""

    def get(self, key: str) -> dict[str, Any] | None:
        """The record (or its lookup entry), or None."""
        ...

    def refresh(self, key: str) -> None:
        """Drop any cached copy of ``key``'s record."""
        ...

    def note_status(self, record: Mapping[str, Any], status: str) -> None:
        """Record a new review status, where the source can."""
        ...


@dataclass(frozen=True)
class Refusal:
    """Why a sign-off was not recorded, with the matching HTTP status."""

    status_code: int
    message: str


class DecisionLog:
    """Append-only JSONL log of sign-offs."""

    def __init__(self, path: Path) -> None:
        """Use (and create on first write) the log at ``path``."""
        self.path = path
        self._lock = threading.Lock()

    def append(self, decision: Mapping[str, Any]) -> None:
        """Durably append one decision."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(decision, ensure_ascii=False, sort_keys=True) + "\n"
        with self._lock, open(self.path, "a") as f:
            f.write(line)
            f.flush()
            os.fsync(f.fileno())

    def __iter__(self) -> Iterator[dict[str, Any]]:
        """Decisions in the order they were made."""
        if not self.path.exists():
            return
        with open(self.path) as f:
            for line in f:
                if line.strip():
                    yield json.loads(line)

    def all(self) -> list[dict[str, Any]]:
        """Every decision, oldest first."""
        return list(self)

    def for_record(self, record_id: str, fresh: bool = False) -> list[dict[str, Any]]:
        """The decision history of one record, oldest first (the file is always fresh)."""
        return [d for d in self if d["packet_id"] == record_id]

    def since(self, when: str | None) -> list[dict[str, Any]]:
        """Decisions made after ``when`` (an ISO time; None for all), oldest first."""
        return [d for d in self if when is None or d["decided_at"] > when]

    def by_record(self) -> dict[str, list[dict[str, Any]]]:
        """Every record's decisions, oldest first."""
        return group_by_record(self)


def group_by_record(decisions: Iterable[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """Decisions grouped by record, each record's oldest first.

    >>> grouped = group_by_record([
    ...     {"packet_id": "a", "decided_at": "2026-10-21T12:10:00+00:00"},
    ...     {"packet_id": "b", "decided_at": "2026-10-21T12:05:00+00:00"},
    ...     {"packet_id": "a", "decided_at": "2026-10-21T12:00:00+00:00"}])
    >>> {k: [d["decided_at"][11:16] for d in v] for k, v in grouped.items()}
    {'a': ['12:00', '12:10'], 'b': ['12:05']}
    """
    grouped: dict[str, list[dict[str, Any]]] = {}
    for decision in sorted(decisions, key=lambda d: d["decided_at"]):
        grouped.setdefault(decision["packet_id"], []).append(decision)
    return grouped


def check_form(form: Mapping[str, Any], values: Mapping[str, Any]) -> str | None:
    """Check submitted values against the schema-derived form; None if they are valid.

    >>> form = {"fields": [{"name": "outcome", "required": True, "kind": "enum",
    ...     "options": [{"value": "accepted"}]}, {"name": "rationale", "required": False,
    ...     "kind": "string", "options": None}]}
    >>> check_form(form, {"outcome": "accepted"}) is None
    True
    >>> check_form(form, {"outcome": "maybe"})
    "outcome must be one of: accepted (got 'maybe')"
    >>> check_form(form, {"outcome": "accepted", "colour": "red"})
    'unknown field(s): colour'
    >>> paper = {"fields": [{"name": "publication", "required": True, "kind": "string",
    ...     "options": None, "pattern": "^PMID:[1-9][0-9]*$"}]}
    >>> check_form(paper, {"publication": "PMID:12345"}) is None
    True
    >>> check_form(paper, {"publication": "12345"})
    "publication must match ^PMID:[1-9][0-9]*$ (got '12345')"

    A multivalued field takes a list, each item checked as a single value would be:

    >>> terms = {"fields": [{"name": "specialties", "required": False, "kind": "string",
    ...     "options": None, "pattern": "^MONDO:[0-9]{7}$", "multivalued": True}]}
    >>> check_form(terms, {"specialties": ["MONDO:0008814"]}) is None
    True
    >>> check_form(terms, {"specialties": []}) is None
    True
    >>> check_form(terms, {"specialties": "MONDO:0008814"})
    'specialties must be a list of text'
    >>> check_form(terms, {"specialties": ["cancer"]})
    "specialties must match ^MONDO:[0-9]{7}$ (got 'cancer')"
    """
    fields = {f["name"]: f for f in form["fields"]}
    unknown = sorted(set(values) - set(fields))
    if unknown:
        return f"unknown field(s): {', '.join(unknown)}"
    for name, field in fields.items():
        value = values.get(name)
        if value in (None, "", []):
            if field["required"]:
                return f"{name} is required"
            continue
        if field.get("multivalued"):
            if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
                return f"{name} must be a list of text"
            items = value
        elif not isinstance(value, str):
            return f"{name} must be text"
        else:
            items = [value]
        for item in items:
            if field["kind"] == "enum":
                allowed = [o["value"] for o in field["options"]]
                if item not in allowed:
                    return f"{name} must be one of: {', '.join(allowed)} (got {item!r})"
            pattern = field.get("pattern")
            if pattern and not re.search(pattern, item.strip()):
                return f"{name} must match {pattern} (got {item!r})"
    return None


class DecisionStore(Protocol):
    """Where sign-offs are kept: append-only, one record per decision.

    Implementations: :class:`DecisionLog` (a JSONL file, for local runs) and, in
    :mod:`mondo_evidence_browser.decision_store`, a folder of files and a GitHub
    repository. ``tests/test_decision_store_contract.py`` is the contract; a database
    store (the likely end state at scale) only has to pass it to drop in.
    """

    def append(self, decision: Mapping[str, Any]) -> None:
        """Store one decision; never overwrite or edit one."""
        ...

    def for_record(self, record_id: str, fresh: bool = False) -> list[dict[str, Any]]:
        """A record's decisions, oldest first; ``fresh`` skips any cache."""
        ...

    def since(self, when: str | None) -> list[dict[str, Any]]:
        """Decisions made after ``when`` (an ISO time; None for all)."""
        ...

    def by_record(self) -> dict[str, list[dict[str, Any]]]:
        """Every record's decisions, oldest first."""
        ...


def record_history(
    log: DecisionStore, record: Mapping[str, Any], fresh: bool = False
) -> list[dict[str, Any]]:
    """A record's decisions, oldest first, including those under its earlier ids.

    Record ids change with the packet format; ``previous_ids`` (set by the build) are the
    ids the same statement had before, and their sign-offs belong to this record.
    """
    ids = [str(record["id"]), *(record.get("previous_ids") or [])]
    found = [d for record_id in ids for d in log.for_record(record_id, fresh=fresh)]
    return sorted(found, key=lambda d: d["decided_at"])


UNREGISTERED = "unregistered (open sign-off)"
"""The role recorded for someone outside the curator registry, under open sign-off."""


def _not_a_curator(
    registry: Registry, orcid: str, open_sign_off: bool, action: str
) -> Refusal | None:
    """Why ``orcid`` may not sign off or vote (``action``), or None if they may.

    Only registered curators may, unless ``open_sign_off``: then anyone with an ORCID
    may. A registry entry that is not a curator is refused either way.
    """
    agent = registry.agent(orcid)
    if agent is None and open_sign_off:
        return None
    if agent is None or agent.kind != "person" or not agent.can_sign_off:
        return Refusal(
            403,
            f"{orcid} is not a curator in the agent registry, so it cannot {action}. "
            "Ask a Mondo administrator to add you to config/agents.yaml.",
        )
    return None


def _as_seen(
    records: RecordSource,
    record_id: str,
    seen_version: str,
    seen_rule_version: str | None,
    action: str,
) -> dict[str, Any] | Refusal:
    """The record, if it is the version (and score rule version) the curator saw.

    A curator must never sign off or vote on evidence they have not seen (D-051). A
    cached lookup may predate a rebuild the curator already sees, so a mismatch is
    checked again afresh.
    """
    record = records.get(record_id)
    if record is None:
        return Refusal(404, f"No evidence record {record_id}.")

    def changed(found: Mapping[str, Any]) -> bool:
        rule = found["inclusion_score"].get("rule_version")
        return bool(seen_version != found["record_version"] or seen_rule_version != rule)

    if changed(record):
        records.refresh(record_id)
        record = records.get(record_id) or record
    if changed(record):
        return Refusal(
            409,
            f"This record or its score changed after you opened it. Review it again "
            f"before {action}.",
        )
    return record


def _curator(
    registry: Registry, log: DecisionStore, orcid: str, name: str | None, now: datetime
) -> dict[str, Any]:
    """Who decided, with role and trust as of deciding (D-049, D-051), and their
    perspective and specialties from their profile as it was then (#65)."""
    agent = registry.agent(orcid)
    profile = current_profile(log, orcid) or {}
    curator = {
        "orcid": orcid,
        "name": name or (agent.name if agent else None),
        "role": agent.role if agent else UNREGISTERED,
        "trust": registry.agent_trust(orcid, now.date()),
        "trust_as_of": now.date().isoformat(),
        "perspective": profile.get("perspective"),
        "specialties": profile.get("specialties"),
    }
    return {k: v for k, v in curator.items() if v is not None}


def current_profile(log: DecisionStore, orcid: str) -> dict[str, Any] | None:
    """A reviewer's current profile (#65): their latest, or None if they have none."""
    profiles = [
        d
        for d in log.for_record(profile_key(orcid), fresh=True)
        if d.get("format") == PROFILE_FORMAT
    ]
    return profiles[-1] if profiles else None


def save_profile(
    log: DecisionStore,
    registry: Registry,
    form: Mapping[str, Any],
    *,
    values: Mapping[str, Any],
    orcid: str,
    name: str | None,
    now: datetime,
    open_sign_off: bool = False,
) -> dict[str, Any] | Refusal:
    """Record a reviewer's profile (#65), or say why it cannot be recorded.

    ``values`` are the profile form's (the view spec's ``profile``). Profiles are
    self-declared; anyone who may sign off may keep one. A new profile replaces the
    reviewer's earlier one, which stays on record, and decisions already given keep the
    profile they were given with.
    """
    refused = _not_a_curator(registry, orcid, open_sign_off, "keep a reviewer profile")
    if refused:
        return refused
    problem = check_form(form, values)
    if problem:
        return Refusal(422, problem)
    cleaned: dict[str, Any] = {}
    for key, value in values.items():
        if isinstance(value, list):
            items = list(dict.fromkeys(v.strip() for v in value if v.strip()))
            if items:
                cleaned[key] = items
        elif isinstance(value, str) and value.strip():
            cleaned[key] = value.strip()
    agent = registry.agent(orcid)
    profile: dict[str, Any] = {
        "format": PROFILE_FORMAT,
        "decision_id": f"profile_{secrets.token_hex(8)}",
        "packet_id": profile_key(orcid),
        "orcid": orcid,
        "name": name or (agent.name if agent else None),
        **cleaned,
        "decided_at": now.isoformat(),
    }
    earlier = current_profile(log, orcid)
    if earlier:
        profile["replaces"] = earlier["decision_id"]
    profile = {k: v for k, v in profile.items() if v is not None}
    log.append(profile)
    return profile


def _score(record: Mapping[str, Any]) -> dict[str, Any]:
    """The score a decision was given on, with its rule version (D-048)."""
    score = record["inclusion_score"]
    return {k: score.get(k) for k in ("value", "band", "rule_id", "rule_version") if k in score}


def sign_off(
    records: RecordSource,
    log: DecisionStore,
    registry: Registry,
    form: Mapping[str, Any],
    *,
    record_id: str,
    seen_version: str,
    seen_rule_version: str | None,
    seen_decision: str | None,
    values: Mapping[str, Any],
    orcid: str,
    name: str | None,
    now: datetime,
    open_sign_off: bool = False,
) -> dict[str, Any] | Refusal:
    """Record a curator's decision on a record, or say why it cannot be recorded.

    ``seen_version`` and ``seen_rule_version`` are what the curator was looking at. If
    the record or its score changed since, the sign-off is refused: a curator must
    never sign off evidence they have not seen (D-051).

    A curator has one current review per record: if they reviewed it before, the new
    decision ``replaces`` their earlier one, which stays on record.

    ``seen_decision`` is the latest decision on the record the curator saw (None if
    none). If another curator has decided since, the sign-off is refused too, so that
    two curators on one record see each other's decisions rather than talk past them.

    Only registered curators may sign off, unless ``open_sign_off``: then anyone with an
    ORCID may, and a decision by someone not in the registry is marked with the role
    ``UNREGISTERED`` and no trust, so it can be told apart later. A registry entry that
    is not a curator (``can_sign_off`` false, or an organisation) is still refused.
    """
    if not records.get(record_id):
        return Refusal(404, f"No evidence record {record_id}.")
    refused = _not_a_curator(registry, orcid, open_sign_off, "sign off")
    if refused:
        return refused
    record = _as_seen(records, record_id, seen_version, seen_rule_version, "signing off")
    if isinstance(record, Refusal):
        return record
    problem = check_form(form, values)
    if problem:
        return Refusal(422, problem)
    history = sign_offs(record_history(log, record, fresh=True))
    if history and history[-1]["decision_id"] != seen_decision:
        latest = history[-1]
        who = (latest.get("curator") or {}).get("name") or (latest.get("curator") or {}).get(
            "orcid", "Another curator"
        )
        return Refusal(
            409,
            f"{who} {latest.get('outcome')} this record at {latest['decided_at']}, after you "
            "opened it. Read their decision below, then sign off again if you still want to.",
        )
    statement = record.get("statement") or {}
    earlier = [d for d in history if (d.get("curator") or {}).get("orcid") == orcid]
    decision: dict[str, Any] = {
        "format": DECISION_FORMAT,
        "decision_id": f"dec_{secrets.token_hex(8)}",
        "packet_id": record_id,
        "statement_id": statement.get("id"),
        "packet_version": record["record_version"],
        "statement": {
            "subject": statement.get("subject"),
            "predicate": (statement.get("predicate") or {}).get("code"),
            "object": statement.get("object"),
        },
        "score": _score(record),
        **{k: v.strip() for k, v in values.items() if isinstance(v, str) and v.strip()},
        "curator": _curator(registry, log, orcid, name, now),
        "decided_at": now.isoformat(),
    }
    if earlier:  # one review per person per record (#16): this one replaces theirs
        decision["replaces"] = earlier[-1]["decision_id"]
    log.append(decision)
    status = review_status(
        [*history, decision],
        record["record_version"],
        record["inclusion_score"].get("rule_version"),
    )
    records.note_status(record, status)
    return decision


def vote(
    records: RecordSource,
    log: DecisionStore,
    registry: Registry,
    spec: Mapping[str, Any],
    *,
    record_id: str,
    seen_version: str,
    seen_rule_version: str | None,
    item: str,
    aspect: str,
    values: Mapping[str, Any],
    orcid: str,
    name: str | None,
    now: datetime,
    open_sign_off: bool = False,
) -> dict[str, Any] | Refusal:
    """Record a curator's vote on one part of one support of a record (#45), or say why
    it cannot be recorded.

    ``item`` is the evidence item (a source's claim) and ``aspect`` the part of it, one
    the item's class lists in ``browser_votes``. As for a sign-off, the curator must be
    allowed to sign off and must have seen the current record and score. A curator has
    one current vote per part: a new one ``replaces`` their earlier one, which stays on
    record. Other decisions made since the page opened do not refuse a vote.
    """
    form = spec.get("vote")
    if form is None:
        return Refusal(503, "Votes on supports are not configured in this schema.")
    if not records.get(record_id):
        return Refusal(404, f"No evidence record {record_id}.")
    refused = _not_a_curator(registry, orcid, open_sign_off, "vote")
    if refused:
        return refused
    record = _as_seen(records, record_id, seen_version, seen_rule_version, "voting")
    if isinstance(record, Refusal):
        return record
    item_type = evidence_items(record).get(item)
    item_class = spec["overlays"].get(item_type, item_type) if item_type else None
    votable = spec["classes"].get(item_class, {}).get("votes") or [] if item_class else []
    if not votable:
        return Refusal(422, f"{item} is not a support of {record_id} that can be voted on.")
    if aspect not in votable:
        return Refusal(422, f"aspect must be one of: {', '.join(votable)} (got {aspect!r})")
    problem = check_form(form, values)
    if problem:
        return Refusal(422, problem)
    earlier = [
        d
        for d in record_history(log, record, fresh=True)
        if d.get("format") == VOTE_FORMAT
        and (d.get("curator") or {}).get("orcid") == orcid
        and d.get("item_id") == item
        and d.get("aspect") == aspect
    ]
    decision: dict[str, Any] = {
        "format": VOTE_FORMAT,
        "decision_id": f"vote_{secrets.token_hex(8)}",
        "packet_id": record_id,
        "packet_version": record["record_version"],
        "score": _score(record),
        "item_id": item,
        "aspect": aspect,
        **{k: v.strip() for k, v in values.items() if isinstance(v, str) and v.strip()},
        "curator": _curator(registry, log, orcid, name, now),
        "decided_at": now.isoformat(),
    }
    if earlier:  # one vote per person per part of a support
        decision["replaces"] = earlier[-1]["decision_id"]
    log.append(decision)
    return decision


def add_support(
    records: RecordSource,
    log: DecisionStore,
    registry: Registry,
    spec: Mapping[str, Any],
    *,
    record_id: str,
    seen_version: str,
    seen_rule_version: str | None,
    values: Mapping[str, Any],
    orcid: str,
    name: str | None,
    now: datetime,
    open_sign_off: bool = False,
) -> dict[str, Any] | Refusal:
    """Record support a curator adds to a record (#44), e.g. a paper they confirm, or
    say why it cannot be recorded.

    ``values`` are the "Add support" form's (the view spec's ``addition``). As for a
    sign-off, the curator must be allowed to sign off and must have seen the current
    record and score. A curator adds a paper once (until they withdraw it); other
    curators can confirm the same paper. Other decisions made since the page opened
    do not refuse an addition.
    """
    form = spec.get("addition")
    if form is None:
        return Refusal(503, "Adding support is not configured in this schema.")
    if not records.get(record_id):
        return Refusal(404, f"No evidence record {record_id}.")
    refused = _not_a_curator(registry, orcid, open_sign_off, "add support")
    if refused:
        return refused
    record = _as_seen(records, record_id, seen_version, seen_rule_version, "adding support")
    if isinstance(record, Refusal):
        return record
    problem = check_form(form, values)
    if problem:
        return Refusal(422, problem)
    cleaned = {k: v.strip() for k, v in values.items() if isinstance(v, str) and v.strip()}
    paper = _field_with_role(form, "publication")
    history = record_history(log, record, fresh=True)
    mine = [
        a
        for a in current_additions(history, record["record_version"], None)
        if (a.get("curator") or {}).get("orcid") == orcid
    ]
    if paper and any(a.get(paper) == cleaned.get(paper) for a in mine):
        return Refusal(409, f"You have already added {cleaned[paper]} to {record_id}.")
    addition: dict[str, Any] = {
        "format": ADDITION_FORMAT,
        "decision_id": f"support_{secrets.token_hex(8)}",
        "packet_id": record_id,
        "packet_version": record["record_version"],
        "score": _score(record),
        **cleaned,
        "curator": _curator(registry, log, orcid, name, now),
        "decided_at": now.isoformat(),
    }
    log.append(addition)
    return addition


def withdraw_support(
    records: RecordSource,
    log: DecisionStore,
    registry: Registry,
    *,
    record_id: str,
    support: str,
    orcid: str,
    name: str | None,
    now: datetime,
    open_sign_off: bool = False,
) -> dict[str, Any] | Refusal:
    """Withdraw support a curator added to a record (#44). Only the curator who added it
    can; the addition stays on record, and is no longer shown."""
    record = records.get(record_id)
    if not record:
        return Refusal(404, f"No evidence record {record_id}.")
    refused = _not_a_curator(registry, orcid, open_sign_off, "withdraw support")
    if refused:
        return refused
    history = record_history(log, record, fresh=True)
    added = next(
        (
            d
            for d in history
            if d.get("format") == ADDITION_FORMAT and d.get("decision_id") == support
        ),
        None,
    )
    if added is None:
        return Refusal(404, f"No support {support} was added to {record_id}.")
    if (added.get("curator") or {}).get("orcid") != orcid:
        return Refusal(403, "Only the curator who added support can withdraw it.")
    if any(d.get("withdraws") == support for d in history):
        return Refusal(409, f"{support} has already been withdrawn.")
    withdrawal: dict[str, Any] = {
        "format": WITHDRAWAL_FORMAT,
        "decision_id": f"withdrawal_{secrets.token_hex(8)}",
        "packet_id": record_id,
        "withdraws": support,
        "curator": _curator(registry, log, orcid, name, now),
        "decided_at": now.isoformat(),
    }
    log.append(withdrawal)
    return withdrawal


def _field_with_role(form: Mapping[str, Any], role: str) -> str | None:
    """The name of the form field with this browser_role, if any.

    >>> _field_with_role({"fields": [{"name": "publication", "role": "publication"}]},
    ...                  "publication")
    'publication'
    """
    return next((f["name"] for f in form["fields"] if f.get("role") == role), None)
