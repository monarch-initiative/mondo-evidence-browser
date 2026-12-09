"""Build BrowserRecords: a source packet plus everything the browser computes.

A BrowserRecord (see ``schema/browser.yaml``) is the packet itself, unchanged, plus:
the Mondo labels of its subject and object, its Mondo membership (the tab), claim type,
sources, inclusion score with how the packet's own rule computed it, review status from
the curators' sign-offs, and record version. Slot names here are the schema's; tests
validate every record against the schema.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from mondo_evidence_browser.adapters import adapt
from mondo_evidence_browser.mondo import MondoRelease
from mondo_evidence_browser.score import ScoreResult, score_packet

OPEN_STATUSES = ("unreviewed", "stale", "deferred")
"""Review statuses that put a record in the curation queue (deferred: D-053)."""

VOTE_FORMAT = "mondo-evidence-browser/support-vote/v1"
"""The format of a vote on one part of one support (#45), kept with the sign-offs."""


ADDITION_FORMAT = "mondo-evidence-browser/added-support/v1"
"""The format of support a curator adds to a record (#44), kept with the sign-offs."""

WITHDRAWAL_FORMAT = "mondo-evidence-browser/support-withdrawal/v1"
"""The format of a curator's withdrawal of support they added (#44)."""

PROFILE_FORMAT = "mondo-evidence-browser/reviewer-profile/v1"
"""The format of a reviewer's profile (#65), kept in the decision store under
:func:`profile_key`, not under any record."""

NOT_SIGN_OFFS = {VOTE_FORMAT, ADDITION_FORMAT, WITHDRAWAL_FORMAT, PROFILE_FORMAT}
"""Formats kept in the decision store that are not sign-offs of the statement."""


def is_vote(decision: Mapping[str, Any]) -> bool:
    """Whether a stored decision is a vote on a support rather than a sign-off.

    >>> is_vote({"format": VOTE_FORMAT}), is_vote({"outcome": "accepted"})
    (True, False)
    """
    return decision.get("format") == VOTE_FORMAT


def profile_key(orcid: str) -> str:
    """Where a reviewer's profiles are kept in the decision store (#65): a key of their
    own, beside the records' ids, so the store needs nothing new.

    >>> profile_key("ORCID:0000-0002-1825-0097")
    'profile:ORCID:0000-0002-1825-0097'
    """
    return f"profile:{orcid}"


def sign_offs(decisions: Iterable[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """The sign-offs among a record's decisions, leaving out votes on its supports and
    support curators added or withdrew.

    >>> [d["decision_id"] for d in sign_offs([{"decision_id": "dec_1"},
    ...     {"decision_id": "support_1", "format": ADDITION_FORMAT}])]
    ['dec_1']
    """
    return [d for d in decisions if d.get("format") not in NOT_SIGN_OFFS]


def current_additions(
    decisions: Iterable[Mapping[str, Any]], version: str, rule_version: str | None
) -> list[dict[str, Any]]:
    """The support curators have added to a record (#44) and not withdrawn, oldest
    first, and whether each was added on an older version.

    >>> added = {"format": ADDITION_FORMAT, "decision_id": "support_1",
    ...          "publication": "PMID:1", "packet_version": "v_1",
    ...          "score": {"rule_version": "r1"}}
    >>> other = {**added, "decision_id": "support_2", "packet_version": "v_0"}
    >>> gone = {"format": WITHDRAWAL_FORMAT, "withdraws": "support_1"}
    >>> [(a["decision_id"], a["out_of_date"]) for a in
    ...     current_additions([added, other, gone], "v_1", "r1")]
    [('support_2', True)]
    """
    decisions = list(decisions)
    withdrawn = {d["withdraws"] for d in decisions if d.get("format") == WITHDRAWAL_FORMAT}
    return [
        {**d, "out_of_date": not _on_version(d, version, rule_version)}
        for d in decisions
        if d.get("format") == ADDITION_FORMAT and d["decision_id"] not in withdrawn
    ]


def current_votes(
    decisions: Iterable[Mapping[str, Any]], version: str, rule_version: str | None
) -> list[dict[str, Any]]:
    """Each curator's current vote on each part of each support (#45), oldest first,
    and whether it was given on an older version.

    >>> v = {"format": VOTE_FORMAT, "curator": {"orcid": "ana"}, "item_id": "pc/1",
    ...      "aspect": "mapping", "vote": "agree", "packet_version": "v_1",
    ...      "score": {"rule_version": "r1"}}
    >>> later = {**v, "vote": "disagree"}
    >>> [(c["vote"], c["out_of_date"]) for c in current_votes([v, later], "v_1", "r1")]
    [('disagree', False)]
    """
    current: dict[tuple[Any, ...], Mapping[str, Any]] = {}
    for vote in filter(is_vote, decisions):
        who = ((vote.get("curator") or {}).get("orcid"), vote["item_id"], vote["aspect"])
        current.pop(who, None)
        current[who] = vote
    return [
        {**vote, "out_of_date": not _on_version(vote, version, rule_version)}
        for vote in current.values()
    ]


def current_reviews(decisions: Iterable[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """Each curator's current review of a record: their latest decision (#16).

    ``decisions`` are a record's decisions, oldest first. A curator's later decision
    replaces their earlier one; other curators' reviews stand. Votes on the record's
    supports (#45) are not reviews of it.

    >>> d = [{"curator": {"orcid": "ana"}, "outcome": "accepted"},
    ...      {"curator": {"orcid": "ben"}, "outcome": "rejected"},
    ...      {"curator": {"orcid": "ana"}, "outcome": "deferred"}]
    >>> [(r["curator"]["orcid"], r["outcome"]) for r in current_reviews(d)]
    [('ben', 'rejected'), ('ana', 'deferred')]
    """
    current: dict[Any, Mapping[str, Any]] = {}
    for decision in sign_offs(decisions):
        who = (decision.get("curator") or {}).get("orcid")
        current.pop(who, None)
        current[who] = decision
    return list(current.values())


def _on_version(review: Mapping[str, Any], version: str, rule_version: str | None) -> bool:
    """Whether a review was given on this record version and score rule version."""
    return bool(
        review["packet_version"] == version and review["score"]["rule_version"] == rule_version
    )


def current_review_states(
    decisions: Iterable[Mapping[str, Any]], version: str, rule_version: str | None
) -> list[dict[str, Any]]:
    """Each curator's current review, and whether it was given on an older version.

    What the record page sums up above the full history.

    >>> d = {"decision_id": "dec_1", "outcome": "accepted", "packet_version": "v_1",
    ...      "score": {"rule_version": "r1"}}
    >>> current_review_states([d], "v_2", "r1")
    [{'decision_id': 'dec_1', 'out_of_date': True}]
    """
    return [
        {
            "decision_id": r["decision_id"],
            "out_of_date": not _on_version(r, version, rule_version),
        }
        for r in current_reviews(decisions)
    ]


def review_status(
    decisions: Iterable[Mapping[str, Any]], version: str, rule_version: str | None
) -> str:
    """Workflow status given a record's decisions: the consensus of current reviews.

    Each curator's current review counts once. A review applies to one record version
    and one score rule version (D-048, D-051); one given on an earlier version is out
    of date and does not count, and if none is current the record is stale. A deferral
    abstains. The remaining reviews set the status when they agree; when they differ,
    the record is controversial.

    >>> review_status([], "v_1", "r1")
    'unreviewed'
    >>> d = {"outcome": "accepted", "packet_version": "v_1", "score": {"rule_version": "r1"}}
    >>> review_status([d], "v_1", "r1"), review_status([d], "v_2", "r1")
    ('accepted', 'stale')
    """
    reviews = current_reviews(decisions)
    if not reviews:
        return "unreviewed"
    current = [r for r in reviews if _on_version(r, version, rule_version)]
    if not current:
        return "stale"
    outcomes = {str(r["outcome"]) for r in current} - {"deferred"}
    if not outcomes:
        return "deferred"
    return outcomes.pop() if len(outcomes) == 1 else "controversial"


def _drop_none(values: Mapping[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in values.items() if v is not None}


def _names(names: list[str]) -> str:
    """'A', 'A and B', 'A, B and C'.

    >>> _names(["OMIM"]), _names(["A", "B", "C"])
    ('OMIM', 'A, B and C')
    """
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def verdict(result: Any, names: Mapping[str, str]) -> str:
    """What the evidence amounts to, in a line a curator reads first.

    Counts independent sources (clusters, D-046) for and against, names them (by the
    names in ``names``, e.g. ``infores:omim`` → OMIM), and gives the score with its band.
    """

    def side(direction: int) -> tuple[int, list[str]]:
        lines = [x for x in result.lines if x.included and x.direction * direction > 0]
        clusters = {x.cluster for x in lines}
        sources = {x.source for x in lines if x.source}
        return len(clusters), sorted(names.get(r, r) for r in sources)

    supported, for_names = side(1)
    disputed, against_names = side(-1)
    plural = "s" if supported != 1 else ""
    if supported and disputed:
        evidence = (
            f"Supported by {supported} independent source{plural} ({_names(for_names)}); "
            f"disputed by {disputed} ({_names(against_names)})."
        )
    elif supported:
        evidence = f"Supported by {supported} independent source{plural} ({_names(for_names)})."
    elif disputed:
        evidence = (
            f"Disputed by {disputed} independent source{'s' if disputed != 1 else ''} "
            f"({_names(against_names)})."
        )
    else:
        evidence = "No evidence counts towards the score yet."
    if result.value is None:
        score = "Not scored: the packet has no rule for this claim type."
    else:
        score = f"Score {result.value:.2f}, {result.band}."
    caveat = " Rule not yet calibrated." if "uncalibrated" in str(result.rule_version) else ""
    return f"{evidence} {score}{caveat}"


def inclusion_score(result: ScoreResult, summary: str | None = None) -> dict[str, Any]:
    """A :class:`ScoreResult` as an ``InclusionScore`` instance."""
    return _drop_none(
        {
            "value": result.value,
            "summary": summary,
            "band": result.band,
            "rule_id": result.rule_id,
            "rule_version": result.rule_version,
            "as_of": result.as_of,
            "claim_prior": result.L0,
            "scaling": result.k,
            "log_odds": result.L,
            "proposing_channel": result.channel,
            "components": [
                _drop_none(
                    {
                        "line_id": line.line_id,
                        "kind": line.kind,
                        "source": line.source,
                        "direction": line.direction,
                        "strength": line.s,
                        "source_prior": line.q,
                        "source_prior_basis": line.q_basis,
                        "confidence": line.c,
                        "confidence_basis": line.c_basis,
                        "weight": line.w,
                        "cluster": line.cluster,
                        "counted": line.included,
                        "capped": line.capped,
                        "reason": line.reason,
                    }
                )
                for line in result.lines
            ],
            "notes": list(result.notes) or None,
        }
    )


def resource_names(raw: Mapping[str, Any]) -> dict[str, str]:
    """Names of the resources in a packet's reference snapshot, by id.

    >>> resource_names({"reference_snapshot": {"resources": [
    ...     {"id": "infores:omim", "label": "OMIM"}]}})
    {'infores:omim': 'OMIM'}
    """
    snapshot = raw.get("reference_snapshot") or {}
    return {
        r["id"]: r.get("label") or r["id"] for r in snapshot.get("resources") or [] if "id" in r
    }


@dataclass(frozen=True)
class RecordBuilder:
    """Everything needed to turn packets into records."""

    mondo: MondoRelease

    def build(
        self,
        raw: Mapping[str, Any],
        decisions: Iterable[Mapping[str, Any]] = (),
        previous_ids: Iterable[str] = (),
    ) -> dict[str, Any] | None:
        """The BrowserRecord for a packet, or None if no adapter recognises it.

        ``decisions`` are the packet's sign-offs, oldest first, including those given
        under ``previous_ids``: ids the same statement had before (in an older packet
        format), whose sign-offs carry over. Raises
        :class:`~mondo_evidence_browser.score.ScoreMismatch` for a packet whose stored
        score its own evidence does not give.
        """
        record = adapt(raw)
        if record is None:
            return None
        result = score_packet(raw, record)
        version = record.version
        return _drop_none(
            {
                **raw,
                # The packet is an EvidencePacket; as a record it is the browser's subclass.
                "type": "BrowserRecord",
                "subject_label": self.mondo.label(record.subject),
                "object_label": record.object_label or self.mondo.label(record.object),
                "mondo_membership": self.mondo.membership(
                    record.subject, record.predicate, record.object
                ),
                "mondo_release": self.mondo.version,
                "claim_type": record.claim_type,
                "sources": list(record.sources),
                "inclusion_score": inclusion_score(result, verdict(result, resource_names(raw))),
                "review_status": review_status(decisions, version, result.rule_version),
                "record_version": version,
                "previous_ids": sorted(previous_ids) or None,
            }
        )
