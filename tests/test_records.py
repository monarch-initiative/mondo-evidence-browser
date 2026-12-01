"""Building BrowserRecords: packet + Mondo membership + inclusion score + review status."""

import copy
import math
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from linkml.validator import validate

from mondo_evidence_browser.model import packet_version
from mondo_evidence_browser.mondo import MondoRelease
from mondo_evidence_browser.records import RecordBuilder, current_review_states, review_status
from mondo_evidence_browser.viewspec import SCHEMA_PATH

AS_OF = date(2026, 10, 20)
PACKET = "mondoai:pkt/7e6679db8d3d"  # arginase deficiency, exact synonym "Arginase deficiency"


@pytest.fixture(scope="module")
def builder(config_dir: Path) -> RecordBuilder:
    return RecordBuilder(
        mondo=MondoRelease.from_obo(Path(__file__).parent / "fixtures" / "mondo_subset.obo")
    )


@pytest.fixture(scope="module")
def config_dir() -> Path:  # module-scoped copy of the conftest fixture
    return Path(__file__).parent.parent / "config"


def test_record_adds_the_computed_slots(
    builder: RecordBuilder, raw_by_id: dict[str, dict[str, Any]]
) -> None:
    raw = raw_by_id[PACKET]
    record = builder.build(raw)
    assert record is not None
    assert record["id"] == PACKET
    assert record["statement"] == raw["statement"]  # the packet itself, unchanged
    assert record["reference_snapshot"] == raw["reference_snapshot"]
    assert (record["subject_label"], record["object_label"]) == (
        "arginase deficiency",
        "hyperargininemia",
    )
    assert record["mondo_membership"] == "IN_MONDO"
    assert record["mondo_release"] == "releases/2026-10-06"
    assert record["claim_type"] == "C003"
    assert record["sources"] == ["infores:omim", "infores:orphanet"]
    assert record["review_status"] == "unreviewed"
    assert record["record_version"] == packet_version(raw)


def test_ids_the_evidence_points_to_are_labelled(
    builder: RecordBuilder, raw_by_id: dict[str, dict[str, Any]]
) -> None:
    """A subclass parent by its Mondo label; a mapped record by the label the packet carries."""
    parent = builder.build(raw_by_id["mondoai:pkt/ae70157c0333"])
    assert parent is not None and parent["object_label"] == "urea cycle disorder"
    mapping = builder.build(raw_by_id["mondoai:pkt/fcd40e98174f"])
    assert mapping is not None and mapping["object_label"] == "Argininemia"


def test_inclusion_score_uses_schema_slot_names(
    builder: RecordBuilder, raw_by_id: dict[str, dict[str, Any]]
) -> None:
    record = builder.build(raw_by_id[PACKET])
    assert record is not None
    score = record["inclusion_score"]
    assert score["value"] == 0.9309  # as the packet states it
    assert (score["rule_id"], score["rule_version"]) == ("mondoai:rule/synonym-v1.0", "1.0")
    assert (score["claim_prior"], score["scaling"]) == (0.0, 2.0)
    assert math.tanh(score["log_odds"] / 2) == pytest.approx(0.9309, abs=5e-4)
    omim, orphanet = score["components"]
    assert omim["source"] == "infores:omim" and omim["source_prior"] == 0.9
    assert omim["confidence_basis"] == "PRIOR" and omim["counted"] is True
    assert orphanet["cluster"] == "infores:orphanet"
    assert orphanet["weight"] == pytest.approx(orphanet["strength"] * orphanet["source_prior"])


def test_candidates_are_statements_mondo_does_not_have(
    builder: RecordBuilder, raw_packets: list[dict[str, Any]]
) -> None:
    candidate = next(p for p in raw_packets if p["statement"]["object"] == "Arginase 1 deficiency")
    # Orphanet's "Arginase 1 deficiency" is not among arginase deficiency's synonyms.
    record = builder.build(candidate)
    assert record is not None and record["mondo_membership"] == "CANDIDATE"


def test_review_status_comes_from_the_decisions(
    builder: RecordBuilder, raw_by_id: dict[str, dict[str, Any]]
) -> None:
    raw = raw_by_id[PACKET]
    signed = {
        "outcome": "accepted",
        "packet_version": packet_version(raw),
        "score": {"rule_version": "1.0"},
    }
    record = builder.build(raw, decisions=[signed])
    assert record is not None and record["review_status"] == "accepted"
    old = {**signed, "packet_version": "v_0000000000000000"}
    record = builder.build(raw, decisions=[old])
    assert record is not None and record["review_status"] == "stale"


def _review(who: str, outcome: str, version: str = "v_1") -> dict[str, Any]:
    return {
        "curator": {"orcid": who},
        "outcome": outcome,
        "packet_version": version,
        "score": {"rule_version": "r1"},
    }


@pytest.mark.parametrize(
    ("reviews", "status"),
    [
        ([], "unreviewed"),
        ([("ana", "accepted"), ("ben", "accepted")], "accepted"),
        ([("ana", "rejected"), ("ben", "rejected")], "rejected"),
        ([("ana", "accepted"), ("ben", "rejected")], "controversial"),
        ([("ana", "accepted"), ("ben", "controversial")], "controversial"),
        ([("ana", "accepted"), ("ben", "deferred")], "accepted"),
        ([("ana", "deferred"), ("ben", "deferred")], "deferred"),
        ([("ana", "accepted", "v_0")], "stale"),
        ([("ana", "accepted", "v_0"), ("ben", "rejected")], "rejected"),
        # A curator's later review replaces their earlier one.
        ([("ana", "accepted"), ("ana", "rejected")], "rejected"),
        ([("ana", "accepted"), ("ben", "rejected"), ("ben", "accepted")], "accepted"),
        ([("ana", "accepted"), ("ana", "accepted", "v_0")], "stale"),
    ],
)
def test_review_status_is_the_consensus_of_each_curators_current_review(
    reviews: list[tuple[str, ...]], status: str
) -> None:
    assert review_status([_review(*r) for r in reviews], "v_1", "r1") == status


def test_current_reviews_say_which_are_out_of_date() -> None:
    decisions = [
        {**_review("ana", "accepted"), "decision_id": "dec_a"},
        {**_review("ben", "rejected", "v_0"), "decision_id": "dec_b"},
        {**_review("ana", "deferred"), "decision_id": "dec_c"},
    ]
    assert current_review_states(decisions, "v_1", "r1") == [
        {"decision_id": "dec_b", "out_of_date": True},
        {"decision_id": "dec_c", "out_of_date": False},
    ]


def test_unscored_claim_types_have_no_value(
    builder: RecordBuilder, raw_by_id: dict[str, dict[str, Any]]
) -> None:
    raw = copy.deepcopy(raw_by_id[PACKET])
    raw["statement"]["predicate"]["code"] = "RO:0004003"
    raw["statement"]["type"] = "SomeOtherStatement"  # no aggregation rule for it
    raw["statement"].pop("score")
    record = builder.build(raw)
    assert record is not None
    assert "value" not in record["inclusion_score"]
    assert record["inclusion_score"]["band"] == "unscored"
    assert record["mondo_membership"] == "NOT_CHECKED"


def test_unrecognised_packets_are_not_records(builder: RecordBuilder) -> None:
    assert builder.build({"hasEvidenceLines": []}) is None


def test_every_record_is_valid_against_the_browser_schema(
    builder: RecordBuilder, raw_packets: list[dict[str, Any]]
) -> None:
    for raw in raw_packets:
        record = builder.build(raw)
        report = validate(record, str(SCHEMA_PATH), "BrowserRecord")
        assert not report.results, (raw["id"], [r.message for r in report.results])


def test_schema_validation_catches_a_missing_required_slot(
    builder: RecordBuilder, raw_by_id: dict[str, dict[str, Any]]
) -> None:
    record = builder.build(raw_by_id[PACKET])
    assert record is not None
    del record["review_status"]
    report = validate(record, str(SCHEMA_PATH), "BrowserRecord")
    assert any("review_status" in r.message for r in report.results)


def test_score_has_no_worked_calculation_slot(
    builder: RecordBuilder, raw_by_id: dict[str, dict[str, Any]]
) -> None:
    """The formula is explained once on the list page; records carry only the numbers."""
    record = builder.build(raw_by_id[PACKET])
    assert record is not None and "calculation" not in record["inclusion_score"]


def test_the_score_says_in_plain_words_what_the_evidence_amounts_to(
    builder: RecordBuilder, raw_by_id: dict[str, Any]
) -> None:
    """The verdict a curator reads first: independent sources by name, score, caveats."""
    record = builder.build(raw_by_id[PACKET])
    assert record is not None
    assert record["inclusion_score"]["summary"] == (
        "Supported by 2 independent sources (OMIM and Orphanet Rare Disease Ontology). "
        "Score 0.93, strong support."
    )


def test_the_verdict_counts_dependent_sources_once() -> None:
    from mondo_evidence_browser.records import verdict

    class Line:
        def __init__(self, source: str, cluster: str, direction: int, included: bool) -> None:
            self.source, self.cluster, self.direction, self.included = (
                source,
                cluster,
                direction,
                included,
            )

    class Result:
        value, band, rule_version = 0.5, "moderate support", "1.0.0"
        lines = [
            Line("infores:omim", "omim", 1, True),
            Line("infores:doid", "omim", 1, False),  # derives from OMIM: same cluster
            Line("wikipedia", "wikipedia", -1, True),
        ]

    names = {"infores:omim": "OMIM", "wikipedia": "Wikipedia"}
    assert verdict(Result(), names) == (
        "Supported by 1 independent source (OMIM); disputed by 1 (Wikipedia). "
        "Score 0.50, moderate support."
    )


def test_claim_types_have_readable_labels() -> None:
    from mondo_evidence_browser.viewspec import build_view_spec

    titles = {e["value"]: e["title"] for e in build_view_spec()["enums"]["MondoClaimType"]}
    assert titles["C003"] == "Synonym"
