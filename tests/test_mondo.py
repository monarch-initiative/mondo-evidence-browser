"""Mondo membership: is a statement already asserted in the Mondo release?

``tests/fixtures/mondo_subset.obo`` holds the real stanzas, from Mondo release
2026-10-06, of every term the packet fixture is about, plus one synonym line marked as
added for tests: "Charcot disease" also as a RELATED synonym of MONDO:0004976, so one
text is there under two scopes (#23).
"""

from pathlib import Path

import pytest

from mondo_evidence_browser.mondo import MondoRelease, normalise_text

FIXTURE = Path(__file__).parent / "fixtures" / "mondo_subset.obo"
EXACT = "oio:hasExactSynonym"


@pytest.fixture(scope="module")
def mondo() -> MondoRelease:
    return MondoRelease.from_obo(FIXTURE)


def test_release_metadata(mondo: MondoRelease) -> None:
    assert mondo.version == "releases/2026-10-06"
    assert len(mondo.terms) == 21  # with one obsolete term (#65)
    assert [t.id for t in mondo.terms.values() if t.obsolete] == ["MONDO:0000000"]
    term = mondo.terms["MONDO:0008814"]
    assert term.name == "arginase deficiency"
    assert ("hyperargininemia", "EXACT") in term.synonyms
    assert "MONDO:0800153" in term.parents


def test_synonym_with_same_text_and_scope_is_in_mondo(mondo: MondoRelease) -> None:
    assert mondo.contains("MONDO:0008814", EXACT, "hyperargininemia")
    # Case and spacing differences do not make a new synonym.
    assert mondo.contains("MONDO:0008814", EXACT, "Arginase  Deficiency")


def test_different_scope_or_text_is_a_candidate(mondo: MondoRelease) -> None:
    assert not mondo.contains("MONDO:0008814", "oio:hasRelatedSynonym", "hyperargininemia")
    assert not mondo.contains("MONDO:0008814", EXACT, "Arginase 1 deficiency")
    assert not mondo.contains("MONDO:9999999", EXACT, "anything")


def test_label_counts_as_an_exact_synonym(mondo: MondoRelease) -> None:
    name = mondo.terms["MONDO:0008814"].name
    assert name is not None
    assert mondo.contains("MONDO:0008814", EXACT, name)
    assert not mondo.contains("MONDO:0008814", "oio:hasNarrowSynonym", name)


def test_subclass_statements(mondo: MondoRelease) -> None:
    assert mondo.contains("MONDO:0008814", "rdfs:subClassOf", "MONDO:0800153")
    assert not mondo.contains("MONDO:0008814", "rdfs:subClassOf", "MONDO:0000001")


def test_normalise_text() -> None:
    assert normalise_text("  Arginase   Deficiency ") == "arginase deficiency"


def test_membership_says_when_it_could_not_check(mondo: MondoRelease) -> None:
    assert mondo.membership("MONDO:0008814", EXACT, "hyperargininemia") == "IN_MONDO"
    assert mondo.membership("MONDO:0008814", EXACT, "Arginase 1 deficiency") == "CANDIDATE"
    # A claim type the release comparison does not cover is not guessed at.
    assert mondo.membership("MONDO:0008814", "RO:0004003", "HGNC:663") == "NOT_CHECKED"
    assert mondo.membership("MONDO:0008814", "IAO:0000115", "a definition") == "NOT_CHECKED"


@pytest.mark.parametrize(
    ("subject", "predicate", "obj", "membership"),
    [
        ("MONDO:0008814", "skos:exactMatch", "OMIM:207800", "IN_MONDO"),
        ("MONDO:0008814", "skos:exactMatch", "Orphanet:90", "IN_MONDO"),
        # Mondo writes the prefix in lower case: icd10cm:E72.21.
        ("MONDO:0008814", "skos:exactMatch", "ICD10CM:E72.21", "IN_MONDO"),
        # A mapping Mondo has under another predicate is not this statement.
        ("MONDO:0008814", "skos:broadMatch", "OMIM:207800", "CANDIDATE"),
        ("MONDO:0008814", "skos:exactMatch", "OMIM:999999", "CANDIDATE"),
        # Mondo writes OMIM phenotypic series as OMIMPS:; this release has none for MONDO:0004976.
        ("MONDO:0004976", "skos:exactMatch", "OMIM:PS105400", "CANDIDATE"),
    ],
)
def test_mappings_are_checked_against_mondos_own(
    mondo: MondoRelease, subject: str, predicate: str, obj: str, membership: str
) -> None:
    assert mondo.membership(subject, predicate, obj) == membership


def test_omim_phenotypic_series_match_either_way() -> None:
    from mondo_evidence_browser.mondo import mapping_id

    assert mapping_id("OMIM:PS105400") == mapping_id("OMIMPS:105400") == "omimps:105400"
    assert mapping_id("icd10cm:E72.21") == mapping_id("ICD10CM:E72.21")


def test_a_synonym_keeps_its_text_as_mondo_writes_it(mondo: MondoRelease) -> None:
    """#23: the term page lists Mondo's own synonyms, so the release keeps their text."""
    term = mondo.terms["MONDO:0008814"]
    assert term.synonym_text[("arginase-1 deficiency", "EXACT")] == "Arginase-1 Deficiency"


def test_synonyms_no_record_backs(mondo: MondoRelease) -> None:
    """#23: a term's synonyms that no IN_MONDO record has, compared as membership is
    (text after case folding and whitespace, and scope). The label is the term's name,
    not a synonym to back."""
    backed = {
        ("MONDO:0008814", "hyperargininemia", "EXACT"),
        ("MONDO:0008814", "argininemia", "EXACT"),
        ("MONDO:0004976", "charcot disease", "EXACT"),  # not its RELATED twin
        ("MONDO:0004976", "als", "EXACT"),
        ("MONDO:0004976", "lou gehrig disease", "EXACT"),
    }
    found = sorted(mondo.unbacked_synonyms(backed))
    assert ("MONDO:0008814", "EXACT", "Arginase-1 Deficiency") in found
    assert ("MONDO:0004976", "RELATED", "Charcot disease") in found
    assert ("MONDO:0004976", "EXACT", "Charcot disease") not in found
    assert not [f for f in found if f[0] == "MONDO:0008814" and f[2] == "hyperargininemia"]
    # Not the label, which Mondo also lists as an exact synonym.
    assert ("MONDO:0008814", "EXACT", "arginase deficiency") not in found
    # A term no record is about has all its synonyms listed.
    mitral = [f for f in found if f[0] == "MONDO:0004910"]
    assert ("MONDO:0004910", "EXACT", "floppy mitral valve") in mitral
