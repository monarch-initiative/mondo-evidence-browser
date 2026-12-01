"""The inclusion score, recomputed from each packet's own aggregation rule (D-063)."""

import copy
import math
from typing import Any

import pytest

from mondo_evidence_browser.adapters import adapt
from mondo_evidence_browser.score import ScoreMismatch, gauge_bands, score_packet

PACKET = "mondoai:pkt/7e6679db8d3d"  # arginase deficiency, exact synonym "hyperargininemia"
DISPUTED = "mondoai:pkt/000bc26512aa"  # a mapping Orphanet disputes and DO supports


def _score(raw: dict[str, Any]) -> Any:
    record = adapt(raw)
    assert record is not None
    return score_packet(raw, record)


def test_every_fixture_packet_scores_what_it_says(raw_packets: list[dict[str, Any]]) -> None:
    """The browser's steps reproduce mondo-ai's stored S for every packet."""
    for raw in raw_packets:
        result = _score(raw)
        assert result.value == raw["statement"]["score"]
        assert math.tanh(result.L / 2) == pytest.approx(result.value, abs=5e-4), raw["id"]


def test_the_steps_come_from_the_packets_rule(raw_by_id: dict[str, dict[str, Any]]) -> None:
    raw = raw_by_id[PACKET]
    result = _score(raw)
    rule = raw["reference_snapshot"]["aggregation_rules"][0]
    assert (result.rule_id, result.rule_version) == (rule["id"], rule["version"])
    assert result.k == rule["scaling_factor"]
    assert result.L0 == 0.0  # SOURCE_INGEST's claim prior
    omim = next(line for line in result.lines if line.source == "infores:omim")
    assert omim.q == 0.9  # OMIM's quality rating in the snapshot
    assert omim.q_basis == "packet's resource rating"
    assert omim.w == pytest.approx(omim.s * 0.9)
    assert omim.cluster == "infores:omim"
    assert result.band == "strong support"


def test_a_disputing_line_counts_against(raw_by_id: dict[str, dict[str, Any]]) -> None:
    result = _score(raw_by_id[DISPUTED])
    directions = sorted(line.direction for line in result.lines if line.included)
    assert directions == [-1, 1]
    assert result.value is not None and result.value < 0
    assert result.band == "weak dispute"


def test_only_the_strongest_line_of_a_cluster_counts(raw_by_id: dict[str, dict[str, Any]]) -> None:
    raw = copy.deepcopy(raw_by_id[PACKET])
    lines = raw["statement"]["has_evidence_lines"]
    for line in lines:
        line["independence_cluster"] = "one cluster"
    strongest = max(lines, key=lambda line: line["score_of_evidence_provided"])
    raw["statement"].pop("score")  # no stored score to check against
    result = _score(raw)
    counted = [line for line in result.lines if line.included]
    assert [line.line_id for line in counted] == [strongest["id"]]
    dropped = next(line for line in result.lines if not line.included)
    assert dropped.reason and "same independence cluster" in dropped.reason


def test_a_packet_whose_score_its_evidence_does_not_give_is_refused(
    raw_by_id: dict[str, dict[str, Any]],
) -> None:
    raw = copy.deepcopy(raw_by_id[PACKET])
    raw["statement"]["score"] = 0.1
    with pytest.raises(ScoreMismatch, match=PACKET):
        _score(raw)


def test_a_packet_without_a_rule_for_its_claim_type_is_unscored(
    raw_by_id: dict[str, dict[str, Any]],
) -> None:
    raw = copy.deepcopy(raw_by_id[PACKET])
    raw["reference_snapshot"]["aggregation_rules"] = []
    result = _score(raw)
    assert result.value is None and result.band == "unscored"
    assert all(not line.included for line in result.lines)


def test_gauge_bands_cover_minus_one_to_one() -> None:
    bands = gauge_bands(["strong >= 0.8", "moderate >= 0.4", "weak < 0.4"])
    assert bands[0] == {"min": 0.8, "label": "strong support"}
    assert bands[-1] == {"min": -1.0, "label": "strong dispute"}
    assert [b["min"] for b in bands] == sorted((b["min"] for b in bands), reverse=True)
