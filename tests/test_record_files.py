"""The published records: small files, so a record page needs no database."""

from __future__ import annotations

import gzip
import json
import re
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from mondo_evidence_browser.build import build
from mondo_evidence_browser.decisions import DecisionLog
from mondo_evidence_browser.index import EvidenceIndex
from mondo_evidence_browser.lookup import SHARD_WIDTH, shard_of
from tests.test_build import OLD_ID, _old_decision, config


def _site_config(root: Path) -> dict[str, Any]:
    result: dict[str, Any] = json.loads((root / "site" / "config.json").read_text())
    return result


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("built")
    build(config(root))
    return root


def test_every_record_is_published_in_the_file_its_id_names(built: Path) -> None:
    records = _site_config(built)["records"]
    assert records["shard_width"] == SHARD_WIDTH
    assert re.fullmatch(r"data/records\.[0-9a-f]{12}/", records["url"])
    folder = built / "site" / records["url"]
    published = {}
    for path in folder.iterdir():
        shard = json.loads(gzip.decompress(path.read_bytes()))
        for key, record in shard.items():
            assert path.name == f"{shard_of(key)}.json.gz"
            published[key] = record
    index = EvidenceIndex(built / "var" / "evidence.db")
    keys = [key for (key,) in index.conn.execute("SELECT key FROM records")]
    assert len(keys) == 24
    assert published == {key: index.get(key) for key in keys}


def test_the_published_database_leaves_the_records_out(built: Path) -> None:
    """They are most of its size; the local index, which the local service reads, keeps them."""

    def tables(path: Path) -> dict[str, int]:
        conn = sqlite3.connect(path)
        names = [n for (n,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
        return {n: conn.execute(f'SELECT count(*) FROM "{n}"').fetchone()[0] for n in names}

    local = tables(built / "var" / "evidence.db")
    published_db = built / "site" / _site_config(built)["db"]["url"]
    published = tables(published_db)
    assert local.pop("record_json") == 24
    # SQLite's own statistics lose the dropped table's row; everything else is the same.
    local.pop("sqlite_stat1")
    published.pop("sqlite_stat1")
    assert published == local
    # Really gone, not left behind as free pages.
    conn = sqlite3.connect(published_db)
    assert conn.execute("PRAGMA freelist_count").fetchone() == (0,)
    assert conn.execute("PRAGMA page_size").fetchone() == (4096,)
    # Rows keep their ids: the default order, and the search index, are by row id.
    rows = "SELECT rowid, key FROM records ORDER BY rowid"
    kept = sqlite3.connect(built / "var" / "evidence.db").execute(rows).fetchall()
    assert conn.execute(rows).fetchall() == kept


def test_record_files_are_named_by_content(built: Path, tmp_path: Path) -> None:
    """Browsers cache by URL: changed records get a new one, unchanged records keep theirs."""

    def url(root: Path, **overrides: Any) -> str:
        build(config(root, **overrides))
        return str(_site_config(root)["records"]["url"])

    first = _site_config(built)["records"]["url"]
    assert url(tmp_path / "same") == first
    log = DecisionLog(tmp_path / "signed" / "decisions.jsonl")
    log.append(_old_decision("dec_old", OLD_ID, "hyperargininemia"))
    assert url(tmp_path / "signed", decisions_path=log.path) != first


def test_record_files_go_with_the_data_to_another_host(tmp_path: Path) -> None:
    base = "https://data.example.org/meb/"
    build(config(tmp_path, data_url=base, data_dir=tmp_path / "data-out"))
    url = _site_config(tmp_path)["records"]["url"]
    assert url.startswith(base)
    assert list((tmp_path / "data-out" / url.removeprefix(base)).glob("*.json.gz"))
