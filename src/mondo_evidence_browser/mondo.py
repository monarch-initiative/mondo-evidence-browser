"""Which statements are already in Mondo, read from a Mondo release (``mondo.obo``).

This decides the browser's two tabs: evidence for statements already in Mondo, and
for candidate statements not in Mondo yet. Supported predicates:

- synonyms (exact, related, narrow, broad): the term has a synonym with the same text
  and scope. Text is compared after case folding and whitespace collapsing; the label
  counts as an exact synonym.
- ``rdfs:subClassOf``: the term has that ``is_a`` parent.
- mappings (``skos:exactMatch``, ``broadMatch``, ``narrowMatch``, ``closeMatch``,
  ``relatedMatch``): the term has a ``property_value`` with the same predicate and id.
  Id prefixes compare without regard to case (Mondo writes ``icd10cm:``), and OMIM
  phenotypic series match either way they are written (``OMIMPS:105400``,
  ``OMIM:PS105400``).

Any other predicate is reported as not checked (``NOT_CHECKED``) rather than guessed:
add it to :data:`CHECKED_PREDICATES` with a comparison when the release can answer it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

SYNONYM = re.compile(r'^synonym: "((?:[^"\\]|\\.)*)" (EXACT|RELATED|NARROW|BROAD)\b')
SCOPES = {
    "oboInOwl:hasExactSynonym": "EXACT",
    "oboInOwl:hasRelatedSynonym": "RELATED",
    "oboInOwl:hasNarrowSynonym": "NARROW",
    "oboInOwl:hasBroadSynonym": "BROAD",
    # The same predicates under the shorter prefix some sources use.
    "oio:hasExactSynonym": "EXACT",
    "oio:hasRelatedSynonym": "RELATED",
    "oio:hasNarrowSynonym": "NARROW",
    "oio:hasBroadSynonym": "BROAD",
}


MAPPINGS = frozenset(
    [
        "skos:exactMatch",
        "skos:broadMatch",
        "skos:narrowMatch",
        "skos:closeMatch",
        "skos:relatedMatch",
    ]
)
MAPPING = re.compile(r"^property_value: (skos:\w+Match) (\S+)")

CHECKED_PREDICATES = frozenset([*SCOPES, "rdfs:subClassOf", *MAPPINGS])
"""Predicates :meth:`MondoRelease.membership` can check against a release."""


def normalise_text(text: str) -> str:
    """Case-fold and collapse whitespace, for comparing synonym text.

    >>> normalise_text("Hyper  Argininemia")
    'hyper argininemia'
    """
    return " ".join(text.split()).casefold()


def mapping_id(curie: str) -> str:
    """A mapped id as Mondo and the sources may each write it, in one form.

    >>> mapping_id("ICD10CM:E72.21"), mapping_id("OMIM:PS105400")
    ('icd10cm:E72.21', 'omimps:105400')
    """
    prefix, _, local = curie.partition(":")
    prefix = prefix.casefold()
    if prefix == "omim" and local.upper().startswith("PS"):
        prefix, local = "omimps", local[2:]
    return f"{prefix}:{local}"


@dataclass
class MondoTerm:
    """What the browser needs to know about one Mondo term."""

    id: str
    name: str | None = None
    synonyms: set[tuple[str, str]] = field(default_factory=set)
    """(normalised text, scope) pairs."""
    parents: set[str] = field(default_factory=set)
    mappings: set[tuple[str, str]] = field(default_factory=set)
    """(predicate, :func:`mapping_id`) pairs from ``property_value: skos:…Match`` lines."""
    obsolete: bool = False


@dataclass
class MondoRelease:
    """The terms of one Mondo release."""

    version: str | None
    terms: dict[str, MondoTerm]

    @classmethod
    def from_obo(cls, path: Path) -> MondoRelease:
        """Parse the term stanzas of an OBO file."""
        version: str | None = None
        terms: dict[str, MondoTerm] = {}
        term: MondoTerm | None = None
        in_term = False
        with open(path, encoding="utf-8") as f:
            for raw in f:
                line = raw.rstrip("\n")
                if line.startswith("["):
                    in_term = line == "[Term]"
                    term = None
                    continue
                if not in_term:
                    if version is None and line.startswith("data-version: "):
                        version = line.removeprefix("data-version: ").strip()
                    continue
                if line.startswith("id: "):
                    term = terms.setdefault(line[4:].strip(), MondoTerm(id=line[4:].strip()))
                elif term is None:
                    continue
                elif line.startswith("name: "):
                    term.name = line[6:].strip()
                elif line.startswith("synonym: "):
                    match = SYNONYM.match(line)
                    if match:
                        text = match.group(1).replace('\\"', '"')
                        term.synonyms.add((normalise_text(text), match.group(2)))
                elif line.startswith("property_value: skos:"):
                    found = MAPPING.match(line)
                    if found and found.group(1) in MAPPINGS:
                        term.mappings.add((found.group(1), mapping_id(found.group(2))))
                elif line.startswith("is_a: "):
                    term.parents.add(line[6:].split()[0])
                elif line == "is_obsolete: true":
                    term.obsolete = True
        return cls(version=version, terms=terms)

    def contains(self, subject: str, predicate: str, obj: str) -> bool:
        """Whether the release asserts this statement."""
        term = self.terms.get(subject)
        if term is None:
            return False
        scope = SCOPES.get(predicate)
        if scope is not None:
            text = normalise_text(obj)
            if scope == "EXACT" and term.name and normalise_text(term.name) == text:
                return True
            return (text, scope) in term.synonyms
        if predicate == "rdfs:subClassOf":
            return obj in term.parents
        if predicate in MAPPINGS:
            return (predicate, mapping_id(obj)) in term.mappings
        return False

    def label(self, term_id: str) -> str | None:
        """The term's name in this release, or None for an id it does not have.

        >>> MondoRelease(None, {"MONDO:1": MondoTerm("MONDO:1", "a disease")}).label("MONDO:1")
        'a disease'
        """
        term = self.terms.get(term_id)
        return term.name if term else None

    def membership(self, subject: str, predicate: str, obj: str) -> str:
        """IN_MONDO, CANDIDATE, or NOT_CHECKED when the release cannot answer it.

        >>> MondoRelease(version=None, terms={}).membership("MONDO:1", "RO:0004003", "x")
        'NOT_CHECKED'
        """
        if predicate not in CHECKED_PREDICATES:
            return "NOT_CHECKED"
        return "IN_MONDO" if self.contains(subject, predicate, obj) else "CANDIDATE"
