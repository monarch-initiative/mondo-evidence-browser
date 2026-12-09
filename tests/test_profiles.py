"""#65: reviewer profiles. A reviewer says who they are as a reviewer, linked to their
ORCID: their perspective (from a list) and their specialties (Mondo terms). Profiles are
self-declared, kept append-only in the decision store like sign-offs, and each decision
records the reviewer's profile as it was then, so the sign-off form no longer asks for a
perspective. Later, a specialty that covers the reviewed term can weigh more."""

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from mondo_evidence_browser.records import PROFILE_FORMAT
from mondo_evidence_browser.service import ServiceSettings, create_service
from tests.orcid import CARBERRY, id_token, jwks_endpoint
from tests.test_service import (
    PACKET,
    SANDBOX_CURATOR,
    _body,
    _post,
    _settings,
    _stateless_client,
    _static,
)

ME = f"ORCID:{CARBERRY}"
ARGINASE = "MONDO:0008814"
SARCOMA = "MONDO:0006861"
STRANGER = id_token(sub="0000-0002-1694-233X", given_name="A", family_name="Stranger")


@pytest.fixture
def settings(tmp_path: Path) -> ServiceSettings:
    return _settings(tmp_path)


@pytest.fixture
def client(settings: ServiceSettings) -> TestClient:
    return TestClient(create_service(settings, orcid_transport=jwks_endpoint()))


def _save(client: TestClient, token: str | None = None, **values: Any) -> Any:
    body = {"values": {"perspective": "clinician", "specialties": [ARGINASE], **values}}
    headers = {"Authorization": f"Bearer {token or id_token()}"} if token != "" else {}
    return client.post("/api/profile", json=body, headers=headers)


def _profile(client: TestClient, orcid: str = CARBERRY) -> Any:
    return client.get(f"/api/profiles/{orcid}").json()["profile"]


def test_a_reviewer_saves_their_profile_under_their_orcid(client: TestClient) -> None:
    response = _save(client)
    assert response.status_code == 201, response.text
    profile = response.json()["profile"]
    assert profile["format"] == PROFILE_FORMAT
    assert profile["orcid"] == ME
    assert profile["name"] == "Josiah Carberry"  # from ORCID
    assert profile["perspective"] == "clinician"
    assert profile["specialties"] == [ARGINASE]
    assert profile["decided_at"]  # when it was saved
    assert _profile(client) == profile
    # By ORCID iD in any of its usual forms.
    assert _profile(client, ME) == profile
    assert _profile(client, f"https://orcid.org/{CARBERRY}") == profile


def test_a_reviewer_without_a_profile_has_none(client: TestClient) -> None:
    assert _profile(client) is None
    assert client.get("/api/profiles/not-an-orcid").status_code == 422


def test_a_new_profile_replaces_the_old_one_which_stays_on_record(client: TestClient) -> None:
    first = _save(client).json()["profile"]
    second = _save(client, perspective="researcher", specialties=[ARGINASE, SARCOMA])
    assert second.status_code == 201, second.text
    latest = second.json()["profile"]
    assert latest["replaces"] == first["decision_id"]
    assert _profile(client) == latest
    assert latest["specialties"] == [ARGINASE, SARCOMA]


def test_specialties_are_optional(client: TestClient) -> None:
    response = _save(client, specialties=[])
    assert response.status_code == 201, response.text
    assert "specialties" not in response.json()["profile"]


def test_each_decision_records_the_reviewers_profile_as_it_was(client: TestClient) -> None:
    _save(client, perspective="clinician", specialties=[ARGINASE])
    decision = _post(client, _body(client)).json()["decision"]
    assert decision["curator"]["perspective"] == "clinician"
    assert decision["curator"]["specialties"] == [ARGINASE]
    # A later profile does not rewrite the decision.
    _save(client, perspective="researcher", specialties=[])
    history = client.get(f"/api/records/{PACKET}/decisions").json()["decisions"]
    assert history[-1]["curator"]["perspective"] == "clinician"


def test_without_a_profile_a_decision_records_no_perspective(client: TestClient) -> None:
    decision = _post(client, _body(client)).json()["decision"]
    assert "perspective" not in decision["curator"]
    assert "specialties" not in decision["curator"]


def test_the_sign_off_form_no_longer_asks_for_a_perspective(client: TestClient) -> None:
    response = _post(client, _body(client, perspective="clinical"))
    assert response.status_code == 422
    assert "unknown field" in response.json()["detail"]


@pytest.mark.parametrize(
    ("values", "fragment"),
    [
        ({"perspective": "astronaut"}, "perspective must be one of"),
        ({"perspective": ""}, "perspective is required"),
        ({"specialties": ["cancer"]}, "specialties"),
        ({"specialties": ["MONDO:12"]}, "specialties"),
        ({"specialties": "MONDO:0008814"}, "specialties must be a list"),
        ({"colour": "red"}, "unknown field"),
    ],
)
def test_a_profile_is_checked_against_its_form(
    client: TestClient, values: dict[str, Any], fragment: str
) -> None:
    response = _save(client, **values)
    assert response.status_code == 422, response.text
    assert fragment in response.json()["detail"]


def test_a_profile_needs_an_orcid_login_and_a_curator(client: TestClient) -> None:
    assert _save(client, token="").status_code == 401
    assert _save(client, token=STRANGER).status_code == 403
    sandbox = id_token(sub=SANDBOX_CURATOR, given_name="Sandbox", family_name="Curator")
    assert _save(client, token=sandbox).status_code == 201


def test_under_open_sign_off_anyone_with_an_orcid_can_have_a_profile(
    settings: ServiceSettings,
) -> None:
    client = TestClient(
        create_service(replace(settings, open_sign_off=True), orcid_transport=jwks_endpoint())
    )
    assert _save(client, token=STRANGER).status_code == 201


def test_profiles_are_not_records(client: TestClient) -> None:
    """Profiles share the decision store, but are not decisions on any record."""
    _save(client)
    assert client.get("/api/decisions/recent").json()["statuses"] == {}


def test_profiles_and_decisions_are_valid_against_the_schema(client: TestClient) -> None:
    from linkml.validator import validate

    from mondo_evidence_browser.viewspec import SCHEMA_PATH

    profile = _save(client).json()["profile"]
    decision = _post(client, _body(client)).json()["decision"]
    for value, cls in ((profile, "ReviewerProfileRecord"), (decision, "Decision")):
        report = validate(value, str(SCHEMA_PATH), cls)
        assert not report.results, [r.message for r in report.results]


def test_profiles_work_on_the_stateless_service(tmp_path: Path) -> None:
    """The deployed service keeps profiles in its GitHub decision store."""
    settings = _settings(tmp_path)
    assert settings.site_dir is not None
    url = "https://data.example.org/lookup/"
    client = _stateless_client(tmp_path, url, _static(settings.site_dir / "data" / "lookup"))
    saved = _save(client)
    assert saved.status_code == 201, saved.text
    assert _profile(client) == saved.json()["profile"]
    decision = _post(client, _body(client)).json()["decision"]
    assert decision["curator"]["perspective"] == "clinician"
