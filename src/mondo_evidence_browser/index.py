"""The SQLite index behind the browser, laid out entirely from the view spec.

- ``records``: one row per record with the key, the tab value and one column per
  spec column (named ``a__b__c`` after its slot path). Filter columns are indexed on
  ``(tab, column)`` (``filter_indexes`` in the metadata). Every sortable column also
  gets a rank column: the row's position in that column's order within its tab (ties
  by rowid), indexed on ``(tab, rank)``.
  Any page of any order is then a range read of one index, whatever its depth, which
  is what keeps 600K+ records lazy over HTTP range requests.
- ``record_json``: the full record as zlib-compressed JSON, for the local service. The
  published copy of the index leaves this table out: the site reads records from small
  files instead (``record_files.py``).
- ``search``: a contentless FTS5 table over the spec's search columns, plus hidden
  token columns for the tab and every filter column. A search with filters, and its
  count, is answered by this index alone, without reading the (scattered) rows.
- Rows are stored in the default sort order within each tab, so a page of the default
  view is a run of neighbouring rows (few, large reads), and search results, which
  come back in row order, are already in that order.
- ``term_rows``: what a term page shows of each record (the view spec's ``term_page``:
  the columns it shows, the fields its sentence names and the verdict line), clustered
  on ``(term, tab, row)`` with rows in the default order, so a term page reads one tab's
  top rows as one run of pages and never touches ``records`` (#24).
- ``mondo_synonyms``: each Mondo term's synonyms that no evidence record backs (#23),
  as ``(term, predicate, text)``, clustered on the term, for its term page. Not rows of
  ``records``: they are not evidence records, and would change the tabs, counts,
  filters and search.
- ``mondo_terms`` and its full-text search ``mondo_terms_search``: every current term of
  the Mondo release and its label (#65), for picking a reviewer's specialties by name
  or id. Not records either.
- ``aliases``: ids records had in an older packet format (``browser_role:
  previous_ids``) and the record that has their statement now, so old links resolve.
- ``meta``: counts per tab, per filter value and per combination of filter values,
  the search tokens, the clustered order, schema version, build provenance.

The file uses rollback journaling and 4 KiB pages so it can be read lazily by
sql.js-httpvfs on a static host.
"""

from __future__ import annotations

import json
import os
import sqlite3
import zlib
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SQL_TYPES = {"number": "REAL", "integer": "INTEGER", "boolean": "INTEGER"}


TAB_TOKEN_COLUMN = "zz_tab"


def filter_token_column(name: str) -> str:
    """The hidden search-index column holding a filter column's value tokens.

    >>> filter_token_column("review_status")
    'zz_f_review_status'
    """
    return f"zz_f_{name}"


def filter_index(name: str) -> str:
    """The index on ``(tab, column)`` for a filter column.

    >>> filter_index("review_status")
    'ix_review_status'
    """
    return f"ix_{name}"


def rank_column(name: str) -> str:
    """The rank column for a sortable column.

    >>> rank_column("inclusion_score__value")
    '__rank__inclusion_score__value'
    """
    return f"__rank__{name}"


def _q(name: str) -> str:
    """Quote an identifier taken from the schema.

    >>> _q('statement__subject')
    '"statement__subject"'
    """
    return '"' + name.replace('"', '""') + '"'


def column_value(record: Mapping[str, Any], column: Mapping[str, Any]) -> Any:
    """The value of a spec column in a record, as stored in SQLite.

    Multivalued values are stored as JSON arrays; booleans as 0/1.

    >>> column_value({"a": {"b": [1, 2]}}, {"path": ["a", "b"], "multivalued": True})
    '[1, 2]'
    """
    value: Any = record
    for step in column["path"]:
        if not isinstance(value, Mapping):
            return None
        value = value.get(step)
    if value is None:
        return None
    if column["multivalued"]:
        return json.dumps(value if isinstance(value, list) else [value], ensure_ascii=False)
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, Mapping | list):
        return json.dumps(value, ensure_ascii=False)
    return value


def _pack(record: Mapping[str, Any]) -> bytes:
    text = json.dumps(record, ensure_ascii=False, separators=(",", ":"))
    return zlib.compress(text.encode(), 9)


def _unpack(blob: bytes) -> dict[str, Any]:
    result: dict[str, Any] = json.loads(zlib.decompress(blob))
    return result


ALIAS_TABLE = "aliases"
"""Earlier record ids and the record that has their statement now."""

MONDO_SYNONYMS = "mondo_synonyms"
"""Each Mondo term's synonyms that no evidence record backs (#23)."""

MONDO_TERMS = "mondo_terms"
"""Every current term of the Mondo release, with its label (#65)."""

MONDO_TERMS_SEARCH = "mondo_terms_search"
"""Full-text search over :data:`MONDO_TERMS`' labels, for picking a term by name."""

TERM_TABLE = "term_rows"
"""A term page's rows: clustered on the record's Mondo term, tab and default order, so
one tab's top rows are one ordered run of pages, however many records the term has."""


def _at(record: Mapping[str, Any], path: list[str]) -> Any:
    """The value at a path of slot names, or None."""
    value: Any = record
    for step in path:
        if not isinstance(value, Mapping):
            return None
        value = value.get(step)
    return value


class _Layout:
    """Table definition and row values for one view spec."""

    def __init__(self, spec: Mapping[str, Any]) -> None:
        self.spec = spec
        self.columns = list(spec["columns"])
        self.key = spec["key"]
        self.tab_slot = spec["tabs"]["slot"] if spec.get("tabs") else None
        self.search = [c["name"] for c in self.columns if c["search"]]
        self.sortable = [c["name"] for c in self.columns if c["sortable"]]
        self.filters = [c for c in self.columns if c["filter"]]
        # The column holding the record's Mondo term (browser_role: term), for term pages.
        term = spec.get("roles", {}).get("term")
        self.term_column = next((c["name"] for c in self.columns if c["path"] == term), None)
        # What a term page shows of each record (#24): its columns and extra fields.
        page = spec.get("term_page") or {}
        covered = set(page.get("covered") or [])
        self.term_shown = [c for c in self.columns if c["name"] not in covered]
        self.term_fields = list(page.get("fields") or [])
        # Where a record lists the ids it had before (browser_role: previous_ids), so a
        # link to an old id can find the record.
        self.previous_ids = spec.get("roles", {}).get("previous_ids")
        self.positions = {
            name: i for i, name in enumerate(["key", "tab", *[c["name"] for c in self.columns]])
        }

    @property
    def fts_columns(self) -> list[str]:
        """Search columns, then the token columns for the tab and each filter."""
        return [
            *self.search,
            TAB_TOKEN_COLUMN,
            *[filter_token_column(c["name"]) for c in self.filters],
        ]

    def schema_sql(self) -> str:
        cols = ",\n  ".join(
            [f"{_q(c['name'])} {SQL_TYPES.get(c['kind'], 'TEXT')}" for c in self.columns]
            + [f"{_q(rank_column(name))} INTEGER" for name in self.sortable]
        )
        statements = [
            "CREATE TABLE records (\n  rowid INTEGER PRIMARY KEY,\n  key TEXT NOT NULL UNIQUE,\n"
            f"  tab TEXT,\n  {cols}\n)",
            "CREATE TABLE record_json (rowid INTEGER PRIMARY KEY, json BLOB NOT NULL)",
            "CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
        ]
        if self.previous_ids:
            statements.append(
                f"CREATE TABLE {ALIAS_TABLE} (alias TEXT PRIMARY KEY, key TEXT NOT NULL)"
            )
        for c in self.columns:
            if c["filter"]:
                statements.append(
                    f"CREATE INDEX {_q(filter_index(c['name']))} ON records (tab, {_q(c['name'])})"
                )
        if self.term_column:
            # Term, tab, then the row (the default order): a term page reads its top rows
            # in one ordered run.
            cols = ",\n  ".join(
                [f"{_q(c['name'])} {SQL_TYPES.get(c['kind'], 'TEXT')}" for c in self.term_shown]
                + [f"{_q(f['name'])}" for f in self.term_fields]
            )
            statements.append(
                f"CREATE TABLE {_q(TERM_TABLE)} (\n  term TEXT NOT NULL,\n  tab TEXT NOT NULL,\n"
                f"  row INTEGER NOT NULL,\n  key TEXT NOT NULL,\n  {cols},\n"
                "  PRIMARY KEY (term, tab, row)\n) WITHOUT ROWID"
            )
        names = ", ".join(_q(n) for n in self.fts_columns)
        statements.append(
            f"CREATE VIRTUAL TABLE search USING fts5({names}, content='', "
            "tokenize='unicode61 remove_diacritics 2')"
        )
        statements.append(
            "CREATE TABLE staging (key TEXT PRIMARY KEY, tab TEXT, sort_value, "
            "params TEXT NOT NULL, term TEXT, json BLOB NOT NULL)"
        )
        return ";\n".join(statements) + ";"

    def row(self, record: Mapping[str, Any]) -> dict[str, Any]:
        row = {"key": record[self.key], "tab": record.get(self.tab_slot) if self.tab_slot else None}
        for c in self.columns:
            row[c["name"]] = column_value(record, c)
        return row

    def upsert_sql(self) -> str:
        names = ["key", "tab", *[c["name"] for c in self.columns]]
        cols = ", ".join(_q(n) for n in names)
        values = ", ".join(f":{i}" for i in range(len(names)))
        updates = ", ".join(f"{_q(n)} = excluded.{_q(n)}" for n in names[1:])
        return (
            f"INSERT INTO records ({cols}) VALUES ({values}) "
            f"ON CONFLICT(key) DO UPDATE SET {updates} RETURNING rowid"
        )

    @property
    def term_names(self) -> list[str]:
        """The term page's columns in ``term_rows``, after term, tab and row."""
        return [
            "key",
            *[c["name"] for c in self.term_shown],
            *[f["name"] for f in self.term_fields],
        ]

    def term_values(self, record: Mapping[str, Any]) -> list[Any] | None:
        """A record's term and its ``term_names`` values, or None without a term."""
        if not self.term_column:
            return None
        term = self.row(record)[self.term_column]
        if term is None:
            return None
        return [
            term,
            record[self.key],
            *[column_value(record, c) for c in self.term_shown],
            *[column_value(record, {**f, "multivalued": False}) for f in self.term_fields],
        ]

    def params(self, record: Mapping[str, Any]) -> dict[str, Any]:
        row = self.row(record)
        return {str(i): value for i, value in enumerate(row.values())}


def build_index(
    path: Path,
    records: Iterable[Mapping[str, Any]],
    spec: Mapping[str, Any],
    provenance: Mapping[str, Any],
    unbacked_synonyms: Callable[[], Iterable[tuple[str, str, str]]] | None = None,
    mondo_terms: Iterable[tuple[str, str]] | None = None,
) -> int:
    """Write a fresh index for ``records`` at ``path``; returns the record count.

    ``unbacked_synonyms``, called once every record is in, gives each Mondo term's
    synonyms no record backs as ``(term, predicate, text)`` (#23), for the term page.
    ``mondo_terms`` are the release's current terms as ``(id, label)`` (#65), for
    picking a reviewer's specialties by name or id.
    The file is built next to ``path`` and moved into place when complete.
    """
    layout = _Layout(spec)
    path.parent.mkdir(parents=True, exist_ok=True)
    building = path.with_name(path.name + ".building")
    building.unlink(missing_ok=True)
    conn = sqlite3.connect(building)
    conn.executescript(
        "PRAGMA page_size = 4096; PRAGMA journal_mode = OFF; PRAGMA synchronous = OFF;"
        + layout.schema_sql()
    )
    filters = layout.filters
    default = spec.get("default_sort")
    by_name = {c["name"]: c for c in layout.columns}
    tab_counts: Counter[str] = Counter()
    combos: Counter[tuple[str, tuple[str | None, ...]]] = Counter()
    for record in records:
        params = layout.params(record)
        key, tab = params["0"], params["1"] or ""
        sort_value = column_value(record, by_name[default["column"]]) if default else None
        term = layout.term_values(record)
        conn.execute(
            "INSERT OR REPLACE INTO staging VALUES (?, ?, ?, ?, ?, ?)",
            (key, tab, sort_value, json.dumps(params), json.dumps(term), _pack(record)),
        )
        if layout.previous_ids:
            earlier = _at(record, layout.previous_ids) or []
            conn.executemany(
                f"INSERT OR REPLACE INTO {ALIAS_TABLE} VALUES (?, ?)",
                [(str(alias), key) for alias in earlier],
            )
        values = tuple(None if (v := column_value(record, c)) is None else str(v) for c in filters)
        tab_counts[tab] += 1
        combos[(tab, values)] += 1

    # Opaque, exact tokens for the tab and the filter values in the search index.
    tab_tokens = {tab: f"t{i}" for i, tab in enumerate(sorted(tab_counts))}
    filter_tokens: dict[str, dict[str, str]] = {}
    for position, c in enumerate(filters):
        seen_values = sorted({value for _, v in combos if (value := v[position]) is not None})
        filter_tokens[c["name"]] = {value: f"v{i}" for i, value in enumerate(seen_values)}

    # Write rows in the default order within each tab.
    direction = "DESC" if default and default["direction"] == "desc" else "ASC"
    order = f"tab, sort_value {direction}, key" if default else "rowid"
    insert = layout.upsert_sql()
    fts_names = ", ".join(_q(n) for n in layout.fts_columns)
    fts_insert = (
        f"INSERT INTO search (rowid, {fts_names}) "
        f"VALUES (?, {', '.join('?' * len(layout.fts_columns))})"
    )
    term_cols = ", ".join(_q(n) for n in layout.term_names)
    term_insert = (
        f"INSERT INTO {_q(TERM_TABLE)} (term, tab, row, {term_cols}) "
        f"VALUES (?, ?, ?, {', '.join('?' * len(layout.term_names))})"
    )
    writer = conn.cursor()
    staged = conn.execute(f"SELECT params, term, json FROM staging ORDER BY {order}")
    for params_json, term_json, blob in staged:
        params = json.loads(params_json)
        (rowid,) = writer.execute(insert, params).fetchone()
        writer.execute("INSERT INTO record_json (rowid, json) VALUES (?, ?)", (rowid, blob))
        tab = params["1"] or ""
        term_row = json.loads(term_json)
        if term_row is not None:
            writer.execute(term_insert, (term_row[0], tab, rowid, *term_row[1:]))
        fts_values = [params[str(layout.positions[name])] for name in layout.search]
        fts_values.append(tab_tokens[tab])
        for c in filters:
            value = params[str(layout.positions[c["name"]])]
            fts_values.append(
                filter_tokens[c["name"]].get(str(value)) if value is not None else None
            )
        writer.execute(fts_insert, (rowid, *fts_values))
    conn.execute("DROP TABLE staging")
    if unbacked_synonyms is not None:
        conn.execute(
            f"CREATE TABLE {_q(MONDO_SYNONYMS)} (term TEXT NOT NULL, predicate TEXT NOT NULL, "
            "text TEXT NOT NULL, PRIMARY KEY (term, predicate, text)) WITHOUT ROWID"
        )
        conn.executemany(
            f"INSERT OR IGNORE INTO {_q(MONDO_SYNONYMS)} VALUES (?, ?, ?)",
            sorted(unbacked_synonyms()),
        )
    if mondo_terms is not None:
        conn.execute(
            f"CREATE TABLE {_q(MONDO_TERMS)} (rowid INTEGER PRIMARY KEY, "
            "id TEXT NOT NULL UNIQUE, label TEXT NOT NULL)"
        )
        conn.executemany(
            f"INSERT INTO {_q(MONDO_TERMS)} (id, label) VALUES (?, ?)", sorted(mondo_terms)
        )
        conn.execute(
            f"CREATE VIRTUAL TABLE {_q(MONDO_TERMS_SEARCH)} USING fts5(label, "
            f"content={_q(MONDO_TERMS)}, content_rowid='rowid')"
        )
        conn.execute(
            f"INSERT INTO {_q(MONDO_TERMS_SEARCH)} ({_q(MONDO_TERMS_SEARCH)}) VALUES ('rebuild')"
        )
    filter_values: dict[str, dict[str, Counter[str]]] = defaultdict(lambda: defaultdict(Counter))
    for (tab, values), n in combos.items():
        for c, value in zip(filters, values, strict=True):
            if value is not None:
                filter_values[tab][c["name"]][value] += n
    for name in layout.sortable:
        rank = rank_column(name)
        conn.execute(
            f"UPDATE records SET {_q(rank)} = ranked.rn FROM ("
            f"SELECT rowid AS id, row_number() OVER "
            f"(PARTITION BY tab ORDER BY {_q(name)} ASC, rowid ASC) AS rn FROM records"
            f") AS ranked WHERE records.rowid = ranked.id"
        )
        conn.execute(f"CREATE INDEX {_q('ix_' + rank)} ON records (tab, {_q(rank)})")
    meta = {
        "schema_version": spec["schema"]["version"],
        "schema_name": spec["schema"]["name"],
        "record_count": sum(tab_counts.values()),
        "tab_counts": dict(tab_counts),
        "rank_columns": {name: rank_column(name) for name in layout.sortable},
        "rank_indexes": {name: "ix_" + rank_column(name) for name in layout.sortable},
        "filter_values": {
            t: {c: dict(v) for c, v in cols.items()} for t, cols in filter_values.items()
        },
        "filter_columns": [c["name"] for c in filters],
        "filter_indexes": {c["name"]: filter_index(c["name"]) for c in filters},
        "term_column": layout.term_column,
        "term_table": TERM_TABLE if layout.term_column else None,
        "mondo_synonyms": MONDO_SYNONYMS if unbacked_synonyms is not None else None,
        "mondo_terms": MONDO_TERMS if mondo_terms is not None else None,
        "mondo_terms_search": MONDO_TERMS_SEARCH if mondo_terms is not None else None,
        "term_columns": layout.term_names if layout.term_column else None,
        "alias_table": ALIAS_TABLE if layout.previous_ids else None,
        "filter_combos": {
            tab: [[list(values), n] for (t, values), n in sorted(combos.items()) if t == tab]
            for tab in sorted(tab_counts)
        },
        "fts_tokens": {
            "tab": {"column": TAB_TOKEN_COLUMN, "tokens": tab_tokens},
            "filters": {
                c["name"]: {
                    "column": filter_token_column(c["name"]),
                    "tokens": filter_tokens[c["name"]],
                }
                for c in filters
            },
        },
        "clustered": dict(default) if default else None,
        "built_at": datetime.now(UTC).isoformat(timespec="seconds"),
        **provenance,
    }
    conn.executemany(
        "INSERT INTO meta (key, value) VALUES (?, ?)",
        [(k, json.dumps(v)) for k, v in meta.items()],
    )
    conn.commit()
    conn.execute("PRAGMA journal_mode = DELETE")
    conn.execute("ANALYZE")
    conn.execute("VACUUM")
    conn.close()
    os.replace(building, path)
    return sum(tab_counts.values())


class EvidenceIndex:
    """Read records from a built index, and update them (sign-offs)."""

    def __init__(self, path: Path, spec: Mapping[str, Any] | None = None) -> None:
        """Open an index built by :func:`build_index`; ``spec`` is needed to update it."""
        if not path.exists():
            raise FileNotFoundError(f"no evidence index at {path}; run `just build` first")
        self.path = path
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self._layout = _Layout(spec) if spec is not None else None

    def meta(self) -> dict[str, Any]:
        """Build metadata, counts per tab and per filter value."""
        return {k: json.loads(v) for k, v in self.conn.execute("SELECT key, value FROM meta")}

    def get(self, key: str) -> dict[str, Any] | None:
        """The full record with this key."""
        row = self.conn.execute(
            "SELECT j.json FROM records r JOIN record_json j ON j.rowid = r.rowid WHERE r.key = ?",
            (key,),
        ).fetchone()
        return _unpack(row[0]) if row else None

    def put(self, record: Mapping[str, Any]) -> None:
        """Replace one record (its columns and JSON); used when a sign-off changes it."""
        if self._layout is None:
            raise ValueError("open the index with its view spec to update records")
        (rowid,) = self.conn.execute(
            self._layout.upsert_sql(), self._layout.params(record)
        ).fetchone()
        self.conn.execute("UPDATE record_json SET json = ? WHERE rowid = ?", (_pack(record), rowid))
        self.conn.commit()
