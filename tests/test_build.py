"""The build: packets + Mondo release + decision log -> index + static site."""

import json
import re
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from mondo_evidence_browser.build import BuildConfig, build
from mondo_evidence_browser.decisions import DecisionLog
from mondo_evidence_browser.index import EvidenceIndex
from mondo_evidence_browser.model import packet_version
from mondo_evidence_browser.mondo import MondoRelease
from mondo_evidence_browser.viewspec import build_view_spec

FIXTURES = Path(__file__).parent / "fixtures"
CONFIG = Path(__file__).parent.parent / "config"
PACKET = "mondoai:pkt/7e6679db8d3d"


def config(tmp_path: Path, **overrides: Any) -> BuildConfig:
    values: dict[str, Any] = {
        "store_dir": FIXTURES,
        "mondo_obo": FIXTURES / "mondo_subset.obo",
        "config_dir": CONFIG,
        "index_path": tmp_path / "var" / "evidence.db",
        "site_dir": tmp_path / "site",
        "decisions_path": tmp_path / "decisions.jsonl",
        "as_of": date(2026, 10, 20),
    }
    values.update(overrides)
    return BuildConfig(**values)


def test_build_writes_a_complete_static_site(tmp_path: Path) -> None:
    report = build(config(tmp_path))
    assert report.records == 24 and report.skipped == 0
    assert sum(report.tab_counts.values()) == 24
    site = tmp_path / "site"
    for name in [
        "index.html",
        "record.html",
        "term.html",
        "auth.html",
        "vendor/sql.js-httpvfs/index.js",
        "vendor/sql.js-httpvfs/sqlite.worker.js",
        "vendor/sql.js-httpvfs/sql-wasm.wasm",
        "vendor/sql.js-httpvfs/LICENSE",
        "view-spec.json",
        "config.json",
        ".nojekyll",
    ]:
        assert (site / name).is_file(), name
    db_url = json.loads((site / "config.json").read_text())["db"]["url"]
    assert (site / db_url).is_file()
    published = json.loads((site / "view-spec.json").read_text())
    labels = published.pop("labels")
    # The schema's enum labels, plus source names the build takes from the packets.
    assert set(labels) == {*build_view_spec()["labels"], "resources"}
    assert labels["StatementPredicate"]["skos:exactMatch"] == "exact match"
    published.pop("score_bands")  # added by the build from the score rule
    published.pop("links")  # added by the build from config/links.yaml
    expected = build_view_spec()
    expected.pop("labels")
    assert published == expected


def test_assets_are_versioned_by_content(tmp_path: Path) -> None:
    from mondo_evidence_browser.build import FRONTEND, assets_version

    build(config(tmp_path))
    site = tmp_path / "site"
    version = assets_version(FRONTEND / "assets")
    for name in ["app.css", "list.js", "record.js", "term.js", "render.js", "db.js", "auth.js"]:
        assert (site / "assets" / version / name).is_file(), name
    for page in ["index.html", "record.html", "term.html", "auth.html"]:
        html = (site / page).read_text()
        assert f"assets/{version}/" in html
        assert '"assets/app.css' not in html


def test_pages_fetch_their_whole_script_graph_at_once() -> None:
    """Each page preloads every module its script imports, however deep, so the browser
    fetches them in one round rather than one round per level of imports."""
    from mondo_evidence_browser.build import FRONTEND

    def imports(entry: str) -> set[str]:
        seen: set[str] = set()
        todo = [entry]
        while todo:
            text = (FRONTEND / "assets" / todo.pop()).read_text()
            for name in re.findall(r'^import [^;]*?from "\./([\w-]+\.js)";', text, re.M | re.S):
                if name not in seen:
                    seen.add(name)
                    todo.append(name)
        return seen - {entry}

    for page in ["index.html", "record.html", "term.html", "profile.html"]:
        html = (FRONTEND / page).read_text()
        [entry] = re.findall(r'<script type="module" src="assets/([\w-]+\.js)">', html)
        preloaded = set(re.findall(r'<link rel="modulepreload" href="assets/([\w-]+\.js)">', html))
        assert imports(entry) <= preloaded, (page, sorted(imports(entry) - preloaded))


def test_site_config_for_a_small_database(tmp_path: Path) -> None:
    build(config(tmp_path))
    site_config = json.loads((tmp_path / "site" / "config.json").read_text())
    db = site_config["db"]
    assert db["serverMode"] == "full" and db["requestChunkSize"] == 4096
    assert re.fullmatch(r"data/evidence\.[0-9a-f]{12}\.db", db["url"])
    assert site_config["service"] is None and site_config["orcid"] is None
    assert site_config["decisions"] == {"as_of": None}
    assert site_config["schema_version"] == "0.1.0"


def test_service_and_orcid_settings_reach_the_site(tmp_path: Path) -> None:
    build(
        config(
            tmp_path,
            service_url="https://signoff.example.org",
            orcid_client_id="APP-123",
            orcid_base_url="https://sandbox.orcid.org",
        )
    )
    site_config = json.loads((tmp_path / "site" / "config.json").read_text())
    assert site_config["service"] == {"url": "https://signoff.example.org"}
    assert site_config["orcid"] == {"clientId": "APP-123", "baseUrl": "https://sandbox.orcid.org"}


def test_decisions_set_the_review_status(tmp_path: Path, raw_by_id: dict[str, Any]) -> None:
    log = DecisionLog(tmp_path / "decisions.jsonl")
    log.append(
        {
            "decision_id": "dec_1",
            "packet_id": PACKET,
            "packet_version": packet_version(raw_by_id[PACKET]),
            "score": {"rule_version": "1.0"},
            "outcome": "rejected",
            "decided_at": "2026-10-20T12:00:00+00:00",
        }
    )
    build(config(tmp_path))
    record = EvidenceIndex(tmp_path / "var" / "evidence.db").get(PACKET)
    assert record is not None and record["review_status"] == "rejected"
    # The site knows which sign-offs it includes, so it can fetch only newer ones.
    site_config = json.loads((tmp_path / "site" / "config.json").read_text())
    assert site_config["decisions"] == {"as_of": "2026-10-20T12:00:00+00:00"}


def test_unrecognised_packets_are_skipped_and_reported(
    tmp_path: Path, raw_packets: list[dict[str, Any]]
) -> None:
    store = tmp_path / "store"
    store.mkdir()
    lines = [json.dumps(p) for p in raw_packets] + [json.dumps({"hasEvidenceLines": []})]
    (store / "packets_000.jsonl").write_text("\n".join(lines) + "\n")
    report = build(config(tmp_path, store_dir=store))
    assert (report.records, report.skipped) == (24, 1)
    assert report.skipped_examples == ["packets_000.jsonl:25"]


def test_a_store_the_browser_cannot_read_stops_the_build(tmp_path: Path) -> None:
    """A build that skips every packet would publish an empty site without a word."""
    from mondo_evidence_browser.build import BuildError

    store = tmp_path / "store"
    store.mkdir()
    old = {"id": "pkt_1", "statement": {"predicate": {}}, "has_evidence_lines": []}
    (store / "packets_000.jsonl").write_text((json.dumps(old) + "\n") * 3)
    with pytest.raises(BuildError, match="none of the 3 packets") as error:
        build(config(tmp_path, store_dir=store))
    assert "SIEVE" in str(error.value)
    assert not (tmp_path / "site" / "index.html").exists()  # nothing half-built published


def test_a_failed_build_keeps_the_last_good_index(tmp_path: Path) -> None:
    """The service reads the index: a build that stops must not leave it empty."""
    from mondo_evidence_browser.build import BuildError

    build(config(tmp_path))
    index = tmp_path / "var" / "evidence.db"
    good = index.read_bytes()
    store = tmp_path / "old-store"
    store.mkdir()
    (store / "packets_000.jsonl").write_text('{"id": "pkt_1", "statement": {}}\n')
    with pytest.raises(BuildError):
        build(config(tmp_path, store_dir=store))
    assert index.read_bytes() == good
    assert [p.name for p in index.parent.iterdir()] == ["evidence.db"]  # no leftovers


def test_a_gzipped_store_builds_the_same(tmp_path: Path, raw_packets: list[dict[str, Any]]) -> None:
    """mondo-ai publishes its store gzipped (packets_000.jsonl.gz)."""
    import gzip

    store = tmp_path / "store"
    store.mkdir()
    lines = "".join(json.dumps(p) + "\n" for p in raw_packets)
    (store / "packets_000.jsonl.gz").write_bytes(gzip.compress(lines.encode()))
    report = build(config(tmp_path, store_dir=store))
    assert (report.records, report.skipped) == (24, 0)


def test_a_packet_whose_score_does_not_add_up_stops_the_build(
    tmp_path: Path, raw_packets: list[dict[str, Any]]
) -> None:
    """The browser shows how each score was computed; it never shows a score it cannot explain."""
    import copy

    from mondo_evidence_browser.build import BuildError

    wrong = copy.deepcopy(raw_packets)
    wrong[3]["statement"]["score"] = 0.01
    store = _store_with(tmp_path, wrong)
    with pytest.raises(BuildError, match=f"packets_000.jsonl:4: {wrong[3]['id']}"):
        build(config(tmp_path, store_dir=store))


def test_empty_store_is_an_error(tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(FileNotFoundError, match="packets_"):
        build(config(tmp_path, store_dir=empty))


def _store_with(tmp_path: Path, packets: list[dict[str, Any]]) -> Path:
    store = tmp_path / "dupes"
    store.mkdir()
    (store / "packets_000.jsonl").write_text("\n".join(json.dumps(p) for p in packets) + "\n")
    return store


def test_two_statements_with_one_id_fail_the_build(
    tmp_path: Path, raw_packets: list[dict[str, Any]]
) -> None:
    """A stored Mondo link must never silently point at a different statement."""
    import copy

    from mondo_evidence_browser.build import DuplicateRecordError

    clash = copy.deepcopy(raw_packets[0])
    clash["statement"]["object"] = "a different synonym"
    store = _store_with(tmp_path, [*raw_packets, clash])
    with pytest.raises(DuplicateRecordError, match="different statements") as error:
        build(config(tmp_path, store_dir=store))
    assert raw_packets[0]["id"] in str(error.value)
    assert "packets_000.jsonl:1" in str(error.value) and "packets_000.jsonl:25" in str(error.value)


def test_the_same_statement_twice_fails_the_build(
    tmp_path: Path, raw_packets: list[dict[str, Any]]
) -> None:
    """Two packets for one statement means an unmerged store: evidence would be lost."""
    from mondo_evidence_browser.build import DuplicateRecordError

    store = _store_with(tmp_path, [*raw_packets, raw_packets[3]])
    with pytest.raises(DuplicateRecordError, match="appears twice"):
        build(config(tmp_path, store_dir=store))


def test_data_can_be_hosted_somewhere_else(tmp_path: Path) -> None:
    """At 600K+ records the index outgrows GitHub Pages; the site can point elsewhere."""
    data = tmp_path / "data-host"
    build(config(tmp_path, data_url="https://data.example.org/meb/", data_dir=data))
    site_config = json.loads((tmp_path / "site" / "config.json").read_text())
    url = site_config["db"]["url"]
    assert url.startswith("https://data.example.org/meb/evidence.")
    assert (data / url.rsplit("/", 1)[1]).is_file()
    assert not (tmp_path / "site" / "data").exists()


def test_data_url_needs_a_data_dir(tmp_path: Path) -> None:
    from mondo_evidence_browser.build import BuildError

    with pytest.raises(BuildError, match="data_dir"):
        build(config(tmp_path, data_url="https://data.example.org/meb/"))


def test_the_published_database_name_can_be_chosen(tmp_path: Path) -> None:
    """GitHub Pages gzips most file types, which breaks range reads; images it leaves alone."""
    build(config(tmp_path, db_file="evidence.sqlite.png"))
    site = tmp_path / "site"
    db_config = json.loads((site / "config.json").read_text())["db"]
    assert re.fullmatch(r"data/evidence\.[0-9a-f]{12}\.sqlite\.png", db_config["url"])
    published = (site / db_config["url"]).read_bytes()
    assert published == (tmp_path / "var" / "evidence.db").read_bytes()
    assert [p.name for p in (site / "data").glob("evidence*")] == [db_config["url"][5:]]


def test_each_build_names_its_database_by_content(tmp_path: Path) -> None:
    """Browsers and the CDN cache range reads by URL: a new build must never share a URL
    with an old one, or a reader mixes pages of both ("database disk image is malformed")."""

    def url(root: Path, **overrides: Any) -> str:
        build(config(root, db_file="evidence.sqlite.png", **overrides))
        return str(json.loads((root / "site" / "config.json").read_text())["db"]["url"])

    first = url(tmp_path / "a")
    log = DecisionLog(tmp_path / "b" / "decisions.jsonl")  # a sign-off since: new content
    log.append(_old_decision("dec_old", OLD_ID, "hyperargininemia"))
    assert url(tmp_path / "b", decisions_path=tmp_path / "b" / "decisions.jsonl") != first


def test_decisions_can_come_from_a_decisions_repo_checkout(
    tmp_path: Path, raw_by_id: dict[str, Any]
) -> None:
    from mondo_evidence_browser.decision_store import DirectoryDecisionStore

    checkout = tmp_path / "mondo-evidence-decisions"
    DirectoryDecisionStore(checkout).append(
        {
            "decision_id": "dec_1",
            "packet_id": PACKET,
            "packet_version": packet_version(raw_by_id[PACKET]),
            "score": {"rule_version": "1.0"},
            "outcome": "controversial",
            "decided_at": "2026-10-21T12:00:00+00:00",
        }
    )
    build(config(tmp_path, decisions_path=checkout))
    record = EvidenceIndex(tmp_path / "var" / "evidence.db").get(PACKET)
    assert record is not None and record["review_status"] == "controversial"


def test_build_writes_the_first_page_of_each_tab(tmp_path: Path) -> None:
    """The list shows its default view from one small file, before the database opens."""
    build(config(tmp_path))
    site = tmp_path / "site"
    site_config = json.loads((site / "config.json").read_text())
    assert site_config["first_page"] == "first-page.json"
    first = json.loads((site / "first-page.json").read_text())
    index = EvidenceIndex(tmp_path / "var" / "evidence.db")
    assert first["meta"] == index.meta()
    columns = {"key", *(c["name"] for c in build_view_spec()["columns"])}
    assert set(first["pages"]) == set(first["meta"]["tab_counts"])
    for tab, count in first["meta"]["tab_counts"].items():
        rows = first["pages"][tab]
        assert len(rows) == min(50, count)
        # As the list reads page 1: the top of the tab by the default sort's rank.
        expected = [
            key
            for (key,) in index.conn.execute(
                "SELECT key FROM records WHERE tab = ? "
                "ORDER BY __rank__inclusion_score__value DESC LIMIT 50",
                (tab,),
            )
        ]
        assert [r["key"] for r in rows] == expected
        assert all(columns <= set(r) for r in rows)


def test_the_site_spec_carries_names_for_labelled_values(tmp_path: Path) -> None:
    build(config(tmp_path))
    spec = json.loads((tmp_path / "site" / "view-spec.json").read_text())
    # From the packets' own reference snapshots.
    assert spec["labels"]["resources"]["infores:disease-ontology"] == "Disease Ontology"
    assert spec["labels"]["resources"]["infores:icd10cm"] == "ICD-10-CM"


def test_the_site_spec_carries_the_score_bands(tmp_path: Path) -> None:
    """The gauge shades the bands (D-047) of the packets' aggregation rules, strongest first."""
    build(config(tmp_path))
    spec = json.loads((tmp_path / "site" / "view-spec.json").read_text())
    assert spec["score_bands"] == [
        {"min": 0.8, "label": "strong support"},
        {"min": 0.4, "label": "moderate support"},
        {"min": 0.0, "label": "weak support"},
        {"min": -0.4, "label": "weak dispute"},
        {"min": -0.8, "label": "moderate dispute"},
        {"min": -1.0, "label": "strong dispute"},
    ]
    meta = EvidenceIndex(tmp_path / "var" / "evidence.db").meta()
    assert meta["rule_id"] == (
        "mondoai:rule/mapping-v1.0, mondoai:rule/subclass-v1.0, mondoai:rule/synonym-v1.0"
    )
    assert meta["rule_version"] == "1.0"


def test_the_site_spec_carries_where_ids_link_to(tmp_path: Path) -> None:
    """Ids link straight to their source (#38), from config/links.yaml."""
    build(config(tmp_path))
    spec = json.loads((tmp_path / "site" / "view-spec.json").read_text())
    links = spec["links"]
    assert links["prefixes"]["DOID"] == "https://disease-ontology.org/?id=DOID:{id}"
    assert links["prefixes"]["MONDO"].startswith("https://www.ebi.ac.uk/ols4/ontologies/mondo/")
    assert links["default"] == "https://bioregistry.io/{prefix}:{id}"


def test_a_link_template_without_the_id_stops_the_build(tmp_path: Path) -> None:
    import shutil

    from mondo_evidence_browser.build import BuildError

    config_dir = tmp_path / "config"
    shutil.copytree(CONFIG, config_dir)
    links = config_dir / "links.yaml"
    links.write_text(links.read_text().replace("?id=DOID:{id}", "?id=DOID"))
    with pytest.raises(BuildError, match="DOID"):
        build(config(tmp_path, config_dir=config_dir))


OLD_ID = "pkt_9c18e79339f2"  # a record id from before mondo-ai's SIEVE profile


def _old_decision(
    decision_id: str, packet_id: str, obj: str, outcome: str = "accepted"
) -> dict[str, Any]:
    """A decision as the browser stored it on a packet from before the SIEVE profile."""
    return {
        "decision_id": decision_id,
        "packet_id": packet_id,
        "packet_version": "v_8bf2631ae315161b",
        "score": {"rule_version": "0.1.0-uncalibrated"},
        "outcome": outcome,
        "decided_at": "2026-10-21T15:28:12+00:00",
        "curator": {"orcid": "ORCID:0009-0001-1754-9409", "name": "Sandbox test curator"},
        "statement": {
            "subject": "MONDO:0008814",
            "predicate": "oio:hasExactSynonym",
            "object": obj,
        },
    }


def test_sign_offs_on_earlier_record_ids_carry_over_by_statement(tmp_path: Path) -> None:
    """Record ids changed with the SIEVE profile; a sign-off follows its statement."""
    log = DecisionLog(tmp_path / "decisions.jsonl")
    # Older packets kept the source's capitals; synonyms compare as Mondo compares them.
    log.append(_old_decision("dec_old", OLD_ID, "Hyperargininemia"))
    log.append(_old_decision("dec_gone", "pkt_000000000000", "Arginase deficiency"))
    report = build(config(tmp_path))
    record = EvidenceIndex(tmp_path / "var" / "evidence.db").get(PACKET)
    assert record is not None
    assert record["previous_ids"] == [OLD_ID]
    # Kept, but given on the old packet: "signed off on an older version".
    assert record["review_status"] == "stale"
    # A statement the new store no longer has keeps its decision, attached to nothing.
    assert report.unmatched_decisions == 1


def test_the_index_lists_mondo_synonyms_no_record_backs(tmp_path: Path) -> None:
    """#23: each term's Mondo synonyms that no IN_MONDO record has, in a table of their
    own (not records: they would change the tabs, counts, filters and search), read
    with one lookup on the term."""
    import sqlite3

    build(config(tmp_path))
    index = tmp_path / "var" / "evidence.db"
    meta = EvidenceIndex(index).meta()
    table = meta["mondo_synonyms"]
    conn = sqlite3.connect(index)

    def unbacked(term: str) -> list[tuple[str, str]]:
        query = f'SELECT predicate, text FROM "{table}" WHERE term = ?'
        return sorted(conn.execute(query, (term,)))

    exact, related = "oboInOwl:hasExactSynonym", "oboInOwl:hasRelatedSynonym"
    # Its records back "argininemia" and "hyperargininemia"; "arginase deficiency" is
    # its label.
    assert unbacked("MONDO:0008814") == [(exact, "Arginase-1 Deficiency")]
    # "Charcot disease" is backed as an exact synonym, not as a related one.
    assert unbacked("MONDO:0004976") == [(related, "Charcot disease")]
    # A term no record is about still has its synonyms listed.
    assert (exact, "floppy mitral valve") in unbacked("MONDO:0004910")
    plan = " ".join(
        row[3]
        for row in conn.execute(
            f'EXPLAIN QUERY PLAN SELECT predicate, text FROM "{table}" WHERE term = ?', ("x",)
        )
    )
    assert "SEARCH" in plan and "SCAN" not in plan
    # Not records: the tabs and their counts are as they were.
    assert meta["record_count"] == 24


def test_the_index_lists_mondo_terms_to_pick_specialties_from(tmp_path: Path) -> None:
    """#65: a reviewer's specialties are Mondo terms, picked by name or id. The index has
    every current term of the Mondo release the build checked against, with its label,
    looked up by id and searched by name, so the profile page needs no other service."""
    import sqlite3

    build(config(tmp_path))
    index = tmp_path / "var" / "evidence.db"
    meta = EvidenceIndex(index).meta()
    terms, search = meta["mondo_terms"], meta["mondo_terms_search"]
    conn = sqlite3.connect(index)
    label = f'SELECT label FROM "{terms}" WHERE id = ?'
    assert conn.execute(label, ("MONDO:0008814",)).fetchone() == ("arginase deficiency",)
    # Every term, not only those with records.
    assert conn.execute(label, ("MONDO:0004910",)).fetchone() == ("mitral valve prolapse",)
    plan = " ".join(r[3] for r in conn.execute(f"EXPLAIN QUERY PLAN {label}", ("x",)))
    assert "SEARCH" in plan and "SCAN" not in plan

    def named(words: str) -> list[str]:
        query = (
            f'SELECT t.id FROM "{search}" s JOIN "{terms}" t ON t.rowid = s.rowid '
            f'WHERE "{search}" MATCH ? ORDER BY s.rank LIMIT 10'
        )
        return [row[0] for row in conn.execute(query, (words,))]

    assert named("arginase") == ["MONDO:0008814"]
    assert sorted(named("complex regional pain*")) == ["MONDO:0011441", "MONDO:0020572"]
    # Obsolete terms are not offered.
    assert MondoRelease.from_obo(FIXTURES / "mondo_subset.obo").terms["MONDO:0000000"].obsolete
    assert conn.execute(label, ("MONDO:0000000",)).fetchone() is None
    assert named("obsolete") == []
