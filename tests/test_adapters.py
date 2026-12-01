"""Adapters turn source-schema packets into the normalised record model."""

import copy
from typing import Any

from mondo_evidence_browser.adapters import adapt
from mondo_evidence_browser.model import ItemKind, packet_version

PACKET = "mondoai:pkt/7e6679db8d3d"  # arginase deficiency, exact synonym "hyperargininemia"
LEXICAL = "mondoai:pkt/fcd40e98174f"  # a mapping with a lexical-match line


def test_every_fixture_packet_adapts(raw_packets: list[dict[str, Any]]) -> None:
    records = [adapt(p) for p in raw_packets]
    assert all(r is not None for r in records)
    assert {r.adapter for r in records if r} == {"mondo-ai-sieve-profile"}
    assert {r.claim_type for r in records if r} == {"C003", "C004", "C006"}


def test_multi_source_packet_is_normalised(raw_by_id: dict[str, dict[str, Any]]) -> None:
    raw = raw_by_id[PACKET]
    record = adapt(raw)
    assert record is not None
    assert record.packet_id == PACKET
    assert record.statement_id == "mondoai:st/7e6679db8d3d"
    assert record.subject == "MONDO:0008814"
    assert record.subject_label is None  # the statement has ids only; the build labels it
    assert record.predicate == "oboInOwl:hasExactSynonym"
    assert record.predicate_label == "has exact synonym"
    assert (record.object, record.object_label) == ("hyperargininemia", "hyperargininemia")
    assert record.claim_type == "C003"
    assert record.proposing_channel == "SOURCE_INGEST"
    assert record.stored_status == raw["statement"]["review_state"]
    assert [line.kind for line in record.lines] == [ItemKind.CONCORDANCE, ItemKind.CONCORDANCE]
    assert [line.source for line in record.lines] == ["infores:omim", "infores:orphanet"]
    assert [line.cluster for line in record.lines] == ["infores:omim", "infores:orphanet"]
    assert [line.direction for line in record.lines] == ["supports", "supports"]
    item = record.lines[0].items[0]
    assert (item.type, item.raw["subject"]) == ("SynonymStatement", "OMIM:207800")
    assert record.raw is raw


def test_a_lexical_match_line_is_computational(raw_by_id: dict[str, dict[str, Any]]) -> None:
    """The record a lexical match is about does not make the line mixed."""
    record = adapt(raw_by_id[LEXICAL])
    assert record is not None
    lexical = next(line for line in record.lines if line.cluster == "mondoai:lexical")
    assert [item.kind for item in lexical.items] == [
        ItemKind.EXTERNAL_RECORD,
        ItemKind.COMPUTATIONAL,
    ]
    assert lexical.kind is ItemKind.COMPUTATIONAL
    assert lexical.source == "infores:orphanet"  # from the record; the score names none


def test_unrecognised_shapes_are_not_adapted() -> None:
    assert adapt({"foo": 1}) is None
    # The packet shape before the SIEVE profile: evidence lines on the packet.
    assert adapt({"id": "pkt_1", "statement": {"predicate": {}}, "has_evidence_lines": []}) is None


def test_an_unknown_item_type_is_kept_but_not_classified(
    raw_by_id: dict[str, dict[str, Any]],
) -> None:
    raw = copy.deepcopy(raw_by_id[PACKET])
    raw["statement"]["has_evidence_lines"][0]["has_evidence_items"] = [{"type": "NewKind"}]
    record = adapt(raw)
    assert record is not None and record.lines[0].kind is ItemKind.UNKNOWN


def test_packet_version_ignores_run_dates_but_tracks_evidence(
    raw_by_id: dict[str, dict[str, Any]],
) -> None:
    raw = raw_by_id[PACKET]
    rerun = copy.deepcopy(raw)
    rerun["version"] = "2027-01-01"
    for line in rerun["statement"]["has_evidence_lines"]:
        line["date_attached"] = line["last_confirmed"] = "2027-01-01"
    assert packet_version(rerun) == packet_version(raw)
    changed = copy.deepcopy(raw)
    changed["statement"]["has_evidence_lines"][0]["score_of_evidence_provided"] = 0.1
    assert packet_version(changed) != packet_version(raw)
