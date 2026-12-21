"""The full records, published as small static files beside the database.

A record page shows one record. Read from the published database, that took about ten
range requests of one file of hundreds of MB, which a static host can be slow to first
reach after a deploy. So the build writes the records into gzipped JSON files, each a
map of record id to record, chosen by a hash of the id as the sign-off service's lookups
are (:func:`~mondo_evidence_browser.lookup.shard_of`), and leaves them out of the
published database. A record page, or an expanded list row, reads one such file.

The local index keeps the records: the service (``just serve``) reads and updates them.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import shutil
import sqlite3
import zlib
from itertools import groupby
from pathlib import Path

from mondo_evidence_browser.lookup import shard_of


def write_record_files(index_path: Path, data_dir: Path) -> str:
    """Write every record of an index into ``data_dir/records.<digest>/``.

    The folder is named by its content, so browsers and CDNs never serve an earlier
    build's record for a changed one. Returns the folder's name.
    """
    data_dir.mkdir(parents=True, exist_ok=True)
    building = data_dir / "records.building"
    if building.exists():  # left by a build that stopped
        shutil.rmtree(building)
    building.mkdir()
    conn = sqlite3.connect(index_path)
    # Only ids are held in memory; each file's records are read as it is written.
    rows = sorted(
        (shard_of(key), key, rowid) for rowid, key in conn.execute("SELECT rowid, key FROM records")
    )
    digest = hashlib.sha256()
    for shard, members in groupby(rows, key=lambda row: row[0]):
        entries = []
        for _, key, rowid in members:
            (blob,) = conn.execute(
                "SELECT json FROM record_json WHERE rowid = ?", (rowid,)
            ).fetchone()
            entries.append(json.dumps(key).encode() + b":" + zlib.decompress(blob))
        text = b"{" + b",".join(entries) + b"}"
        digest.update(shard.encode() + text)
        (building / f"{shard}.json.gz").write_bytes(gzip.compress(text, mtime=0))
    conn.close()
    published = data_dir / f"records.{digest.hexdigest()[:12]}"
    if published.exists():
        shutil.rmtree(published)
    os.replace(building, published)
    return published.name


def drop_records(database: Path) -> None:
    """Take the full records out of a published copy of the index, and their space."""
    conn = sqlite3.connect(database)
    conn.execute("DROP TABLE record_json")
    conn.commit()
    conn.execute("VACUUM")
    conn.close()
