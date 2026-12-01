"""Adapters from source packet schemas to the normalised record model.

Each adapter recognises one source shape. :func:`adapt` tries them in order and
returns None for a shape nobody recognises, so ingest can report it instead of
guessing. To support a new schema version, add an adapter here; nothing else in the
browser should need to change.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from mondo_evidence_browser.model import (
    EvidenceItem,
    EvidenceLine,
    EvidenceRecord,
    ItemKind,
    claim_type_for,
)

ITEM_KINDS: dict[str, ItemKind] = {
    # A source's own claim of the statement, normalised to Mondo ids.
    "SynonymStatement": ItemKind.CONCORDANCE,
    "MappingStatement": ItemKind.CONCORDANCE,
    "SubclassStatement": ItemKind.CONCORDANCE,
    "ExternalRecord": ItemKind.EXTERNAL_RECORD,
    "ComputationalScore": ItemKind.COMPUTATIONAL,
    "Publication": ItemKind.DOCUMENT,
}


def _sieve_item(raw: Mapping[str, Any]) -> EvidenceItem:
    """Normalise one SIEVE profile evidence item; its source is the resource it is from.

    >>> item = _sieve_item({"id": "x", "type": "SynonymStatement", "resource": "infores:omim"})
    >>> item.kind.value, item.source
    ('concordance', 'infores:omim')
    >>> _sieve_item({"id": "y", "type": "Something"}).kind.value
    'unknown'
    """
    item_type = str(raw.get("type", ""))
    return EvidenceItem(
        id=raw.get("id"),
        kind=ITEM_KINDS.get(item_type, ItemKind.UNKNOWN),
        type=item_type,
        source=raw.get("resource"),
        raw=raw,
    )


def _sieve_line(raw: Mapping[str, Any]) -> EvidenceLine:
    """Normalise one SIEVE evidence line."""
    score = raw.get("score_of_evidence_provided")
    confidence = raw.get("confidence")
    return EvidenceLine(
        id=raw.get("id"),
        direction=raw.get("direction_of_evidence_provided"),
        strength_label=raw.get("strength_of_evidence_provided"),
        stored_score=float(score) if score is not None else None,
        confidence=float(confidence) if confidence is not None else None,
        items=tuple(_sieve_item(i) for i in raw.get("has_evidence_items") or ()),
        raw=raw,
        cluster=raw.get("independence_cluster"),
    )


def _record_label(statement: Mapping[str, Any], record_id: str) -> str | None:
    """The label of a source record the evidence carries, by its id.

    Mappings point at another source's record; the packet carries that record (an
    ``ExternalRecord``, on a line or as what a source claim was ``reported_in``).

    >>> line = {"has_evidence_items": [{"type": "ExternalRecord", "id": "OMIM:1", "label": "x"}]}
    >>> _record_label({"has_evidence_lines": [line]}, "OMIM:1")
    'x'
    """
    for line in statement.get("has_evidence_lines") or ():
        for item in line.get("has_evidence_items") or ():
            for found in (item, *(item.get("reported_in") or ())):
                if (
                    isinstance(found, Mapping)
                    and found.get("type") == "ExternalRecord"
                    and found.get("id") == record_id
                    and found.get("label")
                ):
                    return str(found["label"])
    return None


def _matches_sieve_profile(raw: Mapping[str, Any]) -> bool:
    statement = raw.get("statement")
    return (
        isinstance(raw.get("id"), str)
        and isinstance(statement, Mapping)
        and isinstance(statement.get("predicate"), Mapping)
        and "has_evidence_lines" in statement
    )


def _adapt_sieve_profile(raw: Mapping[str, Any]) -> EvidenceRecord:
    """mondo-ai's SIEVE profile packets (``packet_store*/packets_*.jsonl.gz``).

    The statement carries its evidence lines, score and review state. It names its
    subject and object by id only; the build adds the Mondo term's label.

    >>> record = adapt({"id": "mondoai:pkt/1", "statement": {
    ...     "id": "mondoai:st/1", "type": "SynonymStatement", "subject": "MONDO:1",
    ...     "predicate": {"code": "oboInOwl:hasExactSynonym", "label": "has exact synonym"},
    ...     "object": "x", "proposing_channel": "SOURCE_INGEST", "has_evidence_lines": []}})
    >>> record.claim_type, record.proposing_channel, record.object_label
    ('C003', 'SOURCE_INGEST', 'x')
    """
    statement = raw["statement"]
    predicate = statement["predicate"]
    code = predicate.get("code") or ""
    claim_type = claim_type_for(code)
    obj = statement.get("object") or ""
    return EvidenceRecord(
        packet_id=raw["id"],
        statement_id=statement.get("id"),
        subject=statement.get("subject") or "",
        subject_label=None,
        predicate=code,
        predicate_label=predicate.get("label"),
        object=obj,
        # A synonym's object is its text. Other objects are ids: a source record the
        # evidence carries is labelled from it; a Mondo term, by the build.
        object_label=obj if claim_type == "C003" else _record_label(statement, obj),
        statement_text=statement.get("statement_text"),
        claim_type=claim_type,
        proposing_channel=statement.get("proposing_channel") or "unknown",
        stored_status=statement.get("review_state"),
        lines=tuple(_sieve_line(line) for line in statement.get("has_evidence_lines") or ()),
        adapter="mondo-ai-sieve-profile",
        raw=raw,
    )


@dataclass(frozen=True)
class Adapter:
    """A recogniser plus a converter for one source schema."""

    name: str
    matches: Callable[[Mapping[str, Any]], bool]
    convert: Callable[[Mapping[str, Any]], EvidenceRecord]


ADAPTERS: tuple[Adapter, ...] = (
    Adapter("mondo-ai-sieve-profile", _matches_sieve_profile, _adapt_sieve_profile),
)


def adapt(raw: Mapping[str, Any]) -> EvidenceRecord | None:
    """Normalise a raw packet with the first adapter that recognises it.

    >>> adapt({"not": "a packet"}) is None
    True
    """
    for adapter in ADAPTERS:
        if adapter.matches(raw):
            return adapter.convert(raw)
    return None
