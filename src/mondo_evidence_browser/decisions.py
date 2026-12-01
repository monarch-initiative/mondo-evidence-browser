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
"""

from __future__ import annotations

import json
import os
import secrets
import threading
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

from mondo_evidence_browser.records import review_status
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
    """
    fields = {f["name"]: f for f in form["fields"]}
    unknown = sorted(set(values) - set(fields))
    if unknown:
        return f"unknown field(s): {', '.join(unknown)}"
    for name, field in fields.items():
        value = values.get(name)
        if value in (None, ""):
            if field["required"]:
                return f"{name} is required"
            continue
        if not isinstance(value, str):
            return f"{name} must be text"
        if field["kind"] == "enum":
            allowed = [o["value"] for o in field["options"]]
            if value not in allowed:
                return f"{name} must be one of: {', '.join(allowed)} (got {value!r})"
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
    record = records.get(record_id)
    if record is None:
        return Refusal(404, f"No evidence record {record_id}.")
    agent = registry.agent(orcid)
    unregistered = agent is None and open_sign_off
    if not unregistered and (agent is None or agent.kind != "person" or not agent.can_sign_off):
        return Refusal(
            403,
            f"{orcid} is not a curator in the agent registry, so it cannot sign off. "
            "Ask a Mondo administrator to add you to config/agents.yaml.",
        )

    def changed(found: Mapping[str, Any]) -> bool:
        rule = found["inclusion_score"].get("rule_version")
        return bool(seen_version != found["record_version"] or seen_rule_version != rule)

    if changed(record):
        # A cached lookup may predate a rebuild the curator already sees: check afresh.
        records.refresh(record_id)
        record = records.get(record_id) or record
    score = record["inclusion_score"]
    if changed(record):
        return Refusal(
            409,
            "This record or its score changed after you opened it. Review it again "
            "before signing off.",
        )
    problem = check_form(form, values)
    if problem:
        return Refusal(422, problem)
    history = record_history(log, record, fresh=True)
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
        "score": {
            k: score.get(k) for k in ("value", "band", "rule_id", "rule_version") if k in score
        },
        **{k: v.strip() for k, v in values.items() if isinstance(v, str) and v.strip()},
        "curator": {
            "orcid": orcid,
            "name": name or (agent.name if agent else None),
            "role": agent.role if agent else UNREGISTERED,
            "trust": registry.agent_trust(orcid, now.date()),
            "trust_as_of": now.date().isoformat(),
        },
        "decided_at": now.isoformat(),
    }
    if earlier:  # one review per person per record (#16): this one replaces theirs
        decision["replaces"] = earlier[-1]["decision_id"]
    decision["curator"] = {k: v for k, v in decision["curator"].items() if v is not None}
    log.append(decision)
    status = review_status(
        [*history, decision], record["record_version"], score.get("rule_version")
    )
    records.note_status(record, status)
    return decision
