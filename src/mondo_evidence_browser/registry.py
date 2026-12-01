"""The agent registry: who may sign off, with their role and trust (D-049, D-052).

Trust levels are dated: a value applies from its ``since`` date, so a later re-rating
does not change a sign-off given earlier. (Resources and their quality ratings travel
in each SIEVE packet's reference snapshot, not here.)
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import yaml

ORCID_PATTERN = re.compile(r"(\d{4}-\d{4}-\d{4}-\d{3}[\dX])")


def normalise_orcid(value: str) -> str:
    """Return an ORCID as ``ORCID:0000-0000-0000-0000``.

    >>> normalise_orcid("https://orcid.org/0000-0002-1825-0097")
    'ORCID:0000-0002-1825-0097'
    """
    match = ORCID_PATTERN.search(value)
    if match is None:
        raise ValueError(f"not an ORCID: {value!r}")
    return f"ORCID:{match.group(1)}"


@dataclass(frozen=True)
class DatedLevel:
    """A level (quality or trust) that applies from ``since`` onwards."""

    value: float
    since: date


def _levels(spec: Any) -> tuple[DatedLevel, ...]:
    """Parse ``0.4`` or ``[{value: 0.4, since: 2026-01-01}, ...]``.

    >>> _levels(0.4)
    (DatedLevel(value=0.4, since=datetime.date(1, 1, 1)),)
    """
    if spec is None:
        return ()
    if isinstance(spec, int | float):
        return (DatedLevel(float(spec), date.min),)
    levels = [
        DatedLevel(
            float(entry["value"]),
            entry["since"]
            if isinstance(entry["since"], date)
            else date.fromisoformat(str(entry["since"])),
        )
        for entry in spec
    ]
    return tuple(sorted(levels, key=lambda level: level.since))


def level_as_of(levels: tuple[DatedLevel, ...], when: date) -> float | None:
    """Return the level in force on ``when``, or None before the first one.

    >>> lv = _levels([{"value": 0.5, "since": "2025-01-01"}, {"value": 0.9, "since": "2026-01-01"}])
    >>> level_as_of(lv, date(2025, 6, 1)), level_as_of(lv, date(2026, 6, 1))
    (0.5, 0.9)
    """
    current: float | None = None
    for level in levels:
        if level.since <= when:
            current = level.value
    return current


@dataclass(frozen=True)
class Agent:
    """A person (ORCID) or organisation whose judgement can count as evidence."""

    id: str
    name: str
    kind: str
    role: str | None
    trust: tuple[DatedLevel, ...]
    can_sign_off: bool


class Registry:
    """Lookup of agents, see ``config/agents.yaml``."""

    def __init__(self, agents: Mapping[str, Agent]) -> None:
        """Index the agents by id."""
        self.agents = dict(agents)

    @classmethod
    def from_dicts(cls, agents: Mapping[str, Mapping[str, Any]]) -> Registry:
        """Build a registry from parsed YAML."""
        return cls(
            {
                aid: Agent(
                    id=aid,
                    name=spec.get("name", aid),
                    kind=spec.get("kind", "person"),
                    role=spec.get("role"),
                    trust=_levels(spec.get("trust")),
                    can_sign_off=bool(spec.get("can_sign_off", False)),
                )
                for aid, spec in agents.items()
            }
        )

    @classmethod
    def from_dir(cls, config_dir: Path) -> Registry:
        """Load ``agents.yaml`` from a config directory."""
        agents = yaml.safe_load((config_dir / "agents.yaml").read_text())
        return cls.from_dicts(agents["agents"])

    def agent(self, agent_id: str) -> Agent | None:
        """The registered agent with this id, if any."""
        return self.agents.get(agent_id)

    def agent_trust(self, agent_id: str, when: date) -> float | None:
        """Trust of an agent on a date, or None if unregistered / not yet rated."""
        agent = self.agents.get(agent_id)
        return level_as_of(agent.trust, when) if agent else None
