"""The inclusion score of a SIEVE packet, with how it was computed (D-063).

mondo-ai scores every packet with SIEVE's reference implementation and writes the
score S on the statement. Everything that went into it travels in the packet: the
claim type's aggregation rule and the resources' quality ratings, in its
``reference_snapshot``. This module recomputes S from those, the same way::

    w_i = d_i * s_i * q_i * c_i              per evidence line
    L   = L0 + k * sum of w, strongest line per independence cluster
    S   = tanh(L / 2)

so curators can see why a statement scores what it does. The packet's own S is the
score; if the recomputed one disagrees, the packet is inconsistent and
:func:`score_packet` raises :class:`ScoreMismatch` (the build refuses it).
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field, replace
from typing import Any

from mondo_evidence_browser.model import EvidenceLine, EvidenceRecord

DIRECTIONS = {"supports": 1, "disputes": -1}

TOLERANCE = 5e-4
"""How far the recomputed S may be from the packet's (which mondo-ai rounds to 4 places)."""


class ScoreMismatch(ValueError):
    """A packet's stored score is not what its own evidence and rule give."""


@dataclass(frozen=True)
class LineScore:
    """How one evidence line enters the score, or why it does not."""

    line_id: str | None
    kind: str
    source: str | None
    direction: int | None
    s: float | None
    q: float | None
    q_basis: str | None
    c: float | None
    c_basis: str | None
    w: float | None
    cluster: str | None
    included: bool
    capped: bool = False
    reason: str | None = None


@dataclass(frozen=True)
class ScoreResult:
    """The score of one statement under one rule version, with its breakdown."""

    value: float | None
    band: str
    rule_id: str | None
    rule_version: str | None
    claim_type: str | None
    channel: str
    as_of: str | None
    L0: float | None
    k: float | None
    L: float | None
    lines: tuple[LineScore, ...]
    notes: tuple[str, ...] = field(default=())

    def to_dict(self) -> dict[str, Any]:
        """Plain-JSON form."""
        return asdict(self)


BAND = re.compile(r"^\s*(\w+)\s*(>=|<)\s*([-\d.]+)\s*$")


def band(value: float | None, bands: list[str]) -> str:
    """The rule's band for |S|, with the direction: "strong support", "weak dispute".

    >>> bands = ["strong >= 0.8", "moderate >= 0.4", "weak < 0.4"]
    >>> band(0.91, bands), band(0.5, bands), band(-0.35, bands), band(None, bands)
    ('strong support', 'moderate support', 'weak dispute', 'unscored')
    >>> band(0.0, bands)
    'no net evidence'
    """
    if value is None:
        return "unscored"
    if value == 0:
        return "no net evidence"
    side = "support" if value > 0 else "dispute"
    for entry in bands:
        found = BAND.match(entry)
        if not found:
            continue
        label, op, limit = found.group(1), found.group(2), float(found.group(3))
        if (op == ">=" and abs(value) >= limit) or (op == "<" and abs(value) < limit):
            return f"{label} {side}"
    return side


def _rule(raw: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """The aggregation rule for the packet's claim type, from its reference snapshot."""
    statement = raw.get("statement") or {}
    rules = (raw.get("reference_snapshot") or {}).get("aggregation_rules") or []
    return next((r for r in rules if r.get("claim_type") == statement.get("type")), None)


def _qualities(raw: Mapping[str, Any]) -> dict[str, float]:
    """Each resource's latest quality rating in the packet's reference snapshot."""
    out: dict[str, float] = {}
    for resource in (raw.get("reference_snapshot") or {}).get("resources") or []:
        ratings = sorted(
            resource.get("quality_ratings") or [], key=lambda r: str(r.get("valid_from", ""))
        )
        if ratings and ratings[-1].get("level") is not None:
            out[resource["id"]] = float(ratings[-1]["level"])
    return out


def score_packet(raw: Mapping[str, Any], record: EvidenceRecord) -> ScoreResult:
    """Recompute the packet's score from its own rule, and check it against the stored one.

    >>> from mondo_evidence_browser.adapters import adapt
    >>> rule = {"id": "r", "version": "1.0", "claim_type": "SynonymStatement",
    ...         "scaling_factor": 2.0, "default_quality": 0.5,
    ...         "strength_bands": ["strong >= 0.8", "moderate >= 0.4", "weak < 0.4"]}
    >>> line = {"id": "l", "type": "SieveEvidenceLine",
    ...         "direction_of_evidence_provided": "supports",
    ...         "score_of_evidence_provided": 0.9, "has_evidence_items": []}
    >>> packet = {"id": "p", "statement": {"type": "SynonymStatement", "subject": "MONDO:1",
    ...     "predicate": {"code": "oboInOwl:hasExactSynonym"}, "object": "x", "score": 0.4219,
    ...     "has_evidence_lines": [line]}, "reference_snapshot": {"aggregation_rules": [rule]}}
    >>> result = score_packet(packet, adapt(packet))
    >>> round(result.L, 4), result.value, result.band
    (0.9, 0.4219, 'moderate support')
    """
    statement = raw.get("statement") or {}
    rule = _rule(raw)
    stored = statement.get("score")
    if rule is None:
        return ScoreResult(
            value=None,
            band=band(None, []),
            rule_id=None,
            rule_version=None,
            claim_type=record.claim_type,
            channel=record.proposing_channel,
            as_of=raw.get("version"),
            L0=None,
            k=None,
            L=None,
            lines=tuple(
                _excluded(line, "no aggregation rule for this claim type") for line in record.lines
            ),
            notes=("The packet has no aggregation rule for this claim type.",),
        )
    k = float(rule.get("scaling_factor", 1.0))
    floor = float(rule.get("confidence_floor", 0.0))
    default_quality = float(rule.get("default_quality", 0.5))
    priors = {
        str(p.get("channel")): float(p.get("log_odds", 0.0)) for p in rule.get("claim_priors") or []
    }
    L0 = priors.get(record.proposing_channel, 0.0)
    qualities = _qualities(raw)
    lines = [_line(line, qualities, default_quality, floor) for line in record.lines]
    lines = _keep_strongest_per_cluster(lines)
    L = L0 + k * sum(line.w or 0.0 for line in lines if line.included)
    computed = math.tanh(L / 2)
    if stored is not None and abs(computed - float(stored)) > TOLERANCE:
        raise ScoreMismatch(
            f"{raw.get('id')}: stored score {stored} but its evidence and rule "
            f"{rule.get('id')} give {computed:.4f}"
        )
    value = float(stored) if stored is not None else computed
    return ScoreResult(
        value=value,
        band=band(value, list(rule.get("strength_bands") or [])),
        rule_id=rule.get("id"),
        rule_version=str(rule["version"]) if rule.get("version") is not None else None,
        claim_type=record.claim_type,
        channel=record.proposing_channel,
        as_of=raw.get("version"),
        L0=L0,
        k=k,
        L=L,
        lines=tuple(lines),
    )


def _line(
    line: EvidenceLine, qualities: Mapping[str, float], default_quality: float, floor: float
) -> LineScore:
    """Direction, strength, source quality and confidence of one line."""
    direction = DIRECTIONS.get((line.direction or "").lower())
    if direction is None:
        return _excluded(line, f"direction {line.direction!r} carries no support or dispute")
    if line.stored_score is None:
        return _excluded(line, "the line has no strength")
    if line.source is not None and line.source in qualities:
        q, q_basis = qualities[line.source], "packet's resource rating"
    else:
        q, q_basis = default_quality, "rule default (source not rated)"
    if line.confidence is not None:
        c, c_basis = line.confidence, "RECORDED"
    else:
        c, c_basis = 1.0, "PRIOR"
    base = LineScore(
        line_id=line.id,
        kind=line.kind.value,
        source=line.source,
        direction=direction,
        s=line.stored_score,
        q=q,
        q_basis=q_basis,
        c=c,
        c_basis=c_basis,
        w=None,
        cluster=line.cluster or line.id,
        included=False,
    )
    if c < floor:
        return replace(base, reason=f"confidence {c} below floor {floor}")
    return replace(base, w=direction * line.stored_score * q * c, included=True)


def _keep_strongest_per_cluster(lines: list[LineScore]) -> list[LineScore]:
    """Only the strongest line of each independence cluster counts (D-046)."""
    strongest: dict[str, int] = {}
    for index, line in enumerate(lines):
        if not line.included or line.cluster is None:
            continue
        best = strongest.get(line.cluster)
        if best is None or abs(line.w or 0.0) > abs(lines[best].w or 0.0):
            strongest[line.cluster] = index
    result = []
    for index, line in enumerate(lines):
        winner = strongest.get(line.cluster or "")
        if line.included and winner is not None and winner != index:
            line = replace(
                line,
                included=False,
                reason=(
                    f"dependent: same independence cluster as {lines[winner].source} "
                    "(D-046), only the strongest line counts"
                ),
            )
        result.append(line)
    return result


def _excluded(line: EvidenceLine, reason: str) -> LineScore:
    return LineScore(
        line_id=line.id,
        kind=line.kind.value,
        source=line.source,
        direction=DIRECTIONS.get((line.direction or "").lower()),
        s=None,
        q=None,
        q_basis=None,
        c=None,
        c_basis=None,
        w=None,
        cluster=line.cluster,
        included=False,
        reason=reason,
    )


def gauge_bands(strength_bands: list[str]) -> list[dict[str, Any]]:
    """A rule's bands of |S| as bands on the -1 .. +1 gauge, strongest support first.

    >>> bands = gauge_bands(["strong >= 0.8", "moderate >= 0.4", "weak < 0.4"])
    >>> [(b["min"], b["label"]) for b in bands][:3]
    [(0.8, 'strong support'), (0.4, 'moderate support'), (0.0, 'weak support')]
    >>> [(b["min"], b["label"]) for b in bands][3:]
    [(-0.4, 'weak dispute'), (-0.8, 'moderate dispute'), (-1.0, 'strong dispute')]
    """
    limits: list[tuple[float, str]] = []  # (lower bound of |S|, label), strongest first
    for entry in strength_bands:
        found = BAND.match(entry)
        if found:
            lower = float(found.group(3)) if found.group(2) == ">=" else 0.0
            limits.append((lower, found.group(1)))
    limits.sort(reverse=True)
    support: list[dict[str, Any]] = [
        {"min": lower, "label": f"{label} support"} for lower, label in limits
    ]
    uppers = [1.0] + [lower for lower, _ in limits[:-1]]  # each band's upper |S|
    # Disputes mirror the supports: weakest first, so the gauge reads +1 down to -1.
    dispute: list[dict[str, Any]] = [
        {"min": -upper, "label": f"{label} dispute"}
        for upper, (_, label) in reversed(list(zip(uppers, limits, strict=True)))
    ]
    return support + dispute
