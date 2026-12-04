"""#45: curators agree or disagree with one part of one support (a source's mapping,
or what the source asserts), separately from signing off the statement."""

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from mondo_evidence_browser.records import VOTE_FORMAT
from mondo_evidence_browser.service import create_service
from tests.orcid import CARBERRY, id_token, jwks_endpoint
from tests.test_service import (
    PACKET,
    SANDBOX_CURATOR,
    _body,
    _history,
    _post,
    _settings,
    _stateless_client,
    _static,
)

OMIM = "mondoai:pc/ff0cac646ed8"  # OMIM's synonym claim in PACKET
ORDO = "mondoai:pc/1d2417e83fab"  # Orphanet's
SANDBOX = id_token(sub=SANDBOX_CURATOR, given_name="Sandbox", family_name="Curator")


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    return TestClient(create_service(_settings(tmp_path), orcid_transport=jwks_endpoint()))


def _vote(
    client: TestClient,
    item: str,
    aspect: str,
    vote: str,
    note: str | None = None,
    token: str | None = None,
    seen_version: str | None = None,
) -> Any:
    record = client.get(f"/api/records/{PACKET}").json()["record"]
    body = {
        "seen_version": seen_version or record["record_version"],
        "seen_rule_version": record["inclusion_score"]["rule_version"],
        "item": item,
        "aspect": aspect,
        "values": {"vote": vote, **({"note": note} if note else {})},
    }
    headers = {"Authorization": f"Bearer {token or id_token()}"} if token != "" else {}
    return client.post(f"/api/records/{PACKET}/votes", json=body, headers=headers)


def test_a_curator_agrees_with_one_part_of_a_support(client: TestClient) -> None:
    response = _vote(client, OMIM, "mapping", "agree", note="OMIM maps it exactly.")
    assert response.status_code == 201, response.text
    vote = response.json()["vote"]
    record = client.get(f"/api/records/{PACKET}").json()["record"]
    assert vote["format"] == VOTE_FORMAT
    assert (vote["packet_id"], vote["item_id"], vote["aspect"]) == (PACKET, OMIM, "mapping")
    assert (vote["vote"], vote["note"]) == ("agree", "OMIM maps it exactly.")
    assert vote["packet_version"] == record["record_version"]
    assert vote["score"]["rule_version"] == record["inclusion_score"]["rule_version"]
    assert vote["curator"]["orcid"] == f"ORCID:{CARBERRY}"
    history = _history(client)
    # Not a sign-off: the review history and the record's status are as they were.
    assert history["decisions"] == [] and history["status"] is None
    assert record["review_status"] == "unreviewed"
    assert history["support_votes"] == [{**vote, "out_of_date": False}]


def test_votes_are_valid_against_the_schema(client: TestClient) -> None:
    from linkml.validator import validate

    from mondo_evidence_browser.viewspec import SCHEMA_PATH

    first = _vote(client, OMIM, "assertion", "disagree", note="DO's synonym is broad.")
    second = _vote(client, OMIM, "assertion", "agree")
    for vote in (first.json()["vote"], second.json()["vote"]):
        report = validate(vote, str(SCHEMA_PATH), "SupportVoteDecision")
        assert not report.results, [r.message for r in report.results]


def test_one_current_vote_per_curator_per_part(client: TestClient) -> None:
    first = _vote(client, OMIM, "assertion", "disagree").json()["vote"]
    other_part = _vote(client, OMIM, "mapping", "agree").json()["vote"]
    other_box = _vote(client, ORDO, "assertion", "agree").json()["vote"]
    other_curator = _vote(client, OMIM, "assertion", "agree", token=SANDBOX).json()["vote"]
    changed = _vote(client, OMIM, "assertion", "agree", note="On reflection, exact.")
    changed_vote = changed.json()["vote"]
    assert "replaces" not in other_part and "replaces" not in other_box
    assert "replaces" not in other_curator
    assert changed_vote["replaces"] == first["decision_id"]
    current = {v["decision_id"] for v in _history(client)["support_votes"]}
    assert current == {
        other_part["decision_id"],
        other_box["decision_id"],
        other_curator["decision_id"],
        changed_vote["decision_id"],
    }


@pytest.mark.parametrize(
    ("item", "aspect", "vote", "status", "fragment"),
    [
        ("mondoai:pc/nope", "mapping", "agree", 422, "support"),
        ("ORPHANET:90", "mapping", "agree", 422, "support"),  # an item, but not a claim
        (OMIM, "wording", "agree", 422, "aspect"),
        (OMIM, "mapping", "maybe", 422, "vote must be one of"),
    ],
)
def test_a_vote_must_name_a_part_of_a_support_and_a_known_vote(
    client: TestClient, item: str, aspect: str, vote: str, status: int, fragment: str
) -> None:
    response = _vote(client, item, aspect, vote)
    assert response.status_code == status, response.text
    assert fragment in response.json()["detail"]


def test_votes_need_a_curator_and_the_version_they_saw(client: TestClient) -> None:
    assert _vote(client, OMIM, "mapping", "agree", token="").status_code == 401
    stranger = id_token(sub="0000-0002-1694-233X", given_name="A", family_name="Stranger")
    assert _vote(client, OMIM, "mapping", "agree", token=stranger).status_code == 403
    assert _vote(client, OMIM, "mapping", "agree", seen_version="v_old").status_code == 409


def test_a_vote_does_not_stand_in_the_way_of_a_sign_off(client: TestClient) -> None:
    """A sign-off is refused when someone decided since the page opened; a vote on a
    support is not such a decision, nor does it change the list's live statuses."""
    _vote(client, OMIM, "mapping", "agree", token=SANDBOX)
    assert PACKET not in client.get("/api/decisions/recent").json()["statuses"]
    response = _post(client, _body(client))
    assert response.status_code == 201, response.text
    assert _history(client)["status"] == "accepted"


def test_votes_work_on_the_stateless_lookups(tmp_path: Path) -> None:
    """The deployed service checks votes against per-record lookups, not the index."""
    settings = _settings(tmp_path)
    assert settings.site_dir is not None
    url = "https://data.example.org/lookup/"
    client = _stateless_client(tmp_path, url, _static(settings.site_dir / "data" / "lookup"))
    assert _vote(client, OMIM, "assertion", "disagree").status_code == 201
    assert _vote(client, "mondoai:pc/nope", "mapping", "agree").status_code == 422
