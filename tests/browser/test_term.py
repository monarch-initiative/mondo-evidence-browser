"""The term page: every evidence record about one Mondo term, at a stable URL."""

import re
import sqlite3
from urllib.parse import quote

import pytest
from playwright.sync_api import Page, expect

from mondo_evidence_browser.index import EvidenceIndex
from mondo_evidence_browser.viewspec import build_view_spec
from tests.browser.conftest import Site
from tests.browser.test_ui import PACKET, _sign_via_api

pytestmark = pytest.mark.browser

SPEC = build_view_spec()
TERM_COLUMNS = {
    c["name"]
    for c in SPEC["columns"]
    if c["path"] in (SPEC["roles"]["term"], SPEC["roles"]["term_label"])
}


def _query(site: Site, sql: str, *params: object) -> list[tuple[object, ...]]:
    return list(sqlite3.connect(site.root / "evidence.db").execute(sql, params))


def _busiest_term(site: Site) -> str:
    """The term with the most records in the fixtures, in more than one tab if any."""
    rows = _query(
        site,
        "SELECT statement__subject FROM records GROUP BY 1 "
        "ORDER BY count(DISTINCT tab) DESC, count(*) DESC, 1 LIMIT 1",
    )
    return str(rows[0][0])


def _open_term(page: Page, site: Site, term: str) -> None:
    page.goto(f"{site.url}/term.html?id={quote(term)}")
    expect(page.locator("body")).to_have_attribute("data-loading", "false")


def test_the_term_page_lists_the_terms_records_by_tab(page: Page, site: Site) -> None:
    term = _busiest_term(site)
    label = _query(site, "SELECT subject_label FROM records WHERE statement__subject = ?", term)[0][
        0
    ]
    _open_term(page, site, term)
    heading = page.locator("main h1")
    expect(heading).to_contain_text(str(label))
    expect(heading).to_contain_text(term)
    expect(page).to_have_title(f"{label} ({term})")
    by_tab: dict[str, set[str]] = {}
    for key, tab in _query(site, "SELECT key, tab FROM records WHERE statement__subject = ?", term):
        by_tab.setdefault(str(tab), set()).add(str(key))
    for value in SPEC["tabs"]["values"]:
        tab = value["value"]
        if not site.meta["tab_counts"].get(tab):
            expect(page.locator(f'section.term-tab[data-tab="{tab}"]')).to_have_count(0)
            continue
        section = page.locator(f'section.term-tab[data-tab="{tab}"]')
        expect(section.locator("h2")).to_contain_text(value["title"])
        keys = section.locator("tr[data-key]").evaluate_all("rows => rows.map(r => r.dataset.key)")
        assert set(keys) == by_tab.get(tab, set()), tab
        if not by_tab.get(tab):
            expect(section).to_contain_text("None")
    first = next(iter(next(v for v in by_tab.values() if v)))
    link = page.locator(f'tr[data-key="{first}"] a.view-evidence')
    expect(link).to_have_attribute("href", f"record.html?id={quote(first, safe='')}")


def test_the_term_page_leaves_out_the_terms_own_columns(page: Page, site: Site) -> None:
    _open_term(page, site, _busiest_term(site))
    shown = set(
        page.locator("th[data-column]").evaluate_all(
            "headers => headers.map(h => h.dataset.column)"
        )
    )
    assert shown and not shown & TERM_COLUMNS
    # Nor what each row's sentence says (#24): the predicate and the value.
    assert shown == {c["name"] for c in SPEC["columns"]} - set(SPEC["term_page"]["covered"])


def test_each_row_says_its_statement_and_its_verdict(page: Page, site: Site) -> None:
    """#24: each row reads as its statement without the subject, which is the page's
    term, and the plain-language verdict line from the record page under it."""
    index = EvidenceIndex(site.root / "evidence.db")
    term = str(_query(site, "SELECT statement__subject FROM records WHERE key = ?", PACKET)[0][0])
    _open_term(page, site, term)
    record = index.get(PACKET)
    assert record is not None
    row = page.locator(f'tr[data-key="{PACKET}"]')
    expect(row.locator(".term-sentence")).to_have_text("“hyperargininemia” is an exact synonym")
    expect(row.locator(".term-verdict")).to_have_text(record["inclusion_score"]["summary"])
    # A mapping names what the term maps to, by name and id.
    (mapping,) = _query(
        site,
        "SELECT key FROM records WHERE statement__subject = ? AND tab = 'C006' LIMIT 1",
        term,
    )[0]
    mapped = index.get(str(mapping))
    assert mapped is not None
    expect(page.locator(f'tr[data-key="{mapping}"] .term-sentence')).to_have_text(
        f"is an exact match to {mapped['object_label']} ({mapped['statement']['object']})"
    )


def test_the_term_page_links_out_to_the_term(page: Page, site: Site) -> None:
    term = _busiest_term(site)
    _open_term(page, site, term)
    out = page.locator("main h1 a")
    expect(out).to_have_text(term)
    expect(out).to_have_attribute(
        "href",
        "https://www.ebi.ac.uk/ols4/ontologies/mondo/classes/"
        f"http%253A%252F%252Fpurl.obolibrary.org%252Fobo%252FMONDO_{term.split(':')[1]}",
    )


def test_a_term_without_records(page: Page, site: Site) -> None:
    _open_term(page, site, "MONDO:9999999")
    expect(page.locator("main")).to_contain_text("No evidence records for MONDO:9999999")
    expect(page.locator("section.mondo-only")).to_have_count(0)


def test_the_term_page_lists_mondo_synonyms_no_record_backs(page: Page, site: Site) -> None:
    """#23: under the records, the term's Mondo synonyms that no evidence record has,
    each said as the rows are."""
    _open_term(page, site, "MONDO:0008814")
    section = page.locator("section.mondo-only")
    expect(section.locator("h2")).to_contain_text("In Mondo, no evidence record")
    expect(section.locator(".term-sentence")).to_have_text(
        ["“Arginase-1 Deficiency” is an exact synonym"]
    )
    # The same text backed under another scope is still listed under this one.
    _open_term(page, site, "MONDO:0004976")
    expect(page.locator("section.mondo-only .term-sentence")).to_have_text(
        ["“Charcot disease” is a related synonym"]
    )


def test_a_term_with_no_records_still_lists_its_mondo_synonyms(page: Page, site: Site) -> None:
    _open_term(page, site, "MONDO:0004910")
    expect(page.locator("main")).to_contain_text("No evidence records for MONDO:0004910")
    sentences = page.locator("section.mondo-only .term-sentence")
    expect(sentences.filter(has_text="“floppy mitral valve” is an exact synonym")).to_have_count(1)
    expect(page.locator("section.term-tab")).to_have_count(0)


def test_record_pages_and_the_list_link_the_mondo_term_to_its_page(page: Page, site: Site) -> None:
    term = str(_query(site, "SELECT statement__subject FROM records WHERE key = ?", PACKET)[0][0])
    page.goto(f"{site.url}/record.html?id={PACKET}")
    link = page.locator("#record h1 a", has_text=term)
    expect(link).to_have_attribute("href", f"term.html?id={quote(term)}")
    page.goto(f"{site.url}/")
    expect(page.locator("body")).to_have_attribute("data-loading", "false")
    cell = page.locator(f'tr[data-key="{PACKET}"] td[data-column="statement__subject"] a')
    expect(cell).to_have_attribute("href", f"term.html?id={quote(term)}")
    cell.click()
    expect(page.locator("main h1")).to_contain_text(term)


def test_the_term_page_shows_sign_offs_made_after_the_build(page: Page, site: Site) -> None:
    term = _busiest_term(site)
    key = str(
        _query(
            site,
            "SELECT key FROM records WHERE statement__subject = ? AND review_status = 'unreviewed' "
            "AND key != ? LIMIT 1",
            term,
            PACKET,
        )[0][0]
    )
    _sign_via_api(site, key, "deferred")
    _open_term(page, site, term)
    status = page.locator(f'tr[data-key="{key}"] td[data-column="review_status"]')
    expect(status).to_contain_text("Deferred")
    expect(status).to_have_attribute("data-live", "true")


def test_the_term_page_reads_lazily_and_caps_long_lists(page: Page, big_site: Site) -> None:
    term = _busiest_term(big_site)
    count_sql = "SELECT tab, count(*) FROM records WHERE statement__subject = ? GROUP BY tab"
    totals = {str(tab): int(str(n)) for tab, n in _query(big_site, count_sql, term)}
    assert any(n > 200 for n in totals.values())
    _open_term(page, big_site, term)
    # Each tab shows at most 200 rows, and links to the list for the rest.
    expect(page.locator("tr[data-key]")).to_have_count(sum(min(n, 200) for n in totals.values()))
    for tab, total in totals.items():
        section = page.locator(f'section.term-tab[data-tab="{tab}"]')
        expect(section.locator("tr[data-key]")).to_have_count(min(total, 200))
        more = section.locator("a.term-more")
        if total > 200:
            expect(more).to_contain_text(f"{total:,}")
            expect(more).to_have_attribute("href", f"index.html?tab={tab}&q={quote(term, safe='')}")
        else:
            expect(more).to_have_count(0)
    read = page.evaluate("async () => await window.__meb.bytesRead()")
    size = (big_site.root / "evidence.db").stat().st_size
    assert read < size * 0.2, f"read {read} of {size} bytes"


def test_term_page_rows_link_only_to_their_evidence(page: Page, site: Site) -> None:
    term = _busiest_term(site)
    _open_term(page, site, term)
    row = page.locator("tr[data-key]").first
    key = row.get_attribute("data-key")
    hrefs = row.locator("a").evaluate_all("links => links.map(a => a.getAttribute('href'))")
    assert key is not None
    assert hrefs == [f"record.html?id={quote(key, safe='')}"]
    row.locator("td[data-column=sources]").click()
    expect(page).to_have_url(re.compile(r"term\.html"))
