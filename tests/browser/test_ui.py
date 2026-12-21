"""Browser smoke tests: the static app renders from the spec, sorts lazily, signs off."""

import gzip
import json
import re
import sqlite3
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, urlparse

import pytest
from playwright.sync_api import Locator, Page, Route, expect

from mondo_evidence_browser.index import EvidenceIndex
from mondo_evidence_browser.viewspec import build_view_spec
from tests.browser.conftest import Site
from tests.orcid import CLIENT_ID, id_token
from tests.pubmed import PAPERS, serve_pubmed

pytestmark = pytest.mark.browser

PACKET = "mondoai:pkt/7e6679db8d3d"  # arginase deficiency, exact synonym "hyperargininemia"
PACKET_Q = quote(PACKET, safe="")  # as links carry it
MEANING = "I agree that arginase deficiency (MONDO:0008814) has exact synonym “hyperargininemia”"
SPEC = build_view_spec()


def _keys(site: Site, sql: str, *params: object) -> list[str]:
    conn = sqlite3.connect(site.root / "evidence.db")
    return [row[0] for row in conn.execute(sql, params)]


def _row_keys(page: Page) -> list[str]:
    keys: list[str] = page.locator("table.records tbody tr").evaluate_all(
        "rows => rows.map(r => r.dataset.key)"
    )
    return keys


def _open_list(page: Page, site: Site, query: str = "") -> None:
    page.goto(f"{site.url}/{query}")
    expect(page.locator("table.records tbody tr").first).to_be_visible()
    expect(page.locator("body")).to_have_attribute("data-loading", "false")


def test_tabs_and_columns_come_from_the_schema(page: Page, site: Site) -> None:
    _open_list(page, site)
    counts = site.meta["tab_counts"]
    tabs = page.locator("[role=tab]")
    expect(tabs).to_have_count(3)  # one per claim type with records (#35)
    expect(tabs.nth(0)).to_contain_text("Synonym")
    expect(tabs.nth(0)).to_contain_text(str(counts["C003"]))
    expect(tabs.nth(1)).to_contain_text("Subclass placement")
    expect(tabs.nth(2)).to_contain_text("Mapping")
    # In Mondo / Candidates is a filter after the search box.
    expect(page.locator("select[data-filter=mondo_membership]")).to_be_visible()
    expect(tabs.nth(0)).to_have_attribute("aria-selected", "true")
    headers = page.locator("table.records thead th[data-column]").all_text_contents()
    assert [h.replace("▾", "").replace("▴", "").replace("ⓘ", "").strip() for h in headers] == [
        c["tab_titles"].get("C003", c["title"]) for c in SPEC["columns"]
    ]


def _header(page: Page, column: str) -> str:
    text = page.locator(f"table.records thead th[data-column={column}]").inner_text()
    return text.replace("▾", "").replace("▴", "").replace("ⓘ", "").strip()


def test_each_tab_names_its_columns_and_filters_for_its_claim_type(page: Page, site: Site) -> None:
    """#36: "Value" and "Predicate" say what they are on each tab."""
    expected = {
        "C003": ("Synonym", "Synonym type"),
        "C004": ("Parent term", "Relation"),
        "C006": ("Mapped term", "Match type"),
    }
    for tab, (value, predicate) in expected.items():
        _open_list(page, site, f"?tab={tab}")
        assert _header(page, "object_label") == value
        assert _header(page, "statement__predicate__label") == predicate
        label = page.locator("[data-filter=statement__predicate__label]").locator("xpath=..")
        expect(label.locator(".control-label")).to_have_text(predicate)
        # The names as written: "Mondo" keeps its capital (#36).
        expect(page.get_by_label("Search records")).to_have_attribute(
            "placeholder", f"Search: Mondo term, Mondo label, {value}"
        )
        cell = page.locator("table.records tbody tr").first.locator("td[data-column=object_label]")
        expect(cell).to_have_attribute("data-label", value)


def test_the_front_page_uses_the_sign_off_words(page: Page, site: Site) -> None:
    _open_list(page, site)
    expect(page.locator(".lede")).to_contain_text("agree or disagree")


def test_default_order_is_by_score_descending(page: Page, site: Site) -> None:
    _open_list(page, site)
    expected = _keys(
        site,
        "SELECT key FROM records WHERE tab = 'C003' "
        "ORDER BY inclusion_score__value DESC, rowid DESC LIMIT 50",
    )
    assert _row_keys(page) == expected
    score_header = page.locator("th[data-column=inclusion_score__value]")
    expect(score_header).to_have_attribute("aria-sort", "descending")


def test_switching_tabs(page: Page, site: Site) -> None:
    _open_list(page, site)
    page.get_by_role("tab", name=re.compile("Mapping")).click()
    expect(page).to_have_url(re.compile(r"tab=C006"))
    expect(page.locator("body")).to_have_attribute("data-loading", "false")
    mappings = set(_keys(site, "SELECT key FROM records WHERE tab = 'C006'"))
    shown = _row_keys(page)
    assert shown and set(shown) <= mappings


def test_sorting_by_a_column_header(page: Page, site: Site) -> None:
    _open_list(page, site)
    page.locator("th[data-column=subject_label] button").click()
    header = page.locator("th[data-column=subject_label]")
    expect(header).to_have_attribute("aria-sort", "ascending")
    expect(page).to_have_url(re.compile(r"sort=subject_label"))
    expected = _keys(
        site,
        "SELECT key FROM records WHERE tab = 'C003' ORDER BY subject_label ASC, rowid ASC LIMIT 50",
    )
    expect(page.locator("table.records tbody tr").first).to_have_attribute("data-key", expected[0])
    assert _row_keys(page) == expected
    page.locator("th[data-column=subject_label] button").click()
    expect(header).to_have_attribute("aria-sort", "descending")


def test_unsortable_columns_have_no_sort_control(page: Page, site: Site) -> None:
    _open_list(page, site)
    expect(page.locator("th[data-column=sources] button")).to_have_count(0)


def test_search(page: Page, site: Site) -> None:
    _open_list(page, site, "?tab=C003")
    page.get_by_label("Search records").fill("arginase")
    page.get_by_role("button", name="Search", exact=True).click()
    expect(page).to_have_url(re.compile(r"q=arginase"))
    expect(page.locator("body")).to_have_attribute("data-loading", "false")
    labels = page.locator("td[data-column=subject_label]").all_inner_texts()
    assert labels and all("arginase" in label.lower() for label in labels)


def test_filters_use_the_counts_in_meta(page: Page, site: Site) -> None:
    _open_list(page, site)
    select = page.locator("select[data-filter=review_status]")
    expect(select.locator("option", has_text="Unreviewed")).to_have_count(1)
    select.select_option("unreviewed")  # a filter applies as soon as it is picked
    expect(page).to_have_url(re.compile(r"review_status=unreviewed"))
    n = site.meta["filter_values"]["C003"]["review_status"]["unreviewed"]
    expect(page.locator("#count")).to_contain_text(f"of {n} records")


def test_each_filter_option_is_counted_within_the_other_filters(page: Page, big_site: Site) -> None:
    """With "has broad synonym" chosen, "In Mondo" and "Candidate" count only broad
    synonyms: picking one never shows more records than its option said."""
    label = "has broad synonym"
    _open_list(page, big_site, f"?tab=C003&statement__predicate__label={quote(label)}")
    columns = big_site.meta["filter_columns"]
    combos = big_site.meta["filter_combos"]["C003"]

    def count(**chosen: str) -> int:
        return sum(
            n
            for values, n in combos
            if all(values[columns.index(c)] == v for c, v in chosen.items())
        )

    membership = page.locator("select[data-filter=mondo_membership]")
    shown = membership.locator("option:not([value=''])")
    expect(shown).not_to_have_count(0)
    for value in shown.evaluate_all("options => options.map((o) => o.value)"):
        n = count(statement__predicate__label=label, mondo_membership=value)
        expect(membership.locator(f"option[value='{value}']")).to_contain_text(f"({n:,})")
    # The chosen filter's own options still count within the others (here: none).
    predicate = page.locator("select[data-filter=statement__predicate__label]")
    exact = count(statement__predicate__label="has exact synonym")
    expect(predicate.locator("option[value='has exact synonym']")).to_contain_text(f"({exact:,})")
    # Picking an option shows as many records as it said.
    candidates = count(statement__predicate__label=label, mondo_membership="CANDIDATE")
    membership.select_option("CANDIDATE")
    expect(page.locator("#count")).to_contain_text(f"of {candidates:,} records")


def test_with_a_search_each_filter_option_and_tab_counts_the_matches(
    page: Page, big_site: Site
) -> None:
    """With a search, an option or tab says how many of the search's matches it would
    show, counted by the search index, never by reading rows."""
    _open_list(page, big_site, "?tab=C003&q=deficiency")

    def matches(where: str = "") -> int:
        return len(
            _keys(
                big_site,
                "SELECT key FROM records WHERE rowid IN "
                f"(SELECT rowid FROM search WHERE search MATCH ?){where}",
                '"deficiency"*',
            )
        )

    membership = page.locator("select[data-filter=mondo_membership]")
    shown = membership.locator("option:not([value=''])")
    expect(shown).not_to_have_count(0)
    values = shown.evaluate_all("options => options.map((o) => o.value)")
    for value in values:
        n = matches(f" AND tab = 'C003' AND mondo_membership = '{value}'")
        expect(membership.locator(f"option[value='{value}']")).to_contain_text(f"({n:,})")
    for tab in big_site.meta["tab_counts"]:
        n = matches(f" AND tab = '{tab}'")
        locator = page.locator(f"[role=tab][data-tab={tab}] .tab-count")
        if n:
            expect(locator).to_have_text(f"{n:,}")
    read = page.evaluate("async () => await window.__meb.bytesRead()")
    assert read < (big_site.root / "evidence.db").stat().st_size * 0.2
    # Picking an option shows as many records as it said.
    candidates = matches(" AND tab = 'C003' AND mondo_membership = 'CANDIDATE'")
    membership.select_option("CANDIDATE")
    expect(page.locator("#count")).to_contain_text(f"of {candidates:,} records")
    predicate = page.locator("select[data-filter=statement__predicate__label]")
    exact = matches(
        " AND tab = 'C003' AND mondo_membership = 'CANDIDATE'"
        " AND statement__predicate__label = 'has exact synonym'"
    )
    expect(predicate.locator("option[value='has exact synonym']")).to_contain_text(f"({exact:,})")


def test_view_evidence_opens_the_record_at_its_stable_url(page: Page, site: Site) -> None:
    _open_list(page, site)
    link = page.locator(f"tr[data-key='{PACKET}'] a.view-evidence")
    expect(link).to_have_text("View evidence")
    expect(link).to_have_attribute("href", f"record.html?id={PACKET_Q}")
    link.click()
    expect(page).to_have_url(f"{site.url}/record.html?id={PACKET_Q}")
    expect(page.locator("h1")).to_have_text(
        "“hyperargininemia” is an exact synonym of arginase deficiency (MONDO:0008814)"
    )


SUBCLASS = "mondoai:pkt/7430b0213ba3"  # ALS subclass of motor neuron disorder, 3 sources
MAPPING = "mondoai:pkt/fcd40e98174f"  # arginase deficiency exactMatch Orphanet:90, + lexical


@pytest.mark.parametrize(
    ("key", "heading"),
    [
        (PACKET, "“hyperargininemia” is an exact synonym of arginase deficiency (MONDO:0008814)"),
        (
            SUBCLASS,
            "amyotrophic lateral sclerosis (MONDO:0004976) is a subclass of "
            "motor neuron disorder (MONDO:0020128)",
        ),
        (
            MAPPING,
            "arginase deficiency (MONDO:0008814) is an exact match to Argininemia (Orphanet:90)",
        ),
    ],
)
def test_the_heading_says_the_statement_in_words_for_its_predicate(
    page: Page, site: Site, key: str, heading: str
) -> None:
    """#6: the statement as a sentence, the synonym first, as in the curators' mockup."""
    page.goto(f"{site.url}/record.html?id={key}")
    expect(page.locator("h1")).to_have_text(heading)
    expect(
        page.locator("h1").get_by_role("link", name="MONDO:00", exact=False).first
    ).to_be_visible()


def test_the_evidence_reads_as_supported_by_boxes(page: Page, site: Site) -> None:
    """#6 (slide 1): one box per source, drawn as the argument it makes: the source's term
    maps to the Mondo term (⟷), and the synonym hangs off the source's term, so it should
    hold for the Mondo term too. Everything else is one click away."""
    page.set_viewport_size({"width": 1300, "height": 900})
    page.goto(f"{site.url}/record.html?id={PACKET}")
    section = page.locator("#record section.evidence")
    # The heading names what is supported: the statement itself (curator note).
    expect(section.locator("h2")).to_have_text(page.locator("h1").inner_text() + " is supported by")
    boxes = section.locator("section.line")
    expect(boxes).to_have_count(2)
    omim = boxes.filter(has_text="OMIM carries the synonym")
    # One header row: the source, the kind of evidence, which way and how strongly.
    head = omim.locator(".line-head")
    for text in ("OMIM", "Mapping", "supports", "strong evidence"):
        expect(head).to_contain_text(re.compile(text, re.IGNORECASE))
    assert head.evaluate("h => h.getBoundingClientRect().height") < 40  # one row
    pair = omim.locator(".mapping-pair")
    source = pair.locator(".source-side")
    expect(source.locator(".term")).to_contain_text("argininemia")  # OMIM's own name
    expect(source.get_by_role("link", name="OMIM:207800")).to_be_visible()
    # The synonym belongs to the source's term: under it, joined by a line.
    expect(source.locator(".connector")).to_be_visible()
    synonym = source.locator(".assertion")
    expect(synonym).to_have_text("has exact synonym: hyperargininemia")
    mondo = pair.locator(":scope > .term")
    expect(mondo).to_contain_text("arginase deficiency")
    # The arrow says how the packet maps the source's term to Mondo: the step's
    # predicate and the mapping set it comes from (Mondo's own file).
    arrow = pair.locator(".mapping-link")
    expect(arrow).to_contain_text("exact match")
    expect(arrow.get_by_role("link", name="mondo.sssom.tsv")).to_have_attribute(
        "href", "http://purl.obolibrary.org/obo/mondo/mappings/mondo.sssom.tsv"
    )

    def box(locator: Locator) -> dict[str, float]:
        return dict(locator.evaluate("e => e.getBoundingClientRect().toJSON()"))

    term, below, other = box(source.locator(".term")), box(synonym), box(mondo)
    assert below["top"] > term["bottom"]  # under the source's term
    assert below["right"] <= other["left"]  # on the source's side of the arrow
    assert other["left"] > term["right"]  # the Mondo term across the arrow
    # What the line says, and the rest (resolution chain, releases, rule) folded.
    expect(omim.locator(".line-summary")).to_have_text(
        "OMIM carries the synonym on a record Mondo maps exactly to this term."
    )
    more = omim.locator("details.more")
    expect(more).to_have_count(1)
    expect(more.locator("summary")).to_have_text("Full evidence")
    expect(omim.get_by_text("normalization_curated")).to_be_hidden()  # the step's quality
    more.locator("summary").click()
    expect(omim.get_by_text("normalization_curated")).to_be_visible()


def test_the_map_and_the_boxes_name_the_evidence_alike(page: Page, site: Site) -> None:
    """A source's evidence is "Mapping" on the map, in its box and in the score table."""
    page.goto(f"{site.url}/record.html?id={MAPPING}")
    graph = page.locator("#record figure.evidence-map")
    expect(graph.locator(".map-kind").filter(has_text="Mapping")).to_have_count(2)
    expect(graph.locator(".map-kind").filter(has_text="Computed match")).to_have_count(1)
    expect(graph).not_to_contain_text("concordance", ignore_case=True)


def test_a_lexical_match_gets_its_own_box(page: Page, site: Site) -> None:
    page.goto(f"{site.url}/record.html?id={MAPPING}")
    lexical = page.locator("#record section.line", has_text="share a name")
    expect(lexical).to_have_count(1)
    expect(lexical.locator(".line-head")).to_contain_text("Orphanet")
    # The record and the computed score are details: folded, up front only the sentence.
    expect(lexical.get_by_text("ComputationalScore")).to_be_hidden()
    lexical.locator("details.more > summary").click()
    expect(lexical.get_by_text("ComputationalScore")).to_be_visible()


def test_record_page_reads_as_an_account_of_the_evidence(page: Page, site: Site) -> None:
    """Statement as a sentence, a plain verdict, then one card per piece of evidence."""
    page.goto(f"{site.url}/record.html?id={PACKET}")
    heading = page.locator("h1")
    # The Mondo id opens the term's page, with all its evidence (see test_term.py).
    expect(heading.get_by_role("link", name="MONDO:0008814")).to_have_attribute(
        "href", "term.html?id=MONDO%3A0008814"
    )
    expect(page.locator(".lede")).to_have_text(
        "Supported by 2 independent sources (OMIM and Orphanet Rare Disease Ontology). "
        "Score 0.93, strong support."
    )
    facts = page.locator("dl.summary")
    expect(facts.locator("[data-column=claim_type]")).to_have_text("Synonym")
    expect(facts.locator("[data-column=sources]")).to_contain_text("OMIM")
    # One card per source's own claim of the synonym.
    cards = page.locator("#record .evidence .mapping")
    expect(cards).to_have_count(2)
    omim = cards.filter(has_text="OMIM")
    expect(omim).to_contain_text("arginase deficiency")  # the Mondo side
    expect(omim.get_by_role("link", name="OMIM:207800")).to_have_attribute(
        "href",
        "https://omim.org/entry/207800",  # straight to the source (#38)
    )
    expect(omim).to_contain_text("hyperargininemia")  # what OMIM asserts
    # The source's predicate reads by its label (browser_field), never as an object.
    expect(omim.locator(".assertion")).to_contain_text("has exact synonym")
    expect(page.locator("#record")).not_to_contain_text("[object Object]")
    # Internal slots and what the heading already says stay out of the main view (the raw
    # record at the bottom still has everything).
    expect(page.locator("#record section.detail")).to_have_count(0)


def test_technical_fields_stay_out_of_the_main_view(page: Page, site: Site) -> None:
    page.goto(f"{site.url}/record.html?id={PACKET}")
    expect(page.locator("#record .evidence .mapping")).to_have_count(2)
    record = site.index.get(PACKET)
    assert record is not None
    # What shows without opening anything: the record minus its folded <details>.
    text = page.evaluate(
        """() => { const copy = document.querySelector('#record').cloneNode(true);
        copy.querySelectorAll('details').forEach(d => d.remove());
        document.body.append(copy); const t = copy.innerText; copy.remove(); return t; }"""
    )
    for hidden in (record["record_version"], "SieveEvidenceLine", "ConcordanceItem", "el_", "ev_"):
        assert hidden not in text, hidden
    assert "Status in source" not in text
    # Still there for anyone who needs it, collapsed.
    expect(page.locator("#record details", has_text="Record details")).to_contain_text(
        record["record_version"]
    )


def test_the_score_maths_is_a_collapsed_table(page: Page, site: Site) -> None:
    from tests.browser.test_layout import WIDE_FONT

    page.set_viewport_size({"width": 1440, "height": 900})
    page.goto(f"{site.url}/record.html?id={PACKET}")
    # A wide font, as on CI's Linux runners: long line ids must not push the table into
    # its stacked (phone) layout.
    page.add_style_tag(content=WIDE_FONT)
    maths = page.locator("#record details", has_text="How the score was computed")
    expect(maths).not_to_have_attribute("open", "")
    maths.locator("summary").click()
    components = maths.locator("table.detail-table[data-class=ScoreComponent]")
    expect(components).to_be_visible()
    headers = components.locator("thead th").all_text_contents()
    assert {"Direction (d)", "Strength (s)", "Source prior (q)", "Confidence (c)"} <= set(headers)
    expect(components.locator("tbody tr")).to_have_count(2)
    expect(maths.locator(".detail-wrap.stacked")).to_have_count(0)  # a real table


def test_a_link_to_an_earlier_record_id_opens_the_record_now(
    page: Page, carried_site: Site
) -> None:
    """Links from before the SIEVE profile (record.html?id=pkt_…) keep working."""
    from tests.test_build import OLD_ID

    site = carried_site
    page.goto(f"{site.url}/record.html?id={OLD_ID}")
    expect(page).to_have_url(f"{site.url}/record.html?id={PACKET_Q}")
    expect(page.locator("h1")).to_contain_text("“hyperargininemia”")
    history = page.locator("#history li.decision")
    expect(history).to_have_count(1)  # the sign-off given on the old id
    status = page.locator('dd[data-column="review_status"]')
    expect(status).to_contain_text("older version")
    # The long label wraps inside its tile rather than running out of it, at any width.
    for width in (1280, 1000, 760, 375):
        page.set_viewport_size({"width": width, "height": 900})
        overrun = status.evaluate(
            """dd => {
              const tile = dd.closest('.stat').getBoundingClientRect();
              const badge = dd.querySelector('.badge').getBoundingClientRect();
              return badge.right - tile.right;
            }"""
        )
        assert overrun <= 0, f"review status runs {overrun}px out of its tile at {width}px"


def test_unknown_record(page: Page, site: Site) -> None:
    page.goto(f"{site.url}/record.html?id=pkt_doesnotexist")
    expect(page.locator("h1")).to_have_text("No evidence record")


def test_read_only_deployment_says_sign_off_is_unavailable(page: Page, static_site: Site) -> None:
    page.goto(f"{static_site.url}/record.html?id={PACKET}")
    expect(page.locator("#signoff")).to_contain_text("Sign-off is not available")
    expect(page.get_by_role("button", name="Log in with ORCID")).to_have_count(0)


def test_login_goes_to_orcid_with_an_openid_request(page: Page, site: Site) -> None:
    captured: list[str] = []

    def orcid(route: Route) -> None:
        captured.append(route.request.url)
        route.fulfill(status=200, body="ORCID")

    page.route("https://sandbox.orcid.org/**", orcid)
    page.goto(f"{site.url}/record.html?id={PACKET}")
    page.get_by_role("button", name="Log in with ORCID to sign off").click()
    page.wait_for_url("https://sandbox.orcid.org/**")
    query = parse_qs(urlparse(captured[0]).query)
    assert query["client_id"] == [CLIENT_ID]
    assert query["response_type"] == ["token"]
    assert query["scope"] == ["openid"]
    assert query["redirect_uri"] == [f"{site.url}/auth.html"]
    assert query["state"][0] and query["nonce"][0]


def test_a_first_login_asks_for_a_profile_then_returns(page: Page, carried_site: Site) -> None:
    """#65: someone who logs in without a reviewer profile is taken to make one first,
    then back to where they were; they can skip it."""
    site = carried_site
    back = f"/record.html?id={PACKET_Q}"
    page.goto(f"{site.url}/index.html")
    pending = {"state": "s1", "nonce": "n1", "back": back}
    page.evaluate("p => sessionStorage.setItem('meb.login', JSON.stringify(p))", pending)
    page.goto(f"{site.url}/auth.html#id_token={id_token(nonce='n1')}&state=s1")
    expect(page).to_have_url(f"{site.url}/profile.html?back={quote(back, safe='')}")
    expect(page.locator("#profile .welcome")).to_contain_text("Before you review")
    expect(
        page.locator("#profile .welcome").get_by_role("link", name="Skip for now")
    ).to_have_attribute("href", back)
    form = page.locator("form.profile-form")
    form.get_by_label("Researcher", exact=True).check()
    form.get_by_role("button", name="Save profile").click()
    expect(page).to_have_url(f"{site.url}{back}")
    expect(page.locator("#signoff .profile-note")).to_contain_text("Researcher")


def test_login_callback_keeps_the_token_and_returns(page: Page, site: Site) -> None:
    # Someone who has a profile goes straight back.
    saved = page.request.post(
        f"{site.url}/api/profile",
        data={"values": {"perspective": "clinician"}},
        headers={"Authorization": f"Bearer {id_token()}"},
    )
    assert saved.status == 201, saved.text()
    page.goto(f"{site.url}/index.html")
    pending = {"state": "s1", "nonce": "n1", "back": f"/record.html?id={PACKET}"}
    page.evaluate("p => sessionStorage.setItem('meb.login', JSON.stringify(p))", pending)
    page.goto(f"{site.url}/auth.html#id_token={id_token(nonce='n1')}&state=s1")
    expect(page).to_have_url(f"{site.url}/record.html?id={PACKET}")
    expect(page.locator("#who")).to_contain_text("Josiah Carberry")


def test_login_callback_rejects_a_wrong_state(page: Page, site: Site) -> None:
    page.goto(f"{site.url}/index.html")
    pending = {"state": "s1", "nonce": "n1", "back": "/"}
    page.evaluate("p => sessionStorage.setItem('meb.login', JSON.stringify(p))", pending)
    page.goto(f"{site.url}/auth.html#id_token={id_token(nonce='n1')}&state=forged")
    expect(page.locator("#status")).to_contain_text("could not be verified")


def test_sign_off_form_comes_from_the_schema_and_records_a_decision(page: Page, site: Site) -> None:
    token = id_token()
    page.add_init_script(f"sessionStorage.setItem('meb.id_token', {json.dumps(token)})")
    page.goto(f"{site.url}/record.html?id={PACKET}")
    form = page.locator("form.signoff-form")
    expect(form).to_be_visible()
    options = SPEC["form"]["fields"][0]["options"]
    for option in options:
        expect(form.get_by_label(option["title"], exact=True)).to_have_count(1)
    expect(form.locator("[data-field=rationale] textarea")).to_have_count(1)
    record = site.index.get(PACKET)
    assert record is not None
    score = record["inclusion_score"]
    expect(form).to_contain_text(
        f"You are signing off version {record['record_version']}, score {score['value']:.3f} "
        f"({score['rule_id']} {score['rule_version']})"
    )
    agree = form.get_by_label("Agree", exact=True)
    expect(agree).to_have_accessible_description(MEANING)
    expect(form).to_contain_text(MEANING)
    expect(form).to_contain_text(MEANING.replace("I agree", "I disagree"))
    agree.check()
    form.locator("[data-field=rationale] textarea").fill("Two independent sources list it.")
    with page.expect_request("**/sign-off") as request:
        form.get_by_role("button", name="Record sign-off").click()
    sent = request.value.post_data_json
    assert sent is not None
    assert sent["seen_version"] == record["record_version"]
    assert sent["seen_rule_version"] == score["rule_version"]
    expect(page.locator(".form-message")).to_have_text("Sign-off recorded.")
    history = page.locator("#history")
    expect(history).to_contain_text("Josiah Carberry")
    expect(history).to_contain_text("Two independent sources list it.")
    record = site.index.get(PACKET)
    assert record is not None and record["review_status"] == "accepted"


def test_reads_stay_lazy_on_a_large_index(page: Page, big_site: Site) -> None:
    # The replicated values are not in Mondo, so all 6,900 records are candidates.
    _open_list(page, big_site, "?tab=C003")
    page.locator("th[data-column=subject_label] button").click()
    expect(page.locator("th[data-column=subject_label]")).to_have_attribute(
        "aria-sort", "ascending"
    )
    page.get_by_role("button", name="Next →").click()
    expect(page).to_have_url(re.compile(r"page=2"))
    expect(page.locator("body")).to_have_attribute("data-loading", "false")
    read = page.evaluate("async () => await window.__meb.bytesRead()")
    size = (big_site.root / "evidence.db").stat().st_size
    assert big_site.meta["record_count"] == 7200
    assert read < size * 0.2, f"read {read} of {size} bytes"


def _requests(page: Page) -> list[str]:
    """The URLs the page asks for from now on."""
    urls: list[str] = []
    page.on("request", lambda r: urls.append(r.url))
    return urls


def test_a_record_page_opens_without_the_database(page: Page, site: Site) -> None:
    """A record is one small file. The database (hundreds of MB, slow to first reach on a
    static host) and its 1.2 MB engine are not asked for at all."""
    urls = _requests(page)
    page.goto(f"{site.url}/record.html?id={PACKET}")
    expect(page.locator("#record h1")).to_be_visible()
    expect(page.locator("#signoff button")).to_be_visible()
    page.wait_for_load_state("networkidle")
    assert len([u for u in urls if re.search(r"/records\.[0-9a-f]{12}/", u)]) == 1, urls
    assert not [u for u in urls if "/evidence." in u or "sql-wasm" in u], urls


def test_expanding_a_row_reads_its_record_file(page: Page, site: Site) -> None:
    _open_list(page, site)
    urls = _requests(page)
    page.get_by_role("button", name="Show details").first.click()
    expect(page.locator("tr.preview td > *").first).not_to_have_text("Loading…")
    assert len([u for u in urls if re.search(r"/records\.[0-9a-f]{12}/", u)]) == 1, urls


def test_a_record_file_the_host_has_unpacked_still_opens(page: Page, site: Site) -> None:
    """Some hosts serve .gz files with Content-Encoding: gzip, so the browser unpacks them."""

    def unpacked(route: Route) -> None:
        route.fulfill(status=200, body=gzip.decompress(route.fetch().body()))

    page.route(re.compile(r"/records\.[0-9a-f]{12}/"), unpacked)
    page.goto(f"{site.url}/record.html?id={PACKET}")
    expect(page.locator("#record h1")).to_be_visible()


def test_the_list_asks_for_its_data_while_its_scripts_load(page: Page, site: Site) -> None:
    """The spec, config and first page are requested from the page's head, once each, not
    after every script has loaded."""
    events: list[tuple[str, str]] = []
    page.on("request", lambda r: events.append(("asked", r.url.rsplit("/", 1)[-1])))
    page.on("requestfinished", lambda r: events.append(("got", r.url.rsplit("/", 1)[-1])))
    _open_list(page, site)
    asked = [name for kind, name in events if kind == "asked"]
    for name in ["view-spec.json", "config.json", "first-page.json"]:
        assert asked.count(name) == 1, (name, asked)
        assert events.index(("asked", name)) < events.index(("got", "list.js")), events


def test_one_filter_reads_its_index_not_the_search_index(page: Page, big_site: Site) -> None:
    """A single filter in the default order pages through its (tab, column) index: a few
    pages, where the search index's doclists cost a page per HTTP request."""
    _open_list(page, big_site, "?tab=C003")
    page.wait_for_function("() => !!window.__meb")
    before = page.evaluate("async () => await window.__meb.bytesRead()")
    membership = page.locator("select[data-filter=mondo_membership]")
    membership.select_option("CANDIDATE")
    expect(page).to_have_url(re.compile(r"CANDIDATE"))
    expect(page.locator("body")).to_have_attribute("data-loading", "false")
    read = page.evaluate("async () => await window.__meb.bytesRead()") - before
    assert read <= 12 * 4096, f"read {read} bytes for one filter"
    # The same rows, in the same order, as the database gives them.
    db = sqlite3.connect(big_site.root / "evidence.db")
    expected = [
        key
        for (key,) in db.execute(
            "SELECT key FROM records WHERE tab = 'C003' AND mondo_membership = 'CANDIDATE' "
            "ORDER BY rowid LIMIT 100"
        )
    ]
    shown = page.locator("table.records tbody tr[data-key]")
    expect(shown).to_have_count(50)
    assert shown.evaluate_all("rows => rows.map((r) => r.dataset.key)") == expected[:50]
    page.get_by_role("button", name="Next →").click()
    expect(page).to_have_url(re.compile(r"page=2"))
    expect(page.locator("body")).to_have_attribute("data-loading", "false")
    assert shown.evaluate_all("rows => rows.map((r) => r.dataset.key)") == expected[50:]


def test_rows_expand_to_preview_the_record(page: Page, site: Site) -> None:
    _open_list(page, site)
    row = page.locator(f"tr[data-key='{PACKET}']")
    toggle = row.locator("button.expand")
    expect(toggle).to_have_attribute("aria-expanded", "false")
    toggle.click()
    expect(page).to_have_url(f"{site.url}/")  # expanding does not navigate
    expect(toggle).to_have_attribute("aria-expanded", "true")
    preview = page.locator(f"tr.preview[data-key='{PACKET}']")
    expect(preview).to_be_visible()
    # It opens with what the record page opens with: the statement as a sentence, with
    # the subject (rows are about different terms), and the verdict line under it.
    expect(preview.locator(".preview-statement")).to_have_text(
        "“hyperargininemia” is an exact synonym of arginase deficiency (MONDO:0008814)"
    )
    record = EvidenceIndex(site.root / "evidence.db").get(PACKET)
    assert record is not None
    expect(preview.locator(".preview-verdict")).to_have_text(record["inclusion_score"]["summary"])
    for item in SPEC["preview"]:
        expect(preview.locator(f"[data-preview={item['name']}]")).to_contain_text(item["title"])
    # The score maths is on the record page only (#18).
    expect(preview.locator("table.detail-table[data-class=ScoreComponent]")).to_have_count(0)
    expect(preview).not_to_contain_text("Score components")
    expect(preview.locator("article.mapping")).to_have_count(2)  # same cards as the record page
    expect(preview.get_by_role("link", name="Open the full record")).to_have_attribute(
        "href", f"{site.url}/record.html?id={PACKET_Q}"
    )
    toggle.click()
    expect(toggle).to_have_attribute("aria-expanded", "false")
    expect(preview).to_have_count(0)


def test_a_row_links_only_to_its_term_and_its_evidence(page: Page, site: Site) -> None:
    """Curators expected "Disease Ontology" under Sources to open DO, not the record (#17)."""
    _open_list(page, site)
    row = page.locator(f"tr[data-key='{PACKET}']")
    hrefs = row.locator("a").evaluate_all("links => links.map(a => a.getAttribute('href'))")
    assert hrefs == ["term.html?id=MONDO%3A0008814", f"record.html?id={PACKET_Q}"]
    for column in ("mondo_membership", "sources", "review_status", "subject_label"):
        row.locator(f"td[data-column={column}]").click()
        expect(page).to_have_url(f"{site.url}/")


def _source_names(site: Site) -> dict[str, str]:
    """Source names the build took from the packets' reference snapshots."""
    spec = json.loads((site.root / "site" / "view-spec.json").read_text())
    return dict(spec["labels"]["resources"])


def _score_bands(site: Site) -> list[tuple[float, str]]:
    """The bands the build took from the packets' aggregation rules."""
    spec = json.loads((site.root / "site" / "view-spec.json").read_text())
    return [(b["min"], b["label"]) for b in spec["score_bands"]]


def test_list_page_explains_the_score_behind_an_info_button(page: Page, site: Site) -> None:
    """#19: the explanation sits behind an ⓘ on the Score column, plain summary first."""
    _open_list(page, site)
    explainer = page.locator("#explainer")
    expect(explainer).to_be_hidden()
    info = page.locator("th[data-column=inclusion_score__value]").get_by_role(
        "button", name="How to read the score"
    )
    expect(info).to_have_attribute("aria-expanded", "false")
    info.click()
    expect(explainer).to_be_visible()
    expect(info).to_have_attribute("aria-expanded", "true")
    expect(page).to_have_url(f"{site.url}/")  # opening it does not re-sort the table
    # The plain summary: what each band of the rule means, strongest first.
    bands = _score_bands(site)
    items = explainer.locator(".score-bands li")
    expect(items).to_have_count(len(bands))
    top, label = bands[0]
    expect(items.first).to_have_text(f"+{top:g} and above: {label}")
    for i, (_, label) in enumerate(bands):
        expect(items.nth(i)).to_contain_text(label)
    # The placeholder note is for a rule whose version says it is uncalibrated; the
    # packets' rule (1.0) does not.
    expect(explainer).not_to_contain_text("placeholders")
    # The maths stays one click further in.
    details = explainer.locator("details.explainer")
    expect(details.locator("summary")).to_have_text("How the score is calculated")
    details.locator("summary").click()
    expect(details).to_contain_text("tanh")
    expect(details).to_contain_text(site.meta["rule_version"])
    for slot in SPEC["classes"]["ScoreComponent"]["slots"]:
        expect(details.locator(f"dt[data-slot={slot['name']}]")).to_have_text(slot["title"])
        expect(details.locator(f"dd[data-slot={slot['name']}]")).to_have_text(slot["description"])
    info.click()
    expect(explainer).to_be_hidden()
    # It can also be closed from the guide itself, which hands focus back to the ⓘ.
    info.click()
    explainer.get_by_role("button", name="Close the score guide").click()
    expect(explainer).to_be_hidden()
    expect(info).to_have_attribute("aria-expanded", "false")
    expect(info).to_be_focused()


def test_the_score_info_button_is_there_on_a_phone(page: Page, site: Site) -> None:
    page.set_viewport_size({"width": 375, "height": 812})
    _open_list(page, site)
    info = page.get_by_role("button", name="How to read the score")
    expect(info).to_be_visible()
    info.click()
    expect(page.locator("#explainer .score-bands")).to_be_visible()


def test_the_score_table_explains_components_on_hover(page: Page, site: Site) -> None:
    page.goto(f"{site.url}/record.html?id={PACKET}")
    page.locator("details", has_text="How the score was computed").locator("summary").click()
    slots = {s["name"]: s for s in SPEC["classes"]["ScoreComponent"]["slots"]}
    header = page.locator("table.detail-table th", has_text="Source prior (q)")
    expect(header).to_have_attribute("title", slots["source_prior"]["description"])
    expect(header).to_have_class(re.compile(r"has-help"))
    assert header.evaluate("th => getComputedStyle(th).cursor") != "help"


def test_tabs_without_records_are_hidden(page: Page, site: Site) -> None:
    """Claim types without records yet (e.g. definitions, C002) get no tab."""
    assert "C002" not in site.meta["tab_counts"]
    _open_list(page, site)
    expect(page.locator("[role=tab][data-tab=C002]")).to_have_count(0)
    page.goto(f"{site.url}/?tab=C002")
    expect(page.locator("[role=tab][data-tab=C002]")).to_have_count(1)
    expect(page.locator(".empty")).to_have_text("No records match.")


def test_data_served_from_another_host(page: Page, external_data_site: Site) -> None:
    site = external_data_site
    requests: list[str] = []
    page.on("request", lambda request: requests.append(request.url))
    _open_list(page, site)
    page.wait_for_function("() => !!window.__meb")  # the list opens the database by itself
    page.goto(f"{site.url}/record.html?id={PACKET}")
    expect(page.locator("h1")).to_have_text(
        "“hyperargininemia” is an exact synonym of arginase deficiency (MONDO:0008814)"
    )
    record_files = [url for url in requests if "/records." in url]
    assert record_files and all(not url.startswith(site.url) for url in record_files)
    data_requests = [url for url in requests if "/evidence." in url]
    assert any(re.search(r"/evidence\.[0-9a-f]{12}\.sqlite\.png$", url) for url in data_requests), (
        data_requests
    )
    assert data_requests
    assert all(not url.startswith(site.url) for url in data_requests), data_requests


def _expected(site: Site, order: str, offset: int, where: str = "") -> list[str]:
    return _keys(
        site,
        f"SELECT key FROM records WHERE tab = 'C003' {where} ORDER BY {order} "
        f"LIMIT 50 OFFSET {offset}",
    )


def test_deep_pages_load_directly_and_cheaply(page: Page, big_site: Site) -> None:
    _open_list(page, big_site, "?tab=C003&page=50")
    order = "inclusion_score__value DESC, rowid DESC"
    assert _row_keys(page) == _expected(big_site, order, 49 * 50)
    synonyms = big_site.meta["tab_counts"]["C003"]
    assert synonyms >= 50 * 50
    expect(page.locator("#count")).to_contain_text(f"2,451–2,500 of {synonyms:,}")
    read = page.evaluate("async () => await window.__meb.bytesRead()")
    size = (big_site.root / "evidence.db").stat().st_size
    assert read < size * 0.1, f"page 50 read {read} of {size} bytes"


def test_next_and_previous_continue_from_the_page_shown(page: Page, big_site: Site) -> None:
    where = "AND review_status = 'unreviewed'"
    order = "subject_label ASC, rowid ASC"
    query = "?tab=C003&review_status=unreviewed&sort=subject_label&dir=asc"
    _open_list(page, big_site, query)
    next_page = page.get_by_role("button", name="Next →")
    previous = page.get_by_role("button", name="← Previous")
    for number in (2, 3):
        next_page.click()
        expect(page).to_have_url(re.compile(rf"page={number}"))
        expect(page.locator("body")).to_have_attribute("data-loading", "false")
        assert _row_keys(page) == _expected(big_site, order, (number - 1) * 50, where)
    previous.click()
    expect(page).to_have_url(re.compile(r"page=2"))
    expect(page.locator("body")).to_have_attribute("data-loading", "false")
    assert _row_keys(page) == _expected(big_site, order, 50, where)


# Records each query the list sends to the database, with its parameters.
RECORD_QUERIES = """
(() => {
  window.__queries = [];
  let handle;
  Object.defineProperty(window, "__meb", {
    configurable: true,
    get: () => handle,
    set: (h) => {
      const query = h.query;
      h.query = (sql, params = []) => {
        window.__queries.push([sql, params]);
        return query(sql, params);
      };
      handle = h;
    },
  });
})();
"""


def _plans(site: Site, queries: list[list[Any]]) -> list[str]:
    """SQLite's plan for each query, on the same index file the page reads."""
    conn = sqlite3.connect(site.root / "evidence.db")
    return [
        " / ".join(row[3] for row in conn.execute(f"EXPLAIN QUERY PLAN {sql}", params))
        for sql, params in queries
    ]


def test_a_rare_filter_sorted_by_another_column_reads_only_its_rows(
    page: Page, big_site: Site
) -> None:
    """A filter value few records have, sorted by a column other than the default, is
    read through the filter's index (its few rows, then sorted), never by walking the
    whole tab in the sort order to test each row: that read every synonym record and
    took ~20 s on the live site. The list names the index: left to itself, SQLite's
    choice depends on the index's statistics, and on the full index it walked the tab."""
    label = "has broad synonym"
    where = f"AND statement__predicate__label = '{label}'"
    order = "subject_label ASC, rowid ASC"
    expected = _expected(big_site, order, 0, where)
    synonyms = big_site.meta["tab_counts"]["C003"]
    rare = big_site.meta["filter_values"]["C003"]["statement__predicate__label"][label]
    assert rare == len(expected) == 50
    assert rare < 50 * synonyms / rare  # fewer rows than walking the sort (see rankSource)
    page.add_init_script(RECORD_QUERIES)
    query = f"?tab=C003&statement__predicate__label={quote(label)}&sort=subject_label&dir=asc"
    _open_list(page, big_site, query)
    expect(page.locator("body")).to_have_attribute("data-loading", "false")
    assert _row_keys(page) == expected
    queries = page.evaluate("window.__queries")
    pages = [q for q in queries if "FROM records" in q[0] and "__rank" in q[0]]
    assert pages, queries
    index = big_site.meta["filter_indexes"]["statement__predicate__label"]
    for sql, _ in pages:
        assert f'INDEXED BY "{index}"' in sql, sql
    for plan in _plans(big_site, pages):
        assert index in plan, plan


def _fts_keys(site: Site, match: str, order: str = "rowid") -> list[str]:
    return _keys(
        site,
        "SELECT key FROM records WHERE rowid IN "
        f"(SELECT rowid FROM search WHERE search MATCH ?) AND tab = 'C003' ORDER BY {order}",
        match,
    )


def test_search_with_a_filter_is_counted_and_paged_from_the_search_index(
    page: Page, big_site: Site
) -> None:
    _open_list(page, big_site, "?tab=C003&q=deficiency&review_status=unreviewed")
    expected = _fts_keys(big_site, '"deficiency"*')
    expect(page.locator("#count")).to_contain_text(f"of {len(expected):,} records")
    assert _row_keys(page) == expected[:50]
    page.get_by_role("button", name="Next →").click()
    expect(page).to_have_url(re.compile(r"page=2"))
    expect(page.locator("body")).to_have_attribute("data-loading", "false")
    assert _row_keys(page) == expected[50:100]


def test_two_filters_are_counted_without_reading_rows(page: Page, big_site: Site) -> None:
    _open_list(page, big_site, "?tab=C003&review_status=unreviewed&mondo_membership=CANDIDATE")
    n = len(
        _keys(
            big_site,
            "SELECT key FROM records WHERE tab = 'C003' AND "
            "review_status = 'unreviewed' AND mondo_membership = 'CANDIDATE'",
        )
    )
    expect(page.locator("#count")).to_contain_text(f"of {n:,} records")
    read = page.evaluate("async () => await window.__meb.bytesRead()")
    assert read < (big_site.root / "evidence.db").stat().st_size * 0.2


def test_a_broad_search_stays_in_the_default_order_and_says_so(page: Page, big_site: Site) -> None:
    _open_list(page, big_site, "?tab=C003&q=deficiency&sort=subject_label&dir=asc")
    expect(page.locator("#notice")).to_contain_text("can't be sorted by another column")
    assert _row_keys(page) == _fts_keys(big_site, '"deficiency"*')[:50]
    expect(page.locator("th[data-column=inclusion_score__value]")).to_have_attribute(
        "aria-sort", "descending"
    )


def test_a_narrow_search_can_be_sorted_by_any_column(page: Page, big_site: Site) -> None:
    conn = sqlite3.connect(big_site.root / "evidence.db")
    word = next(
        w
        for w in ("myasthenic", "argininemia", "peripartum", "seminoma", "lyase", "werner")
        if 0
        < conn.execute(
            "SELECT count(*) FROM records WHERE tab = 'C003' AND rowid IN "
            "(SELECT rowid FROM search WHERE search MATCH ?)",
            (f'"{w}"*',),
        ).fetchone()[0]
        <= 500
    )
    _open_list(page, big_site, f"?tab=C003&q={word}&sort=subject_label&dir=asc")
    expect(page.locator("#notice")).to_be_hidden()
    expected = _fts_keys(big_site, f'"{word}"*', "subject_label ASC, rowid ASC")
    assert _row_keys(page) == expected[:50]


def _sign_via_api(
    site: Site, record_id: str, outcome: str, token: str | None = None, rationale: str = ""
) -> dict[str, object]:
    """Another curator's sign-off, made through the service while this page is open."""
    import httpx

    record = httpx.get(f"{site.url}/api/records/{record_id}").json()["record"]
    history = httpx.get(f"{site.url}/api/records/{record_id}/decisions").json()["decisions"]
    response = httpx.post(
        f"{site.url}/api/records/{record_id}/sign-off",
        json={
            "seen_version": record["record_version"],
            "seen_rule_version": record["inclusion_score"]["rule_version"],
            "seen_decision": history[-1]["decision_id"] if history else None,
            "values": {"outcome": outcome, **({"rationale": rationale} if rationale else {})},
        },
        headers={"Authorization": f"Bearer {token or id_token()}"},
    )
    assert response.status_code == 201, response.text
    decision: dict[str, object] = response.json()["decision"]
    return decision


OMIM_CLAIM = "mondoai:pc/ff0cac646ed8"  # OMIM's synonym claim in PACKET


def _vote_via_api(
    site: Site, record_id: str, item: str, aspect: str, vote: str, token: str, note: str = ""
) -> None:
    """Another curator's vote on one part of a support (#45), made through the service."""
    import httpx

    record = httpx.get(f"{site.url}/api/records/{record_id}").json()["record"]
    response = httpx.post(
        f"{site.url}/api/records/{record_id}/votes",
        json={
            "seen_version": record["record_version"],
            "seen_rule_version": record["inclusion_score"]["rule_version"],
            "item": item,
            "aspect": aspect,
            "values": {"vote": vote, **({"note": note} if note else {})},
        },
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 201, response.text


def test_curators_agree_or_disagree_with_each_part_of_a_support(page: Page, site: Site) -> None:
    """#45 (slide 3): 👍 / 👎 on the mapping and on what the source asserts, in each box,
    with a tally, an optional note, and no effect on the record's review."""
    sandbox = id_token(sub="0009-0001-1754-9409", given_name="Sandbox", family_name="Curator")
    note = "OMIM's synonym is broad, not exact."
    _vote_via_api(site, PACKET, OMIM_CLAIM, "assertion", "disagree", sandbox, note)
    _logged_in(page)
    page.goto(f"{site.url}/record.html?id={PACKET_Q}")
    box = page.locator(f"#record [data-item='{OMIM_CLAIM}']")
    mapping = box.locator(".vote-row[data-aspect=mapping]")
    assertion = box.locator(".vote-row[data-aspect=assertion]")
    # Each part is a plain statement naming both terms, to agree or disagree with.
    expect(mapping.locator(".vote-statement")).to_have_text(
        "OMIM:207800 (argininemia) is an exact match for MONDO:0008814 (arginase deficiency)."
    )
    expect(assertion.locator(".vote-statement")).to_have_text(
        "OMIM says argininemia has exact synonym “hyperargininemia”."
    )
    # What the line says comes before the statements.
    summary = box.locator("xpath=ancestor::section[contains(@class, 'line')]").locator(
        ".line-summary"
    )
    assert summary.evaluate(
        "(s, q) => !!(s.compareDocumentPosition(q) & Node.DOCUMENT_POSITION_FOLLOWING)",
        mapping.element_handle(),
    )
    expect(assertion.locator(".vote-tally")).to_have_text("1 disagrees")
    expect(assertion).to_contain_text(note)
    expect(assertion).to_contain_text("Sandbox Curator")
    expect(mapping.locator(".vote-tally")).to_have_text("No votes yet")
    reviews = page.locator("#history li.decision").count()

    mapping.get_by_role("button", name="Agree", exact=True).click()
    expect(mapping.locator(".vote-tally")).to_have_text("1 agrees")
    expect(mapping.get_by_role("button", name="Agree", exact=True)).to_have_attribute(
        "aria-pressed", "true"
    )
    # A note can follow the click: it is saved as the curator's vote, with the note.
    mapping.get_by_role("button", name="Add a note").click()
    mapping.locator("textarea").fill("OMIM maps it exactly.")
    mapping.get_by_role("button", name="Save note").click()
    expect(mapping).to_contain_text("OMIM maps it exactly.")
    expect(mapping.locator(".vote-tally")).to_have_text("1 agrees")
    # Changing your mind replaces your vote; others' votes stand.
    assertion.get_by_role("button", name="Agree", exact=True).click()
    expect(assertion.locator(".vote-tally")).to_have_text("1 agrees, 1 disagrees")
    expect(assertion.get_by_role("button", name="Disagree", exact=True)).to_have_attribute(
        "aria-pressed", "false"
    )
    # Votes are not reviews of the statement.
    expect(page.locator("#history li.decision")).to_have_count(reviews)


def test_visitors_see_the_votes_but_cannot_vote(page: Page, site: Site) -> None:
    page.goto(f"{site.url}/record.html?id={PACKET_Q}")
    rows = page.locator(f"#record [data-item='{OMIM_CLAIM}'] .vote-row")
    expect(rows).to_have_count(2)
    expect(rows.locator(".vote-tally").first).to_be_visible()
    expect(rows.get_by_role("button")).to_have_count(0)


def test_a_curator_adds_a_paper_as_support_and_withdraws_it(page: Page, site: Site) -> None:
    """#44 (slide 2): "Add support: PMID", shown as reported in literature and confirmed
    by the curator's ORCID; the page shows the paper's title (from PubMed) as it is
    typed, so a mistyped PMID shows the wrong paper, or none."""
    asked = serve_pubmed(page)
    _logged_in(page)
    page.goto(f"{site.url}/record.html?id={PACKET_Q}")
    expect(page.locator("#history h2")).to_be_visible()
    reviews = page.locator("#history li.decision").count()
    form = page.locator("#record form.add-support")
    # It says plainly what is added (a paper, by its PubMed ID) and that it is for or
    # against this statement, and spells out the statement for each way it can point.
    expect(form.locator("summary")).to_have_text(
        "Add a paper (PubMed ID) that supports or disputes this statement"
    )
    form.locator("summary").click()
    expect(form.locator("[data-field=publication] .hint")).to_contain_text("e.g. 12345")
    direction = form.locator("fieldset[data-field=direction]")
    expect(direction.locator("legend")).to_have_text(
        re.compile(r"^Does the paper support or dispute this statement\?")
    )
    expect(direction.locator(".option-meanings li")).to_have_count(2)
    expect(direction.locator(".option-meanings li").first).to_contain_text(
        "The paper is evidence that"
    )
    expect(direction.locator(".option-meanings li").first).to_contain_text(
        page.locator("h1").inner_text().split(" is ")[0]  # the statement's own value
    )
    paper = form.get_by_role("textbox", name=re.compile(r"^PubMed ID"))
    paper.fill("999999999")
    expect(form.locator(".lookup-result")).to_have_text("No PubMed paper has this PMID.")
    paper.fill("12345")  # the prefix is optional
    expect(form.locator(".lookup-result")).to_have_text(PAPERS["12345"])
    assert "12345" in asked
    form.get_by_label("Supports", exact=True).check()
    form.get_by_role("textbox", name=re.compile(r"^Note")).fill("A case report of two siblings.")
    form.get_by_role("button", name="Add support", exact=True).click()

    box = page.locator("#record .added-support section.line.added")
    expect(box).to_have_count(1)
    expect(box.locator(".line-head")).to_contain_text("Reported in literature")
    expect(box.locator(".line-head .dir")).to_have_text("supports")
    expect(box.get_by_role("link", name="PMID:12345")).to_have_attribute(
        "href", "https://pubmed.ncbi.nlm.nih.gov/12345/"
    )
    expect(box).to_contain_text(PAPERS["12345"])
    expect(box).to_contain_text("Confirmed by Josiah Carberry")
    expect(box.get_by_role("link", name=re.compile("0000-0002-1825-0097"))).to_be_visible()
    expect(box).to_contain_text("A case report of two siblings.")
    expect(box).to_contain_text("Not counted in the score")
    # Not a review of the statement.
    expect(page.locator("#history li.decision")).to_have_count(reviews)

    box.get_by_role("button", name="Withdraw").click()
    expect(page.locator("#record .added-support section.line.added")).to_have_count(0)


def test_visitors_see_added_support_but_cannot_add_it(page: Page, site: Site) -> None:
    page.goto(f"{site.url}/record.html?id={PACKET_Q}")
    expect(page.locator("#record section.evidence")).to_be_visible()
    expect(page.locator("#record form.add-support")).to_have_count(0)


def test_curators_reviews_show_as_expert_support(page: Page, site: Site) -> None:
    """#43 (slide 1): a curator's current Agree is "expert knowledge" support, with their
    ORCID; a Disagree disputes. They are not in the score, which is mondo-ai's."""
    key = _unreviewed_key(page, site, skip={PACKET})
    sandbox = id_token(sub="0009-0001-1754-9409", given_name="Sandbox", family_name="Curator")
    _sign_via_api(site, key, "deferred")  # replaced next: only current reviews count
    _sign_via_api(site, key, "accepted", rationale="OMIM and Orphanet both list it.")
    _sign_via_api(site, key, "rejected", token=sandbox)
    page.goto(f"{site.url}/record.html?id={key}")
    experts = page.locator("#record section.evidence section.line.expert")
    expect(experts).to_have_count(2)
    agree = experts.filter(has_text="Josiah Carberry")
    head = agree.locator(".line-head")
    expect(head).to_contain_text("Expert knowledge")
    expect(head).to_contain_text(re.compile("supports", re.IGNORECASE))
    expect(agree.get_by_role("link", name="ORCID:0000-0002-1825-0097")).to_have_attribute(
        "href", "https://orcid.org/0000-0002-1825-0097"
    )
    expect(agree).to_contain_text("OMIM and Orphanet both list it.")
    expect(agree).to_contain_text("Not counted in the score")
    disagree = experts.filter(has_text="Sandbox Curator")
    expect(disagree.locator(".line-head")).to_contain_text(re.compile("disputes", re.IGNORECASE))
    # The sources' own boxes are still there, before the experts'.
    expect(page.locator("#record section.evidence section.line:not(.expert)").first).to_be_visible()


def test_a_deferral_is_not_expert_support(page: Page, site: Site) -> None:
    key = _unreviewed_key(page, site, skip={PACKET})
    _sign_via_api(site, key, "deferred")
    page.goto(f"{site.url}/record.html?id={key}")
    expect(page.locator("#history li.decision")).to_have_count(1)
    expect(page.locator("#record section.line.expert")).to_have_count(0)


def _unreviewed_key(page: Page, site: Site, skip: set[str]) -> str:
    """A record no test has signed off yet, from the first page of any tab."""
    for tab in site.meta["tab_counts"]:
        _open_list(page, site, f"?tab={tab}")
        for key in _row_keys(page):
            status = page.locator(f'tr[data-key="{key}"] td[data-column="review_status"]')
            if key not in skip and status.inner_text().strip().lower() == "unreviewed":
                return key
    raise AssertionError("no unreviewed record on the first page of any tab")


def _tab_of(site: Site, key: str) -> str:
    """The list query for the tab a record is on."""
    record = site.index.get(key)
    assert record is not None
    return f"?tab={record['claim_type']}"


def test_the_list_shows_sign_offs_made_after_the_build(page: Page, site: Site) -> None:
    """Curators in parallel see each other's decisions without waiting for a rebuild."""
    key = _unreviewed_key(page, site, skip={PACKET})
    _sign_via_api(site, key, "rejected")
    _open_list(page, site, _tab_of(site, key))
    status = page.locator(f'tr[data-key="{key}"] td[data-column="review_status"]')
    expect(status).to_have_attribute("data-live", "true")
    # The live status reads like any other: no "new" mark (#20); who and when is on hover.
    expect(status).to_have_text("Rejected")
    expect(status.locator(".live-mark")).to_have_count(0)
    expect(status).to_have_attribute("title", re.compile("Josiah Carberry"))


def test_a_decision_made_while_the_record_is_open_is_shown_before_signing(
    page: Page, site: Site
) -> None:
    key = _unreviewed_key(page, site, skip={PACKET})
    page.add_init_script(f"sessionStorage.setItem('meb.id_token', {json.dumps(id_token())})")
    page.goto(f"{site.url}/record.html?id={key}")
    form = page.locator("form.signoff-form")
    expect(form).to_be_visible()
    expect(page.locator("#history")).to_contain_text("No sign-offs yet.")
    _sign_via_api(site, key, "deferred")  # someone else, meanwhile
    form.get_by_label("Agree", exact=True).check()
    form.get_by_role("button", name="Record sign-off").click()
    message = page.locator(".form-message")
    expect(message).to_contain_text("deferred this record")
    expect(message).to_have_class(re.compile("error"))
    expect(page.locator("#history li.decision")).to_have_count(1)
    expect(page.locator('dd[data-column="review_status"]')).to_contain_text("Deferred")
    # Having seen it, the curator can add their own decision on top.
    form.get_by_role("button", name="Record sign-off").click()
    expect(message).to_have_text("Sign-off recorded.")
    expect(page.locator("#history li.decision")).to_have_count(2)
    expect(page.locator('dd[data-column="review_status"]')).to_contain_text("Accepted")


def test_a_replaced_review_stays_in_the_history_marked_as_replaced(page: Page, site: Site) -> None:
    """One review per person per record (#16): a change of mind replaces the review."""
    key = _unreviewed_key(page, site, skip={PACKET})
    first = _sign_via_api(site, key, "accepted")
    second = _sign_via_api(site, key, "rejected")
    assert second["replaces"] == first["decision_id"]
    page.goto(f"{site.url}/record.html?id={key}")
    entries = page.locator("#history li.decision")
    expect(entries).to_have_count(2)  # newest first
    expect(entries.nth(0)).not_to_have_class(re.compile("replaced"))
    expect(entries.nth(1)).to_have_class(re.compile("replaced"))
    expect(entries.nth(1).locator(".replaced-mark")).to_have_text("Replaced by a later review")
    expect(entries.nth(0).locator(".replaced-mark")).to_have_count(0)
    expect(page.locator('dd[data-column="review_status"]')).to_contain_text("Rejected")


def test_reviews_made_before_one_review_per_person_are_marked_replaced_too(
    page: Page, site: Site
) -> None:
    """Decisions from before #16 name no earlier review, but only the latest counts."""
    key = _unreviewed_key(page, site, skip={PACKET})
    first = _sign_via_api(site, key, "accepted")
    _sign_via_api(site, key, "rejected")
    log = site.root / "decisions.jsonl"
    old_style = [json.loads(line) for line in log.read_text().splitlines()]
    for decision in old_style:
        decision.pop("replaces", None)
    log.write_text("".join(json.dumps(d) + "\n" for d in old_style))
    page.goto(f"{site.url}/record.html?id={key}")
    entries = page.locator("#history li.decision")
    expect(entries).to_have_count(2)  # newest first
    expect(entries.nth(0)).not_to_have_class(re.compile("replaced"))
    expect(entries.nth(1)).to_have_class(re.compile("replaced"))
    expect(entries.nth(1)).to_contain_text("Replaced by a later review")
    expect(entries.nth(1).locator(".decision-title")).to_contain_text(
        str(first["curator"]["name"])  # type: ignore[index]
    )


def test_the_record_page_sums_up_each_curators_current_review(page: Page, site: Site) -> None:
    """With several reviewers, who currently says what, above the full history."""
    key = _unreviewed_key(page, site, skip={PACKET})
    sandbox = id_token(sub="0009-0001-1754-9409", given_name="Sandbox", family_name="Curator")
    _sign_via_api(site, key, "rejected")
    _sign_via_api(site, key, "accepted")  # Josiah Carberry changes his mind
    _sign_via_api(site, key, "rejected", token=sandbox)
    page.goto(f"{site.url}/record.html?id={key}")
    summary = page.locator("#history .current-reviews")
    expect(summary.locator("h3")).to_have_text("Current reviews")
    expect(summary.locator("li")).to_have_text(
        ["Agree (1): Josiah Carberry", "Disagree (1): Sandbox Curator"]
    )
    expect(page.locator("#history li.decision")).to_have_count(3)
    expect(page.locator('dd[data-column="review_status"]')).to_contain_text("Controversial")


def test_the_first_page_shows_without_reading_the_database(page: Page, site: Site) -> None:
    """The default view comes from first-page.json, so it is instant on any data host."""
    # What the database gives for the default view: the default tab by score rank.
    expected = _keys(
        site,
        "SELECT key FROM records WHERE tab = 'C003' "
        "ORDER BY __rank__inclusion_score__value DESC LIMIT 50",
    )
    count = f"1–{len(expected)} of {site.meta['tab_counts']['C003']:,} records"
    page.route(re.compile(r".*/data/evidence\.(db|sqlite\.png).*"), lambda route: route.abort())
    page.goto(f"{site.url}/")
    expect(page.locator("table.records tbody tr").first).to_be_visible()
    assert _row_keys(page) == expected
    expect(page.locator("#count")).to_have_text(count)


def test_other_views_still_come_from_the_database(page: Page, site: Site) -> None:
    _open_list(page, site)
    default = _row_keys(page)
    _open_list(page, site, "?q=sclerosis")
    keys = _row_keys(page)
    assert keys and keys != default
    expected = _keys(
        site,
        "SELECT key FROM records WHERE tab = ? AND rowid IN "
        "(SELECT rowid FROM search WHERE search MATCH ?) ORDER BY rowid LIMIT 50",
        "C003",  # the default tab
        '"sclerosis"*',
    )
    assert keys == expected


def test_rows_do_not_wait_for_the_sign_off_service(page: Page, site: Site) -> None:
    """A sleeping service (a free host waking up) must not hold back the table."""
    import time

    held: list[Route] = []
    page.route("**/api/decisions/recent*", lambda route: held.append(route))
    started = time.monotonic()
    page.goto(f"{site.url}/")
    expect(page.locator("table.records tbody tr").first).to_be_visible(timeout=3000)
    assert time.monotonic() - started < 3
    assert held, "the list should still ask the service for recent sign-offs"
    for route in held:
        route.fulfill(json={"statuses": {}})


def test_active_filters_stand_out_and_clear_in_one_click(page: Page, site: Site) -> None:
    _open_list(page, site, "?review_status=unreviewed&q=deficiency")
    control = page.locator("label.control:has(select[data-filter=review_status])")
    expect(control).to_have_class(re.compile(r"\bactive\b"))
    page.get_by_role("button", name="Clear all").click()
    expect(page).not_to_have_url(re.compile(r"review_status|q="))
    expect(page.locator("body")).to_have_attribute("data-loading", "false")
    expect(page.get_by_label("Search records")).to_have_value("")
    expect(page.get_by_role("button", name="Clear all")).to_have_count(0)


def test_a_filter_with_no_matches_still_shows_what_was_chosen(page: Page, site: Site) -> None:
    """A link may filter on a value this tab doesn't have; say so rather than show "Any"."""
    page.goto(f"{site.url}/?review_status=controversial")
    expect(page.locator("#count")).to_contain_text("of 0 records")
    select = page.locator("select[data-filter=review_status]")
    expect(select).to_have_value("controversial")
    expect(select.locator("option:checked")).to_contain_text("(0)")
    expect(page.locator("#count")).to_contain_text("of 0 records")


def _logged_in(page: Page) -> None:
    page.add_init_script(f"sessionStorage.setItem('meb.id_token', {json.dumps(id_token())})")


def test_quick_sign_off_buttons_only_for_logged_in_curators(page: Page, site: Site) -> None:
    _open_list(page, site)
    expect(page.locator("table.records th.actions-col")).to_have_count(0)
    _logged_in(page)
    _open_list(page, site)
    row = page.locator(f"tr[data-key='{PACKET}']")
    expect(row.get_by_role("button", name="Agree", exact=True)).to_have_attribute("title", MEANING)
    expect(row.get_by_role("button", name="Disagree", exact=True)).to_be_visible()
    expect(row.get_by_role("link", name="More sign-off options")).to_have_attribute(
        "href", f"{site.url}/record.html?id={PACKET_Q}#signoff"
    )


def test_quick_sign_off_from_the_table(page: Page, site: Site) -> None:
    """Agree with a record from the list: confirm, add a reason, and the row updates."""
    import httpx

    key = _unreviewed_key(page, site, skip={PACKET})
    _logged_in(page)
    _open_list(page, site, _tab_of(site, key))
    row = page.locator(f"tr[data-key='{key}']")
    row.get_by_role("button", name="Agree", exact=True).click()
    confirm = page.locator(f"tr.quick[data-key='{key}']")
    expect(confirm.locator(".quick-title")).to_contain_text(
        re.compile(r"^Agree: I agree that .+ \(MONDO:\d+\) .+ “.+”$")
    )
    expect(row.locator("td[data-column=review_status]")).to_contain_text("Unreviewed")  # not yet
    confirm.get_by_label("Rationale").fill("Listed in both sources.")
    confirm.get_by_role("button", name="Confirm").click()
    expect(confirm).to_have_count(0)
    status = row.locator("td[data-column=review_status]")
    expect(status).to_contain_text("Accepted")
    expect(status).to_have_attribute("data-live", "true")
    history = httpx.get(f"{site.url}/api/records/{key}/decisions").json()["decisions"]
    assert [(d["outcome"], d.get("rationale")) for d in history] == [
        ("accepted", "Listed in both sources.")
    ]


def test_quick_sign_off_can_be_cancelled(page: Page, site: Site) -> None:
    import httpx

    key = _unreviewed_key(page, site, skip={PACKET})
    _logged_in(page)
    _open_list(page, site, _tab_of(site, key))
    row = page.locator(f"tr[data-key='{key}']")
    row.get_by_role("button", name="Disagree", exact=True).click()
    page.locator(f"tr.quick[data-key='{key}']").get_by_role("button", name="Cancel").click()
    expect(page.locator(f"tr.quick[data-key='{key}']")).to_have_count(0)
    assert httpx.get(f"{site.url}/api/records/{key}/decisions").json()["decisions"] == []


def test_quick_sign_off_shows_a_decision_made_meanwhile(page: Page, site: Site) -> None:
    """Like the full form: another curator's decision is shown before yours is added."""
    key = _unreviewed_key(page, site, skip={PACKET})
    _logged_in(page)
    _open_list(page, site, _tab_of(site, key))
    row = page.locator(f"tr[data-key='{key}']")
    row.get_by_role("button", name="Disagree", exact=True).click()
    confirm = page.locator(f"tr.quick[data-key='{key}']")
    expect(confirm.get_by_role("button", name="Confirm")).to_be_enabled()
    _sign_via_api(site, key, "deferred")  # another curator, while the strip is open
    confirm.get_by_role("button", name="Confirm").click()
    expect(confirm).to_contain_text("deferred this record")
    expect(row.locator("td[data-column=review_status]")).to_contain_text("Deferred")
    confirm.get_by_role("button", name="Confirm").click()  # knowingly, on top
    expect(confirm).to_have_count(0)
    expect(row.locator("td[data-column=review_status]")).to_contain_text("Rejected")


def test_the_strip_says_what_was_decided_before(page: Page, site: Site) -> None:
    key = _unreviewed_key(page, site, skip={PACKET})
    _sign_via_api(site, key, "deferred")
    _logged_in(page)
    _open_list(page, site, _tab_of(site, key))
    page.locator(f"tr[data-key='{key}']").get_by_role("button", name="Agree", exact=True).click()
    expect(page.locator(f"tr.quick[data-key='{key}']")).to_contain_text(
        "Latest: Defer by Josiah Carberry"
    )


LINK = """async (value) => {
  const base = document.querySelector('script[type=module]').src.replace(/[^/]+$/, '');
  const m = await import(base + 'render.js');
  const spec = await (await fetch('view-spec.json')).json();
  return m.curieUrl(spec, value);
}"""


@pytest.mark.parametrize(
    ("value", "url"),
    [
        (
            "MONDO:0008814",
            "https://www.ebi.ac.uk/ols4/ontologies/mondo/classes/"
            "http%253A%252F%252Fpurl.obolibrary.org%252Fobo%252FMONDO_0008814",
        ),
        ("DOID:9278", "https://disease-ontology.org/?id=DOID:9278"),
        ("Orphanet:90", "https://www.orpha.net/ORDO/Orphanet_90"),
        ("OMIM:207800", "https://omim.org/entry/207800"),
        ("ORCID:0000-0002-1825-0097", "https://orcid.org/0000-0002-1825-0097"),
        ("ICD10CM:E72.21", "https://bioregistry.io/ICD10CM:E72.21"),  # not listed
        ("https://example.org/x", "https://example.org/x"),
        ("not an id", None),
    ],
)
def test_ids_link_straight_to_their_source(page: Page, site: Site, value: str, url: str) -> None:
    """#38: no detour through bioregistry.io for the sources config/links.yaml lists."""
    page.goto(f"{site.url}/record.html?id={PACKET}")
    expect(page.locator("#record h1")).to_be_visible()
    assert page.evaluate(LINK, value) == url


# Draws a score with the site's own modules, outside any record: for the cases the
# fixture packets do not have yet (disputing lines, lines that do not count).
DRAW = """async ([module, call, args]) => {
  const base = document.querySelector('script[type=module]').src.replace(/[^/]+$/, '');
  const m = await import(base + module);
  const spec = await (await fetch('view-spec.json')).json();
  const node = call === 'renderValue'
    ? m.renderValue(spec, m.slotAtPath(spec, ['inclusion_score']), args, 0, null)
    : m.evidenceMap(spec, args, { term: 'MONDO:0000001', termLabel: 'test disease' });
  node.id = 'drawn';
  document.querySelector('#record').prepend(node);
}"""


def _component(line: str, source: str, weight: float, **extra: object) -> dict[str, object]:
    return {
        "line_id": line,
        "kind": "concordance",
        "source": source,
        "direction": 1 if weight >= 0 else -1,
        "weight": weight,
        "cluster": source,
        "counted": True,
        **extra,
    }


SYNTHETIC_SCORE = {
    "value": 0.46,
    "band": "moderate support",
    "claim_prior": 0.0,
    "scaling": 2.0,
    "log_odds": 1.0,
    "components": [
        _component("el_doid", "infores:disease-ontology", 0.8),
        _component("el_ordo", "infores:orphanet", -0.3),
        _component(
            "el_omim",
            "infores:omim",
            0.5,
            cluster="infores:disease-ontology",
            counted=False,
            reason="Same independence cluster as Disease Ontology",
        ),
    ],
}


def test_the_verdict_shows_the_score_on_a_gauge(page: Page, site: Site) -> None:
    """Where the score sits from -1 (disputed) to +1 (supported), on the rule's bands."""
    record = site.index.get(PACKET)
    assert record is not None
    score = record["inclusion_score"]
    page.goto(f"{site.url}/record.html?id={PACKET}")
    gauge = page.locator(".verdict figure.gauge")
    expect(gauge).to_have_attribute("role", "img")
    label = gauge.get_attribute("aria-label") or ""
    assert f"{score['value']:.2f}" in label and score["band"] in label, label
    expect(gauge.locator(".gauge-band")).to_have_count(6)  # the rule's bands, both ways
    expect(gauge.locator(".gauge-band.current")).to_have_attribute("data-band", score["band"])
    left = gauge.locator(".gauge-marker").evaluate("m => parseFloat(m.style.left)")
    assert abs(left - (score["value"] + 1) * 50) < 0.5
    expect(page.locator(".verdict .lede")).to_contain_text("Supported by 2 independent sources")
    # Shown once: not again as a fact tile.
    expect(page.locator("dl.summary [data-column=inclusion_score__value]")).to_have_count(0)


def test_the_score_maths_draws_each_lines_contribution(page: Page, site: Site) -> None:
    record = site.index.get(PACKET)
    assert record is not None
    score = record["inclusion_score"]
    page.goto(f"{site.url}/record.html?id={PACKET}")
    maths = page.locator("#record details", has_text="How the score was computed")
    maths.locator("summary").click()
    chart = maths.locator("figure.contributions")
    expect(chart).to_be_visible()
    # The starting point, one bar per line, and the total.
    expect(chart.locator(".contribution")).to_have_count(len(score["components"]) + 2)
    expect(chart.locator(".contribution.prior")).to_contain_text(f"{score['claim_prior']:+.2f}")
    k = score["scaling"]
    widths = {}
    for component in score["components"]:
        row = chart.locator(f".contribution[data-line='{component['line_id']}']")
        expect(row).to_have_class(re.compile(r"\bpos\b"))
        expect(row).to_contain_text(_source_names(site)[component["source"]])
        expect(row).to_contain_text(f"{k * component['weight']:+.2f}")
        widths[component["line_id"]] = row.locator(".bar").evaluate(
            "b => b.getBoundingClientRect().width"
        )
    total = chart.locator(".contribution.total")
    expect(total).to_contain_text(f"{score['log_odds']:+.2f}")
    total_width = total.locator(".bar").evaluate("b => b.getBoundingClientRect().width")
    for component in score["components"]:  # bars to scale
        expected = k * component["weight"] / score["log_odds"]
        assert abs(widths[component["line_id"]] / total_width - expected) < 0.02
    expect(chart.locator("figcaption")).to_contain_text(f"{score['value']:.2f}")
    # The exact numbers are still there, as a table.
    expect(maths.locator("table.detail-table[data-class=ScoreComponent]")).to_be_visible()


def test_lines_that_dispute_or_do_not_count_are_drawn_apart(page: Page, site: Site) -> None:
    page.goto(f"{site.url}/record.html?id={PACKET}")
    expect(page.locator("h1")).to_be_visible()
    page.evaluate(DRAW, ["render.js", "renderValue", SYNTHETIC_SCORE])
    chart = page.locator("#drawn figure.contributions")
    expect(chart.locator(".contribution[data-line=el_doid]")).to_have_class(re.compile(r"\bpos\b"))
    disputing = chart.locator(".contribution[data-line=el_ordo]")
    expect(disputing).to_have_class(re.compile(r"\bneg\b"))
    expect(disputing).to_contain_text("-0.60")
    left = chart.locator(".contribution[data-line=el_omim]")
    expect(left).to_have_class(re.compile(r"\bnot-counted\b"))
    expect(left).to_contain_text("Same independence cluster as Disease Ontology")
    expect(chart.locator(".contribution.total")).to_contain_text("+1.00")
    # A disputing bar runs left of zero, a supporting one right of it.
    zero = chart.locator(".contribution[data-line=el_doid] .bar").evaluate(
        "b => b.getBoundingClientRect().left"
    )
    right = disputing.locator(".bar").evaluate("b => b.getBoundingClientRect().right")
    assert abs(right - zero) < 1.5


def test_the_evidence_starts_with_a_map_of_its_sources(page: Page, site: Site) -> None:
    record = site.index.get(PACKET)
    assert record is not None
    page.goto(f"{site.url}/record.html?id={PACKET}")
    evidence = page.locator("#record .evidence")
    graph = evidence.locator("figure.evidence-map")
    expect(graph).to_be_visible()
    assert evidence.evaluate(
        "s => s.querySelector('h2').nextElementSibling.matches('figure.evidence-map')"
    )
    # What the sources support is the statement (the synonym), not the Mondo term.
    hub = graph.locator(".map-hub")
    expect(hub.locator(".map-origin")).to_have_text("Statement")
    expect(hub.locator(".map-label")).to_have_text(page.locator("h1").inner_text())
    expect(hub).to_contain_text("MONDO:0008814")
    expect(graph.locator(".map-branch")).to_have_count(2)
    expect(graph.locator(".map-branch.dir-pos")).to_have_count(2)
    expect(graph.locator("figcaption")).to_have_text(
        "2 independent sources support this statement; none dispute it."
    )
    # Each source links to its evidence below.
    for component in record["inclusion_score"]["components"]:
        link = graph.locator(f"a[href='#line-{component['line_id']}']")
        expect(link).to_have_count(1)
        link.click()
        # Line ids hold ":" and "/", so not a #id selector.
        expect(page.locator(f"[id='line-{component['line_id']}']")).to_be_in_viewport()


def test_the_map_groups_dependent_sources_and_shows_disputes(page: Page, site: Site) -> None:
    page.goto(f"{site.url}/record.html?id={PACKET}")
    expect(page.locator("h1")).to_be_visible()
    page.evaluate(DRAW, ["charts.js", "evidenceMap", SYNTHETIC_SCORE["components"]])
    graph = page.locator("#drawn")
    expect(graph.locator(".map-hub")).to_contain_text("test disease")
    cluster = graph.locator(".map-cluster")
    expect(cluster).to_have_count(1)  # Disease Ontology and OMIM count once
    expect(cluster.locator(".map-node")).to_have_count(2)
    expect(cluster).to_contain_text("count once")
    expect(graph.locator(".map-node.not-counted")).to_contain_text("OMIM")
    expect(graph.locator(".map-branch.dir-neg")).to_contain_text("Orphanet Rare Disease Ontology")
    expect(graph.locator(".map-branch.dir-neg")).to_contain_text("disputes")
    expect(graph.locator("figcaption")).to_have_text(
        "1 independent source supports this statement; 1 disputes it."
    )


HEADING = """async (record) => {
  const base = document.querySelector('script[type=module]').src.replace(/[^/]+$/, '');
  const m = await import(base + 'render.js');
  const spec = await (await fetch('view-spec.json')).json();
  const h = document.createElement('h1');
  h.append(...m.recordHeading(spec, record));
  return { text: h.textContent, links: h.querySelectorAll('a').length };
}"""


def test_the_heading_falls_back_to_the_statement_text(page: Page, site: Site) -> None:
    """The template (with the Mondo id as a link) when it can be filled, else the
    packet's own sentence, else the record id."""
    record = site.index.get(PACKET)
    assert record is not None
    page.goto(f"{site.url}/record.html?id={PACKET}")
    expect(page.locator("h1")).to_be_visible()
    full = page.evaluate(HEADING, record)
    assert full["links"] == 1 and full["text"].startswith("“hyperargininemia” is an exact synonym")
    unlabelled = {**record, "subject_label": None, "statement": {**record["statement"]}}
    unlabelled["statement"]["statement_text"] = "arginase deficiency has exact synonym 'X'"
    assert page.evaluate(HEADING, unlabelled)["text"] == "arginase deficiency has exact synonym 'X'"
    bare = {**unlabelled, "statement": {**unlabelled["statement"], "statement_text": None}}
    assert page.evaluate(HEADING, bare)["text"] == PACKET


@pytest.mark.parametrize("path", ["", f"record.html?id={PACKET}"])
def test_the_header_names_the_browser_beside_the_mondo_logo(
    page: Page, site: Site, path: str
) -> None:
    page.goto(f"{site.url}/{path}")
    brand = page.locator("header.top .brand")
    expect(brand).to_have_text("Mondo Evidence Browser")
    logo = brand.locator(".brand-mark")
    expect(logo).to_be_visible()
    mask = logo.evaluate(
        "e => getComputedStyle(e).maskImage || getComputedStyle(e).webkitMaskImage"
    )
    assert "mondo-logo.svg" in mask
    status = page.request.get(re.sub(r'^url\("?|"?\)$', "", mask)).status
    assert status == 200
    icon = page.locator("link[rel=icon]")
    assert page.request.get(icon.evaluate("e => e.href")).status == 200


def test_the_sign_offs_are_headed_review_history(page: Page, site: Site) -> None:
    page.goto(f"{site.url}/record.html?id={PACKET}")
    expect(page.locator("#history h2")).to_have_text("Review history")


def test_clearing_the_search_box_shows_every_record_again(page: Page, site: Site) -> None:
    """The box's own clear button (or deleting the text) undoes the search, like Clear all."""
    total = site.meta["tab_counts"]["C003"]
    _open_list(page, site, "?q=arginase")
    count = page.locator("#count")
    expect(count).not_to_contain_text(f"of {total} records")
    box = page.locator("input[name=q]")
    box.fill("")  # what the clear button does: empty the box, firing an input event
    expect(page).not_to_have_url(re.compile(r"q=arginase"))
    expect(page.locator("body")).to_have_attribute("data-loading", "false")
    expect(count).to_contain_text(f"of {total} records")
    expect(box).to_have_value("")


SHOWN = """() => {
  const rec = document.querySelector('#record').cloneNode(true);
  rec.querySelectorAll('.raw-record').forEach((e) => e.remove());
  const quoted = [...rec.querySelectorAll('.raw-inline')].map((e) => e.textContent);
  rec.querySelectorAll('.raw-inline').forEach((e) => e.remove());
  const hover = [...rec.querySelectorAll('[title]')].map((e) => e.getAttribute('title'));
  return { text: rec.textContent, hover: hover.join(' '), quoted };
}"""


def _leaves(node: object, path: str = "") -> list[tuple[str, object]]:
    """Every scalar in a packet, with its path."""
    if isinstance(node, dict):
        return [leaf for k, v in node.items() for leaf in _leaves(v, f"{path}.{k}" if path else k)]
    if isinstance(node, list):
        return [leaf for v in node for leaf in _leaves(v, f"{path}[]")]
    return [] if node is None or node == "" else [(path, node)]


def _as_shown(value: object) -> set[str]:
    """How the page writes a scalar: render.js's renderScalar and formatNumber."""
    if isinstance(value, bool):
        return {"yes" if value else "no"}
    if isinstance(value, int | float):
        return {str(int(value)) if float(value).is_integer() else f"{round(value, 3):g}"}
    titles = {
        o["title"] for options in SPEC["enums"].values() for o in options if o["value"] == value
    }
    return {str(value)} | titles


FIXTURE_PACKETS = [
    json.loads(line)
    for line in (Path(__file__).parent.parent / "fixtures" / "packets_000.jsonl").open()
]


@pytest.mark.parametrize("packet", FIXTURE_PACKETS, ids=lambda p: p["id"])
def test_every_data_element_is_on_the_record_page(
    page: Page, site: Site, packet: dict[str, Any]
) -> None:
    """Nico (SPEC.md section 2): the UI shows every data element somewhere. Every value
    in the packet is on its record page, outside the "Raw record" dump, and none as raw
    JSON. A name shown for an id (a predicate's words, a source's name) keeps the id on
    hover.

    The one exception is the packet's top-level type: the record is typed as the
    browser's subclass of it (BrowserRecord is_a EvidencePacket), which says nothing to
    a curator."""
    assert packet["type"] == "EvidencePacket"
    page.goto(f"{site.url}/record.html?id={quote(packet['id'], safe='')}")
    expect(page.locator("#record h1")).to_be_visible()
    shown = page.evaluate(SHOWN)
    assert shown["quoted"] == []
    missing = [
        (path, value)
        for path, value in _leaves(packet)
        if path != "type"
        and not any(form in shown["text"] or form in shown["hover"] for form in _as_shown(value))
    ]
    assert missing == [], "\n".join(f"{p} = {v!r}" for p, v in missing)
    # Predicates are shown as words; their codes too, where they belong (not only by
    # chance elsewhere on the page, e.g. in the rules).
    details = page.locator("#record details.fold", has_text="Record details")
    expect(details).to_contain_text(packet["statement"]["predicate"]["code"])
    boxes = page.locator("#record section.evidence section.line:not(.expert)")
    for i, line in enumerate(packet["statement"]["has_evidence_lines"]):
        for item in line["has_evidence_items"]:
            if "predicate" in item:
                expect(boxes.nth(i)).to_contain_text(item["predicate"]["code"])


SANDBOX_REVIEWER = id_token(sub="0009-0001-1754-9409", given_name="Sandbox", family_name="Curator")


def test_a_reviewer_keeps_a_profile_that_their_reviews_are_recorded_with(
    page: Page, site: Site
) -> None:
    """#65: a profile linked to the reviewer's ORCID: their perspective from a list and
    their specialties picked from Mondo by name or id. The sign-off form no longer asks
    for a perspective; it says which profile the review is recorded with."""
    page.add_init_script(f"sessionStorage.setItem('meb.id_token', {json.dumps(SANDBOX_REVIEWER)})")
    page.goto(f"{site.url}/record.html?id={PACKET_Q}")
    signoff = page.locator("#signoff")
    expect(signoff.locator("form.signoff-form")).to_be_visible()
    expect(signoff.locator("[data-field=perspective]")).to_have_count(0)
    expect(signoff.locator(".profile-note")).to_contain_text("no reviewer profile")
    page.locator("#who").get_by_role("link", name="Your profile").click()
    expect(page).to_have_url(re.compile(r"/profile\.html$"))
    expect(page.locator("h1")).to_have_text("Your reviewer profile")
    form = page.locator("form.profile-form")
    expect(form).to_be_visible()
    form.get_by_label("Clinician", exact=True).check()
    picker = form.locator("[data-field=specialties]")
    search = picker.get_by_role("searchbox", name="Search Mondo terms")
    # By name: the release's terms, from the index.
    search.fill("arginase")
    picker.get_by_role("button", name="arginase deficiency (MONDO:0008814)").click()
    # By id.
    search.fill("MONDO:0006861")
    picker.get_by_role("button", name="myeloid sarcoma (MONDO:0006861)").click()
    # Obsolete terms are not offered.
    search.fill("obsolete")
    expect(picker.locator(".term-suggestions")).to_contain_text("No Mondo term matches")
    chosen = picker.locator(".picked li")
    expect(chosen).to_have_count(2)
    chosen.filter(has_text="myeloid sarcoma").get_by_role(
        "button", name=re.compile("Remove")
    ).click()
    expect(chosen).to_have_count(1)
    with page.expect_request("**/api/profile") as request:
        form.get_by_role("button", name="Save profile").click()
    sent = request.value.post_data_json
    assert sent is not None
    assert sent["values"] == {
        "perspective": "clinician",
        "specialties": ["MONDO:0008814"],
    }
    expect(form.locator(".form-message")).to_have_text("Profile saved.")

    # Kept: the page shows it again, and the sign-off panel says it.
    page.reload()
    expect(form.get_by_label("Clinician", exact=True)).to_be_checked()
    # Opened directly (no page to go back to), it has no welcome, nor a stray "null".
    expect(page.locator("#profile .welcome")).to_have_count(0)
    expect(page.locator("#profile")).not_to_contain_text("null")
    # When it was saved, in words.
    expect(page.locator("#profile .updated")).to_have_text(
        re.compile(r"^Last saved \d{1,2} \w{3} \d{4}, \d\d:\d\d UTC\.$")
    )
    expect(picker.locator(".picked li")).to_have_count(1)
    expect(picker.locator(".picked")).to_contain_text("arginase deficiency")
    page.goto(f"{site.url}/record.html?id={PACKET_Q}")
    note = page.locator("#signoff .profile-note")
    expect(note).to_contain_text("Clinician")
    expect(note).to_contain_text("arginase deficiency")
    expect(note.get_by_role("link", name="Edit your profile")).to_have_attribute(
        "href", "profile.html"
    )


def test_visitors_are_asked_to_log_in_for_a_profile(page: Page, site: Site) -> None:
    page.goto(f"{site.url}/profile.html")
    expect(page.locator("#profile")).to_contain_text("Log in with ORCID")
    expect(page.locator("form.profile-form")).to_have_count(0)
