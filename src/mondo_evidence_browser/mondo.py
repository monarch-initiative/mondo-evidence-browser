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

The release also says which of a term's synonyms no IN_MONDO record backs
(:meth:`MondoRelease.unbacked_synonyms`, #23), with their text as Mondo writes it.

Any other predicate is reported as not checked (``NOT_CHECKED``) rather than guessed:
add it to :data:`CHECKED_PREDICATES` with a comparison when the release can answer it.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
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

SCOPE_PREDICATES = {
    "EXACT": "oboInOwl:hasExactSynonym",
    "RELATED": "oboInOwl:hasRelatedSynonym",
    "NARROW": "oboInOwl:hasNarrowSynonym",
    "BROAD": "oboInOwl:hasBroadSynonym",
}
"""Each synonym scope's predicate, as the packets write it."""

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
    synonym_text: dict[tuple[str, str], str] = field(default_factory=dict)
    """Each synonym's text as Mondo writes it, by its (normalised text, scope) pair."""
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
                        key = (normalise_text(text), match.group(2))
                        term.synonyms.add(key)
                        term.synonym_text.setdefault(key, text)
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

    def unbacked_synonyms(
        self, backed: set[tuple[str, str, str]]
    ) -> Iterator[tuple[str, str, str]]:
        """Each term's synonyms that no evidence record backs (#23): ``(term, scope,
        text as Mondo writes it)``, in release order.

        ``backed`` holds ``(term, normalised text, scope)`` for every IN_MONDO synonym
        record, so a synonym counts as backed exactly when :meth:`contains` would find
        the record's statement: same text after normalising, same scope. The label is
        the term's name, not a synonym to back; obsolete terms are left out.

        >>> term = MondoTerm("MONDO:1", "a disease")
        >>> for text, scope in [("a disease", "EXACT"), ("Other", "EXACT"), ("Other", "BROAD")]:
        ...     term.synonyms.add((normalise_text(text), scope))
        ...     term.synonym_text[(normalise_text(text), scope)] = text
        >>> release = MondoRelease(None, {"MONDO:1": term})
        >>> sorted(release.unbacked_synonyms({("MONDO:1", "other", "EXACT")}))
        [('MONDO:1', 'BROAD', 'Other')]
        """
        for term in self.terms.values():
            if term.obsolete:
                continue
            name = normalise_text(term.name) if term.name else None
            for key, text in term.synonym_text.items():
                normalised, scope = key
                if scope == "EXACT" and normalised == name:
                    continue
                if (term.id, normalised, scope) not in backed:
                    yield term.id, scope, text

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
