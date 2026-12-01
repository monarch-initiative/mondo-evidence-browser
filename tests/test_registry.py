"""The agent registry: who may sign off, with dated trust levels."""

from datetime import date
from pathlib import Path

from mondo_evidence_browser.registry import Registry, normalise_orcid

CARBERRY = "ORCID:0000-0002-1825-0097"


def test_shipped_registry_loads(config_dir: Path) -> None:
    registry = Registry.from_dir(config_dir)
    agent = registry.agent(CARBERRY)
    assert agent is not None and agent.can_sign_off
    assert registry.agent_trust(CARBERRY, date(2026, 10, 20)) == 0.85
    assert registry.agent("ORCID:0000-0000-0000-0000") is None


def test_levels_are_taken_as_of_a_date() -> None:
    registry = Registry.from_dicts(
        {
            CARBERRY: {
                "name": "Josiah Carberry",
                "kind": "person",
                "can_sign_off": True,
                "trust": [
                    {"value": 0.5, "since": "2025-01-01"},
                    {"value": 0.85, "since": "2026-06-01"},
                ],
            }
        }
    )
    assert registry.agent_trust(CARBERRY, date(2024, 12, 31)) is None
    assert registry.agent_trust(CARBERRY, date(2026, 5, 31)) == 0.5
    assert registry.agent_trust(CARBERRY, date(2026, 6, 1)) == 0.85
    agent = registry.agent(CARBERRY)
    assert agent is not None and agent.can_sign_off and agent.name == "Josiah Carberry"


def test_scalar_level_applies_from_the_start() -> None:
    registry = Registry.from_dicts({"mondo:consortium": {"kind": "organisation", "trust": 0.9}})
    assert registry.agent_trust("mondo:consortium", date(1900, 1, 1)) == 0.9


def test_normalise_orcid() -> None:
    assert normalise_orcid("0000-0002-1825-0097") == "ORCID:0000-0002-1825-0097"
    assert normalise_orcid("https://orcid.org/0000-0002-1825-0097") == "ORCID:0000-0002-1825-0097"
    assert normalise_orcid("ORCID:0000-0002-1825-0097") == "ORCID:0000-0002-1825-0097"
