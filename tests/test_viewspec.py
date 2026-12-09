"""The view spec is derived from the browser schema's annotations, nothing else."""

from pathlib import Path
from typing import Any

import pytest
import yaml

from mondo_evidence_browser.viewspec import SCHEMA_PATH, SpecError, build_view_spec


@pytest.fixture(scope="module")
def spec() -> dict[str, Any]:
    return build_view_spec(SCHEMA_PATH)


def test_schema_identity(spec: dict[str, Any]) -> None:
    assert spec["schema"]["name"] == "mondo_evidence_browser"
    assert spec["schema"]["version"] == "0.1.0"
    assert spec["root"] == "BrowserRecord"
    assert spec["key"] == "id"
    assert spec["title_template"].startswith("{subject_label}")


def test_tabs_come_from_the_tab_enum(spec: dict[str, Any]) -> None:
    """One tab per claim type (#35); the list shows only the tabs that have records."""
    assert spec["tabs"]["slot"] == "claim_type"
    tabs = {t["value"]: t["title"] for t in spec["tabs"]["values"]}
    assert (tabs["C003"], tabs["C004"], tabs["C006"]) == (
        "Synonym",
        "Subclass placement",
        "Mapping",
    )


def test_columns_follow_annotation_order(spec: dict[str, Any]) -> None:
    columns = [(c["name"], c["title"]) for c in spec["columns"]]
    assert columns == [
        ("inclusion_score__value", "Score"),
        ("statement__subject", "Mondo term"),
        ("subject_label", "Mondo label"),
        ("statement__predicate__label", "Predicate"),
        ("object_label", "Value"),
        ("mondo_membership", "In Mondo?"),
        ("sources", "Sources"),
        ("review_status", "Review status"),
    ]


def test_column_properties(spec: dict[str, Any]) -> None:
    by_name = {c["name"]: c for c in spec["columns"]}
    score = by_name["inclusion_score__value"]
    assert (score["kind"], score["format"], score["sortable"]) == ("number", "score", True)
    assert score["path"] == ["inclusion_score", "value"]
    predicate = by_name["statement__predicate__label"]
    assert predicate["path"] == ["statement", "predicate", "label"]
    assert predicate["filter"] and not predicate["sortable"]
    status = by_name["review_status"]
    assert status["kind"] == "enum" and status["enum"] == "ReviewStatus"
    assert by_name["sources"]["multivalued"] and by_name["sources"]["kind"] == "string"
    assert by_name["statement__subject"]["format"] == "curie"
    assert {c["name"] for c in spec["columns"] if c["search"]} == {
        "statement__subject",
        "subject_label",
        "object_label",
    }


def test_preview_items_follow_annotation_order(spec: dict[str, Any]) -> None:
    preview = spec["preview"]
    assert [(p["name"], p["title"]) for p in preview] == [
        ("statement__has_evidence_lines", "Evidence lines"),
    ]
    lines = preview[0]
    assert lines["path"] == ["statement", "has_evidence_lines"]  # through the overlay
    assert lines["kind"] == "class" and lines["multivalued"]


def test_the_score_maths_stays_on_the_record_page(spec: dict[str, Any]) -> None:
    """Curators found the score components too much in the list's expanded rows (#18)."""
    assert "inclusion_score__components" not in [p["name"] for p in spec["preview"]]
    assert spec["roles"]["components"] == ["inclusion_score", "components"]


def test_score_explainer_and_descriptive_component_titles(spec: dict[str, Any]) -> None:
    assert spec["explain"] == "InclusionScore"
    assert "tanh" in spec["classes"]["InclusionScore"]["description"]
    slots = {s["name"]: s for s in spec["classes"]["ScoreComponent"]["slots"]}
    assert slots["direction"]["title"] == "Direction (d)"
    assert slots["strength"]["title"] == "Strength (s)"
    assert slots["source_prior"]["title"] == "Source prior (q)"
    assert slots["confidence"]["title"] == "Confidence (c)"
    assert slots["weight"]["title"] == "Weight (w)"
    assert all(s["description"] for s in slots.values()), "every component is explained"


def test_default_sort(spec: dict[str, Any]) -> None:
    assert spec["default_sort"] == {"column": "inclusion_score__value", "direction": "desc"}


def test_classes_cover_polymorphic_evidence_items(spec: dict[str, Any]) -> None:
    # Evidence items: a source's own claim, the record it is on, a computed score.
    claim = spec["classes"]["SynonymStatement"]
    names = [s["name"] for s in claim["slots"]]
    assert "reported_in" in names and "resolution_chains" in names
    assert "InformationEntity" in claim["ancestors"]
    assert "InformationEntity" in spec["classes"]["ExternalRecord"]["ancestors"]
    assert "InformationEntity" in spec["classes"]["ComputationalScore"]["ancestors"]
    components = {s["name"]: s for s in spec["classes"]["InclusionScore"]["slots"]}["components"]
    assert components["kind"] == "class" and components["class"] == "ScoreComponent"
    assert components["multivalued"] and components["layout"] == "table"
    record = {s["name"]: s for s in spec["classes"]["BrowserRecord"]["slots"]}
    # The statement keeps mondo-ai's class (its `type` must match); an overlay shows it.
    assert record["statement"]["class"] == "SieveStatement"
    assert spec["overlays"]["SieveStatement"] == "BrowserStatement"


def test_form_comes_from_the_form_class(spec: dict[str, Any]) -> None:
    form = spec["form"]
    assert form["class"] == "SignOff"
    fields = {f["name"]: f for f in form["fields"]}
    # Perspective comes from the reviewer's profile now (#65).
    assert list(fields) == ["outcome", "rationale", "guideline"]
    outcome = fields["outcome"]
    assert outcome["required"] and outcome["widget"] == "radio"
    assert [o["value"] for o in outcome["options"]] == [
        "accepted",
        "rejected",
        "controversial",
        "deferred",
    ]
    assert fields["rationale"]["widget"] == "textarea"
    assert fields["guideline"]["widget"] == "text" and not fields["guideline"]["required"]


def test_history_class(spec: dict[str, Any]) -> None:
    assert spec["history"] == "Decision"


def test_the_history_section_is_titled_from_the_schema(spec: dict[str, Any]) -> None:
    """browser_history can name the section; curators read sign-offs as reviews."""
    assert spec["history_title"] == "Review history"
    decision = spec["classes"]["Decision"]
    assert "SignOff" in decision["ancestors"]
    names = [s["name"] for s in decision["slots"]]
    assert {"outcome", "rationale", "curator", "packet_version", "score"} <= set(names)


def test_enums_are_exported(spec: dict[str, Any]) -> None:
    titles = {v["value"]: v["title"] for v in spec["enums"]["ReviewStatus"]}
    assert titles["stale"] == "Signed off on an older version"


# --- schema errors fail loudly -------------------------------------------------


def _schema_copy(tmp_path: Path) -> Path:
    """A copy of the schema directory, so tests can edit browser.yaml."""
    import shutil

    target = tmp_path / "schema"
    shutil.copytree(SCHEMA_PATH.parent, target)
    return target / "browser.yaml"


def _edit(path: Path, edit) -> Path:  # type: ignore[no-untyped-def]
    data = yaml.safe_load(path.read_text())
    edit(data)
    path.write_text(yaml.safe_dump(data, sort_keys=False))
    return path


def test_misspelled_annotation_is_an_error(tmp_path: Path) -> None:
    path = _edit(
        _schema_copy(tmp_path),
        lambda d: d["classes"]["BrowserStatement"]["slot_usage"]["subject"]["annotations"].update(
            {"browser_sortabel": True}
        ),
    )
    with pytest.raises(SpecError, match="browser_sortabel"):
        build_view_spec(path)


def test_class_valued_column_needs_a_field(tmp_path: Path) -> None:
    path = _edit(
        _schema_copy(tmp_path),
        lambda d: d["classes"]["BrowserStatement"]["slot_usage"]["predicate"]["annotations"].pop(
            "browser_field"
        ),
    )
    with pytest.raises(SpecError, match="browser_field"):
        build_view_spec(path)


def test_tab_slot_must_be_an_enum(tmp_path: Path) -> None:
    def edit(d: dict[str, Any]) -> None:
        d["classes"]["BrowserRecord"]["attributes"]["claim_type"]["range"] = "string"

    with pytest.raises(SpecError, match="enum"):
        build_view_spec(_edit(_schema_copy(tmp_path), edit))


def test_only_one_default_sort(tmp_path: Path) -> None:
    def edit(d: dict[str, Any]) -> None:
        d["classes"]["BrowserRecord"]["attributes"]["subject_label"]["annotations"][
            "browser_default_sort"
        ] = "asc"

    with pytest.raises(SpecError, match="default sort"):
        build_view_spec(_edit(_schema_copy(tmp_path), edit))


def test_status_column_is_marked_in_the_schema(spec: dict[str, Any]) -> None:
    """The column the list updates live from recent sign-offs (browser_status)."""
    assert spec["status"] == "review_status"
    assert spec["status"] in [c["name"] for c in spec["columns"]]


def test_classes_carry_their_title_template(spec: dict[str, Any]) -> None:
    """A history entry is headed from its class's browser_title, like a record."""
    assert spec["classes"]["Decision"]["title_template"] == (
        "Signed off by {curator.name} on {decided_at}"
    )
    assert spec["classes"]["SignOff"]["title_template"] is None


def test_overlay_classes_add_display_hints_to_imported_classes(spec: dict[str, Any]) -> None:
    """The evidence classes come from mondo-ai unedited; overlays say how to show them."""
    assert spec["overlays"]["SieveEvidenceLine"] == "EvidenceLineView"
    for claim, view in [
        ("SynonymStatement", "SourceSynonymView"),
        ("MappingStatement", "SourceMappingView"),
        ("SubclassStatement", "SourceSubclassView"),
    ]:
        assert spec["overlays"][claim] == view
        item = spec["classes"][view]
        assert item["renderer"] == "mapping"
        slots = {s["name"]: s for s in item["slots"]}
        assert slots["resource"]["role"] == "source_id"
        assert slots["subject"]["role"] == "source_term"
        assert slots["object"]["role"] == "source_assertion"
        # Nico: every data element shows somewhere; the id and type in "Full evidence".
        assert slots["id"]["layout"] is None and slots["type"]["layout"] is None


def test_the_record_page_is_laid_out_from_the_schema(spec: dict[str, Any]) -> None:
    root = {s["name"]: s for s in spec["classes"][spec["root"]]["slots"]}
    statement = {s["name"]: s for s in spec["classes"]["BrowserStatement"]["slots"]}
    assert statement["has_evidence_lines"]["section"] == "Supported by"  # #6
    assert statement["has_evidence_lines"]["section_title"] == "{statement} is supported by"
    assert root["reference_snapshot"]["collapsed"] == "Sources, releases and rules"
    assert root["inclusion_score"]["collapsed"] == "How the score was computed"
    assert root["record_version"]["collapsed"] == "Record details"
    assert root["statement"]["layout"] == "hidden"  # it is the heading
    assert (
        statement["id"]["collapsed"] == statement["statement_text"]["collapsed"] == "Record details"
    )
    assert spec["lede"] == ["inclusion_score", "summary"]
    assert spec["roles"]["term"] == ["statement", "subject"]
    assert spec["roles"]["term_label"] == ["subject_label"]
    assert spec["title_template"].startswith("{subject_label} ({statement.subject})")


def test_source_ids_are_shown_by_name(spec: dict[str, Any]) -> None:
    sources = next(c for c in spec["columns"] if c["name"] == "sources")
    assert sources["labels"] == "resources"


def test_one_overlay_per_class(tmp_path: Path) -> None:
    path = _edit(
        _schema_copy(tmp_path),
        lambda d: d["classes"].update(
            {
                "SecondLineView": {
                    "is_a": "SieveEvidenceLine",
                    "annotations": {"browser_overlay": True},
                }
            }
        ),
    )
    with pytest.raises(SpecError, match="SieveEvidenceLine"):
        build_view_spec(path)


def test_quick_sign_off_outcomes_come_from_the_schema(spec: dict[str, Any]) -> None:
    """Which outcomes get one-click buttons in the table (browser_quick on the form field)."""
    outcome = next(f for f in spec["form"]["fields"] if f["name"] == "outcome")
    assert outcome["quick"] == ["accepted", "rejected"]


def test_outcomes_say_what_agreeing_means(spec: dict[str, Any]) -> None:
    """Agree and Disagree are spelled out from the statement (browser_meaning, #15)."""
    outcome = next(f for f in spec["form"]["fields"] if f["name"] == "outcome")
    options = {o["value"]: o for o in outcome["options"]}
    assert options["accepted"]["title"] == "Agree"
    assert options["rejected"]["title"] == "Disagree"
    assert options["accepted"]["meaning"] == (
        "I agree that {subject_label} ({statement.subject}) "
        "{statement.predicate.label} “{object_label}”"
    )
    assert options["rejected"]["meaning"].startswith("I disagree that ")
    assert options["deferred"]["meaning"] is None


def test_a_meaning_may_only_use_table_columns(tmp_path: Path) -> None:
    """The list fills the meaning from a row, so every path in it must be a column."""
    path = _edit(
        _schema_copy(tmp_path),
        lambda d: (
            d["enums"]["Outcome"]["permissible_values"]["accepted"]
            .setdefault("annotations", {})
            .update({"browser_meaning": "I agree with {statement.statement_text}"})
        ),
    )
    with pytest.raises(SpecError, match="statement.statement_text"):
        build_view_spec(path)


def test_quick_outcomes_must_be_options_of_the_field(tmp_path: Path) -> None:
    path = _edit(
        _schema_copy(tmp_path),
        lambda d: d["classes"]["SignOff"]["attributes"]["outcome"]["annotations"].update(
            {"browser_quick": "accepted approved"}
        ),
    )
    with pytest.raises(SpecError, match="approved"):
        build_view_spec(path)


def test_the_score_visuals_find_their_values_by_role(spec: dict[str, Any]) -> None:
    """The gauge, the contribution chart and the evidence map read slots by browser_role."""
    assert spec["classes"]["InclusionScore"]["renderer"] == "score"
    assert spec["roles"]["score"] == ["inclusion_score", "value"]
    assert spec["roles"]["band"] == ["inclusion_score", "band"]
    assert spec["roles"]["components"] == ["inclusion_score", "components"]
    assert spec["roles"]["evidence"] == ["statement", "has_evidence_lines"]

    def roles(cls: str) -> dict[str, str]:
        return {s["role"]: s["name"] for s in spec["classes"][cls]["slots"] if s.get("role")}

    assert roles("InclusionScore") == {
        "lede": "summary",
        "score": "value",
        "band": "band",
        "prior": "claim_prior",
        "scaling": "scaling",
        "log_odds": "log_odds",
        "components": "components",
        "rule": "rule_id",
        "rule_version": "rule_version",
    }
    assert roles("ScoreComponent") == {
        "line": "line_id",
        "kind": "kind",
        "source": "source",
        "direction": "direction",
        "weight": "weight",
        "cluster": "cluster",
        "counted": "counted",
        "reason": "reason",
    }


def test_the_statement_text_is_the_headings_fallback(spec: dict[str, Any]) -> None:
    """When the title template cannot be filled, the packet's own sentence heads the page."""
    assert spec["roles"]["statement_text"] == ["statement", "statement_text"]


def test_the_sign_off_note_finds_the_version_and_rule_by_role(spec: dict[str, Any]) -> None:
    """The note above the sign-off button and the sign-off request read slots by role."""
    assert spec["roles"]["version"] == ["record_version"]
    assert spec["roles"]["rule"] == ["inclusion_score", "rule_id"]
    assert spec["roles"]["rule_version"] == ["inclusion_score", "rule_version"]


def test_the_front_end_names_no_record_slot() -> None:
    """No per-field UI code: the front end reads record slots by role, never by name.

    Names shared with a role (statement_text) or the build's meta (rule_id) are left out.
    """
    assets = SCHEMA_PATH.parent.parent / "frontend" / "assets"
    names = [
        "record_version",
        "inclusion_score",
        "has_evidence_lines",
        "subject_label",
        "source_subject",
    ]
    for script in sorted(assets.glob("*.js")):
        text = script.read_text()
        assert [n for n in names if n in text] == [], script.name


def test_the_history_says_where_a_reviewers_name_is() -> None:
    spec = build_view_spec(SCHEMA_PATH)
    assert spec["classes"][spec["history"]]["reviewer_template"] == "{curator.name}"


def test_headings_are_said_in_words_for_each_predicate(spec: dict[str, Any]) -> None:
    """#6: the record heading per predicate, synonym first as in the curators' mockup."""
    titles = spec["title_templates"]
    assert titles["path"] == ["statement", "predicate", "code"]
    assert titles["templates"]["oboInOwl:hasExactSynonym"] == (
        "“{object_label}” is an exact synonym of {subject_label} ({statement.subject})"
    )
    assert "is a subclass of" in titles["templates"]["rdfs:subClassOf"]
    # Predicates without a sentence fall back to the record's own title template.
    assert spec["title_template"].startswith("{subject_label}")


def test_a_heading_may_only_use_paths_records_have(tmp_path: Path) -> None:
    def edit(d: dict[str, Any]) -> None:
        values = d["enums"]["StatementPredicate"]["permissible_values"]
        values["skos:exactMatch"]["annotations"]["browser_title"] = "{statement.nowhere} matches"

    with pytest.raises(SpecError, match="statement.nowhere"):
        build_view_spec(_edit(_schema_copy(tmp_path), edit))


def test_agreeing_and_disagreeing_are_expert_support(spec: dict[str, Any]) -> None:
    """#43: which sign-off options count as evidence, and what that evidence is called."""
    assert spec["classes"]["Decision"]["support_title"] == "Expert knowledge"
    outcome = next(f for f in spec["form"]["fields"] if f["name"] == "outcome")
    support = {o["value"]: o["support"] for o in outcome["options"]}
    assert support == {
        "accepted": "supports",
        "rejected": "disputes",
        "controversial": None,
        "deferred": None,
    }


def test_support_must_say_which_way(tmp_path: Path) -> None:
    def edit(d: dict[str, Any]) -> None:
        d["enums"]["Outcome"]["permissible_values"]["deferred"]["annotations"] = {
            "browser_support": "maybe"
        }

    with pytest.raises(SpecError, match="supports or disputes"):
        build_view_spec(_edit(_schema_copy(tmp_path), edit))


def test_a_support_can_be_agreed_or_disagreed_with_in_parts(spec: dict[str, Any]) -> None:
    """#45 (slide 3): 👍 / 👎 on the mapping and on what the source asserts, per box."""
    vote = spec["vote"]
    assert vote["class"] == "SupportVote"
    fields = {f["name"]: f for f in vote["fields"]}
    assert list(fields) == ["vote", "note"]
    assert fields["vote"]["quick"] == ["agree", "disagree"]
    assert fields["vote"]["required"] and not fields["note"]["required"]
    assert fields["note"]["widget"] == "textarea"
    assert [(a["value"], a["role"]) for a in vote["aspects"]] == [
        ("mapping", "mapping"),
        ("assertion", "source_assertion"),
    ]
    # Each part is put as a statement about the box's terms, to agree or disagree with.
    statements = {a["value"]: a["statement"] for a in vote["aspects"]}
    assert statements["mapping"] == "{source_term} is {a mapping_predicate} for {term}."
    assert "{source_assertion}" in statements["assertion"]
    assert [o["title"] for o in fields["vote"]["options"]] == ["Agree", "Disagree"]
    for view in ("SourceSynonymView", "SourceMappingView", "SourceSubclassView"):
        assert spec["classes"][view]["votes"] == ["mapping", "assertion"]
    assert spec["classes"]["EvidenceLineView"]["votes"] == []


def test_votes_name_aspects_the_vote_form_knows(tmp_path: Path) -> None:
    def edit(d: dict[str, Any]) -> None:
        d["classes"]["SourceSynonymView"]["annotations"]["browser_votes"] = "mapping wording"

    with pytest.raises(SpecError, match="wording"):
        build_view_spec(_edit(_schema_copy(tmp_path), edit))


def test_vote_statements_name_parts_of_the_box(tmp_path: Path) -> None:
    def edit(d: dict[str, Any]) -> None:
        mapping = d["enums"]["SupportAspect"]["permissible_values"]["mapping"]
        mapping["annotations"]["browser_statement"] = "{source_term} is the same as {mondo}."

    with pytest.raises(SpecError, match="mondo"):
        build_view_spec(_edit(_schema_copy(tmp_path), edit))


def test_curators_can_add_a_paper_as_support(spec: dict[str, Any]) -> None:
    """#44 (slide 2): "Add support: PMID", reported in literature, confirmed by a curator."""
    addition = spec["addition"]
    assert addition["class"] == "AddedSupport"
    assert addition["record_class"] == "AddedSupportDecision"
    assert addition["support_title"] == "Reported in literature"
    # What the form is called on the page: the class title, in curators' words.
    assert addition["title"] == "Add a paper (PubMed ID) that supports or disputes this statement"
    fields = {f["name"]: f for f in addition["fields"]}
    assert list(fields) == ["publication", "publication_title", "direction", "note"]
    paper = fields["publication"]
    assert paper["required"] and paper["pattern"] == "^PMID:[1-9][0-9]*$"
    assert paper["lookup"] == "pubmed"  # the page shows the paper's title as it is typed
    assert fields["publication_title"]["widget"] == "hidden"
    assert fields["publication_title"]["role"] == "publication_title"
    direction = fields["direction"]
    assert direction["required"] and direction["widget"] == "radio"
    assert [(o["value"], o["support"]) for o in direction["options"]] == [
        ("supports", "supports"),
        ("disputes", "disputes"),
    ]
    assert fields["note"]["role"] == "rationale"


def test_a_lookup_must_be_one_the_browser_knows(tmp_path: Path) -> None:
    def edit(d: dict[str, Any]) -> None:
        paper = d["classes"]["AddedSupport"]["attributes"]["publication"]
        paper["annotations"]["browser_lookup"] = "scopus"

    with pytest.raises(SpecError, match="scopus"):
        build_view_spec(_edit(_schema_copy(tmp_path), edit))


def test_the_term_page_says_each_statement_without_its_subject(spec: dict[str, Any]) -> None:
    """#24: on a term page every row has the same subject, so each statement reads as
    its predicate and value ("“X” is an exact synonym"), from browser_term_title on
    the predicate's value, with the record's verdict line under it."""
    term = spec["term_page"]
    assert term["path"] == ["statement", "predicate", "code"]
    assert term["templates"]["oboInOwl:hasExactSynonym"] == "“{object_label}” is an exact synonym"
    assert term["templates"]["skos:exactMatch"] == (
        "is an exact match to {object_label} ({statement.object})"
    )
    assert term["lede"] == ["inclusion_score", "summary"]
    # What the index keeps for each row beyond the table's columns: the predicate's code
    # (which template), the paths the templates name, and the verdict line.
    fields = {f["name"]: f["path"] for f in term["fields"]}
    assert fields == {
        "statement__predicate__code": ["statement", "predicate", "code"],
        "object_label": ["object_label"],
        "statement__object": ["statement", "object"],
        "inclusion_score__summary": ["inclusion_score", "summary"],
        "subject_label": ["subject_label"],  # the term's label, for the heading
    }
    # Columns the page leaves out: the term's own, and what the sentence says.
    assert set(term["covered"]) == {
        "statement__subject",
        "subject_label",
        "statement__predicate__label",
        "object_label",
    }


def test_term_titles_name_what_records_have(tmp_path: Path) -> None:
    def edit(d: dict[str, Any]) -> None:
        exact = d["enums"]["StatementPredicate"]["permissible_values"]["oboInOwl:hasExactSynonym"]
        exact["annotations"]["browser_term_title"] = "“{object_text}” is an exact synonym"

    with pytest.raises(SpecError, match="object_text"):
        build_view_spec(_edit(_schema_copy(tmp_path), edit))


# --- names per tab (#36) ---------------------------------------------------------


def test_a_column_can_be_named_for_each_tab() -> None:
    """On the Synonyms tab "Value" is the synonym; on Mappings, the mapped term (#36)."""
    spec = build_view_spec()
    columns = {c["name"]: c for c in spec["columns"]}
    assert columns["object_label"]["tab_titles"] == {
        "C003": "Synonym",
        "C004": "Parent term",
        "C006": "Mapped term",
    }
    assert columns["statement__predicate__label"]["tab_titles"]["C003"] == "Synonym type"
    # Elsewhere (a tab without its own name, the record page) the slot's title stands.
    assert columns["object_label"]["title"] == "Value"
    assert columns["review_status"]["tab_titles"] == {}


def test_a_column_is_named_only_for_tabs_there_are(tmp_path: Path) -> None:
    def edit(d: dict[str, Any]) -> None:
        d["classes"]["BrowserRecord"]["attributes"]["object_label"]["annotations"][
            "browser_tab_titles"
        ] = "C003: Synonym; C999: Nothing"

    with pytest.raises(SpecError, match="C999"):
        build_view_spec(_edit(_schema_copy(tmp_path), edit))


def test_reviewers_describe_themselves_in_a_profile(spec: dict[str, Any]) -> None:
    """#65: a reviewer's profile, linked to their ORCID: their perspective from a list and
    their specialties as Mondo terms. Decisions record it, so the sign-off form no longer
    asks for a perspective."""
    profile = spec["profile"]
    assert profile["class"] == "ReviewerProfile"
    assert profile["record_class"] == "ReviewerProfileRecord"
    assert profile["title"] == "Your reviewer profile"
    fields = {f["name"]: f for f in profile["fields"]}
    assert list(fields) == ["perspective", "specialties"]
    perspective = fields["perspective"]
    assert perspective["required"] and perspective["widget"] == "radio"
    assert [o["value"] for o in perspective["options"]] == [
        "clinician",
        "researcher",
        "ontology_curator",
        "patient_advocate",
        "other",
    ]
    specialties = fields["specialties"]
    assert not specialties["required"] and specialties["multivalued"]
    assert specialties["lookup"] == "mondo_terms"  # picked from the Mondo release
    assert specialties["pattern"] == "^MONDO:[0-9]{7}$"
    assert "perspective" not in [f["name"] for f in spec["form"]["fields"]]
