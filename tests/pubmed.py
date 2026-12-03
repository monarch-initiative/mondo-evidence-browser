"""A stand-in for PubMed's document summaries (NCBI E-utilities esummary), for tests.

PubMed is an external system: the record page asks it for a paper's title while a
curator types a PMID (#44). Browser tests answer those requests at the HTTP transport
(Playwright's ``page.route``) in PubMed's own JSON shape; the page's lookup code runs
for real.
"""

import json
from urllib.parse import parse_qs, urlparse

from playwright.sync_api import Page, Route

ESUMMARY = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi"

PAPERS = {"12345": "Arginase deficiency in two siblings."}


def _summary(uid: str) -> dict[str, object]:
    """PubMed's answer for one PMID: its summary, or the error it gives for no paper."""
    if uid in PAPERS:
        found: dict[str, object] = {"uid": uid, "title": PAPERS[uid], "source": "J Test"}
        return {"result": {"uids": [uid], uid: found}}
    return {"result": {"uids": [uid], uid: {"uid": uid, "error": "cannot get document summary"}}}


def serve_pubmed(page: Page) -> list[str]:
    """Answer the page's PubMed lookups; returns the PMIDs it was asked for."""
    asked: list[str] = []

    def handle(route: Route) -> None:
        query = parse_qs(urlparse(route.request.url).query)
        assert query["db"] == ["pubmed"] and query["retmode"] == ["json"]
        uid = query["id"][0]
        asked.append(uid)
        route.fulfill(
            status=200,
            content_type="application/json",
            headers={"Access-Control-Allow-Origin": "*"},
            body=json.dumps({"header": {"type": "esummary"}, **_summary(uid)}),
        )

    page.route(f"{ESUMMARY}?**", handle)
    return asked
