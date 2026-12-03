"""#44: a curator adds support to a record, e.g. a paper (PMID) they confirm, shown under
"Supported by" as reported in literature and confirmed by their ORCID. Not counted in
the score; a curator can withdraw what they added, which stays on record."""

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from mondo_evidence_browser.records import ADDITION_FORMAT, WITHDRAWAL_FORMAT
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

SANDBOX = id_token(sub=SANDBOX_CURATOR, given_name="Sandbox", family_name="Curator")
PAPER = "PMID:12345"


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    return TestClient(create_service(_settings(tmp_path), orcid_transport=jwks_endpoint()))


def _add(
    client: TestClient,
    token: str | None = None,
    seen_version: str | None = None,
    **values: str,
) -> Any:
    record = client.get(f"/api/records/{PACKET}").json()["record"]
    body = {
        "seen_version": seen_version or record["record_version"],
        "seen_rule_version": record["inclusion_score"]["rule_version"],
        "values": {"publication": PAPER, "direction": "supports", **values},
    }
    headers = {"Authorization": f"Bearer {token or id_token()}"} if token != "" else {}
    return client.post(f"/api/records/{PACKET}/supports", json=body, headers=headers)


def _withdraw(client: TestClient, support: str, token: str | None = None) -> Any:
    headers = {"Authorization": f"Bearer {token or id_token()}"}
    return client.post(
        f"/api/records/{PACKET}/withdrawals", json={"support": support}, headers=headers
    )


def test_a_curator_adds_a_paper_as_support(client: TestClient) -> None:
    response = _add(
        client, publication_title="Arginase deficiency in two siblings.", note="Case report."
    )
    assert response.status_code == 201, response.text
    added = response.json()["support"]
    record = client.get(f"/api/records/{PACKET}").json()["record"]
    assert added["format"] == ADDITION_FORMAT
    assert added["decision_id"].startswith("support_")
    assert (added["packet_id"], added["publication"], added["direction"]) == (
        PACKET,
        PAPER,
        "supports",
    )
    assert added["publication_title"] == "Arginase deficiency in two siblings."
    assert added["note"] == "Case report."
    assert added["packet_version"] == record["record_version"]
    assert added["score"]["rule_version"] == record["inclusion_score"]["rule_version"]
    assert added["curator"]["orcid"] == f"ORCID:{CARBERRY}"
    history = _history(client)
    assert history["added_supports"] == [{**added, "out_of_date": False}]
    # Not a sign-off: no review, no status, nothing on the list's live statuses.
    assert history["decisions"] == [] and history["status"] is None
    assert PACKET not in client.get("/api/decisions/recent").json()["statuses"]


def test_a_paper_can_dispute_the_statement(client: TestClient) -> None:
    added = _add(client, direction="disputes").json()["support"]
    assert added["direction"] == "disputes"


def test_additions_and_withdrawals_are_valid_against_the_schema(client: TestClient) -> None:
    from linkml.validator import validate

    from mondo_evidence_browser.viewspec import SCHEMA_PATH

    added = _add(client).json()["support"]
    withdrawn = _withdraw(client, added["decision_id"]).json()["withdrawal"]
    for value, cls in ((added, "AddedSupportDecision"), (withdrawn, "SupportWithdrawal")):
        report = validate(value, str(SCHEMA_PATH), cls)
        assert not report.results, [r.message for r in report.results]


@pytest.mark.parametrize(
    ("values", "fragment"),
    [
        ({"publication": "12345"}, "publication"),  # without its prefix
        ({"publication": "PMID:abc"}, "publication"),
        ({"publication": "DOI:10.1/x"}, "publication"),
        ({"publication": ""}, "publication is required"),
        ({"direction": "maybe"}, "direction must be one of"),
        ({"colour": "red"}, "unknown field"),
    ],
)
def test_a_paper_must_be_a_pmid_and_say_which_way_it_points(
    client: TestClient, values: dict[str, str], fragment: str
) -> None:
    response = _add(client, **values)
    assert response.status_code == 422, response.text
    assert fragment in response.json()["detail"]


def test_a_curator_adds_a_paper_once(client: TestClient) -> None:
    assert _add(client).status_code == 201
    again = _add(client, direction="disputes")
    assert again.status_code == 409
    assert PAPER in again.json()["detail"]
    # Another curator can confirm the same paper.
    assert _add(client, token=SANDBOX).status_code == 201


def test_additions_need_a_curator_and_the_version_they_saw(client: TestClient) -> None:
    assert _add(client, token="").status_code == 401
    stranger = id_token(sub="0000-0002-1694-233X", given_name="A", family_name="Stranger")
    assert _add(client, token=stranger).status_code == 403
    assert _add(client, seen_version="v_old").status_code == 409


def test_a_curator_withdraws_what_they_added(client: TestClient) -> None:
    added = _add(client).json()["support"]
    others = _add(client, token=SANDBOX).json()["support"]
    # Only the curator who added it can withdraw it.
    assert _withdraw(client, added["decision_id"], token=SANDBOX).status_code == 403
    response = _withdraw(client, added["decision_id"])
    assert response.status_code == 201, response.text
    withdrawal = response.json()["withdrawal"]
    assert withdrawal["format"] == WITHDRAWAL_FORMAT
    assert withdrawal["withdraws"] == added["decision_id"]
    assert withdrawal["curator"]["orcid"] == f"ORCID:{CARBERRY}"
    current = _history(client)["added_supports"]
    assert [s["decision_id"] for s in current] == [others["decision_id"]]
    # Once withdrawn, it is gone; the paper can be added again.
    assert _withdraw(client, added["decision_id"]).status_code == 409
    assert _withdraw(client, "support_nope").status_code == 404
    assert _add(client).status_code == 201


def test_an_addition_does_not_stand_in_the_way_of_a_sign_off(client: TestClient) -> None:
    _add(client, token=SANDBOX)
    response = _post(client, _body(client))
    assert response.status_code == 201, response.text
    assert _history(client)["status"] == "accepted"


def test_additions_work_on_the_stateless_lookups(tmp_path: Path) -> None:
    """The deployed service checks additions against per-record lookups, not the index."""
    settings = _settings(tmp_path)
    assert settings.site_dir is not None
    url = "https://data.example.org/lookup/"
    client = _stateless_client(tmp_path, url, _static(settings.site_dir / "data" / "lookup"))
    added = _add(client)
    assert added.status_code == 201, added.text
    assert _withdraw(client, added.json()["support"]["decision_id"]).status_code == 201
