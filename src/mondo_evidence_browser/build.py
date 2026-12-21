"""The build: packets + Mondo release + decision log -> index + static site.

The site is everything a static host (GitHub Pages) needs: the generic front end, the
view spec derived from the schema, a site config, the vendored SQLite-over-HTTP
runtime, and the index (on the site, or written for another host with ``data_url``).
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import shutil
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from mondo_evidence_browser.decision_store import DirectoryDecisionStore
from mondo_evidence_browser.decisions import DecisionLog
from mondo_evidence_browser.index import EvidenceIndex, build_index
from mondo_evidence_browser.links import LinksError, load_links
from mondo_evidence_browser.lookup import SHARD_WIDTH, LookupWriter
from mondo_evidence_browser.model import statement_key
from mondo_evidence_browser.mondo import SCOPE_PREDICATES, SCOPES, MondoRelease, normalise_text
from mondo_evidence_browser.record_files import drop_records, write_record_files
from mondo_evidence_browser.records import RecordBuilder, resource_names
from mondo_evidence_browser.score import ScoreMismatch, gauge_bands
from mondo_evidence_browser.viewspec import SCHEMA_PATH, build_view_spec

FRONTEND = Path(__file__).parent / "frontend"
NODE_MODULES = Path(__file__).resolve().parents[2] / "node_modules"
VENDOR_FILES = ("index.js", "sqlite.worker.js", "sql-wasm.wasm")
SITE_MARKER = ".meb-site"

# The index is published as one file. sql.js-httpvfs 0.8.12 (unmaintained) has a bug
# in its chunked mode: a read-ahead that crosses a chunk-file boundary loses the
# pages past it ("doXHR failed (bug)!"). One file avoids it; GitHub Pages limits a
# site to 1 GB in total, and larger indexes go to another host with data_url.


class BuildError(ValueError):
    """The input cannot be built into a browser; the message says what to fix."""


class DuplicateRecordError(BuildError):
    """Two packets share a record id. Mondo links by that id, so this is never ignored."""


def _statement_digest(record: dict[str, Any]) -> bytes:
    """A short fingerprint of a record's statement (subject, predicate, object)."""
    statement = record.get("statement") or {}
    predicate = (statement.get("predicate") or {}).get("code")
    triple = f"{statement.get('subject')}|{predicate}|{statement.get('object')}"
    return hashlib.sha256(triple.encode()).digest()[:12]


@dataclass(frozen=True)
class BuildConfig:
    """Inputs and outputs of a build."""

    store_dir: Path
    mondo_obo: Path
    config_dir: Path
    index_path: Path
    site_dir: Path
    decisions_path: Path | None = None
    schema_path: Path = SCHEMA_PATH
    as_of: date = field(default_factory=date.today)
    service_url: str | None = None
    """Sign-off service base URL; "" when the service serves the site; None for none."""
    orcid_client_id: str | None = None
    orcid_base_url: str = "https://sandbox.orcid.org"
    node_modules: Path = NODE_MODULES
    data_url: str | None = None
    """Public URL the data files are served from, when not from the site itself.

    The host must answer HTTP range requests and allow the site's origin (CORS),
    as S3-style buckets can. At 600K+ records the index outgrows GitHub Pages."""
    data_dir: Path | None = None
    """Where to write the data files for ``data_url``; required with it."""
    db_file: str = "evidence.db"
    """File name the index is published under. GitHub Pages gzips most content types,
    and a gzipped response breaks range reads; it leaves images alone, so the Pages
    build publishes it as ``evidence.sqlite.png``. The browser reads raw bytes and
    never treats it as an image."""


@dataclass
class BuildReport:
    """What a build read and wrote."""

    records: int = 0
    skipped: int = 0
    skipped_examples: list[str] = field(default_factory=list)
    tab_counts: dict[str, int] = field(default_factory=dict)
    db_bytes: int = 0
    unmatched_decisions: int = 0
    """Sign-offs on a record id and a statement no packet in the store has any more."""


def _packets(store_dir: Path) -> Iterator[tuple[str, int, dict[str, Any]]]:
    """Every packet in a store's ``packets_*.jsonl`` files, gzipped (``.jsonl.gz``) or not."""
    files = sorted([*store_dir.glob("packets_*.jsonl"), *store_dir.glob("packets_*.jsonl.gz")])
    if not files:
        raise FileNotFoundError(f"{store_dir} has no packets_*.jsonl(.gz) files")
    for path in files:
        opener = gzip.open if path.suffix == ".gz" else open
        with opener(path, "rt", encoding="utf-8") as f:
            for number, line in enumerate(f, start=1):
                if line.strip():
                    yield path.name, number, json.loads(line)


def assets_version(assets: Path) -> str:
    """Content hash of the front-end assets, so a new build is never served stale."""
    digest = hashlib.sha256()
    for path in sorted(p for p in assets.rglob("*") if p.is_file()):
        digest.update(path.relative_to(assets).as_posix().encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()[:12]


def _prepare_site_dir(site_dir: Path) -> None:
    """Copy the front end into an emptied site directory.

    Assets go to ``assets/<content hash>/`` and the pages point there, so browsers and
    static hosts can cache them forever. Only a previous build's output is emptied.
    """
    if site_dir.exists():
        if not (site_dir / SITE_MARKER).exists() and any(site_dir.iterdir()):
            raise FileExistsError(
                f"{site_dir} exists and is not a previous site build; choose another site_dir"
            )
        shutil.rmtree(site_dir)
    site_dir.mkdir(parents=True)
    version = assets_version(FRONTEND / "assets")
    shutil.copytree(FRONTEND / "assets", site_dir / "assets" / version)
    for page in FRONTEND.glob("*.html"):
        html = page.read_text().replace('"assets/', f'"assets/{version}/')
        html = html.replace('"./assets/', f'"./assets/{version}/')
        (site_dir / page.name).write_text(html)
    (site_dir / SITE_MARKER).touch()
    (site_dir / ".nojekyll").touch()


def _vendor(site_dir: Path, node_modules: Path) -> None:
    package = node_modules / "sql.js-httpvfs"
    if not package.exists():
        raise FileNotFoundError(f"{package} is missing; run `npm ci` (or `just install`)")
    target = site_dir / "vendor" / "sql.js-httpvfs"
    target.mkdir(parents=True)
    for name in VENDOR_FILES:
        shutil.copy2(package / "dist" / name, target / name)
    shutil.copy2(package / "LICENSE", target / "LICENSE")


FIRST_PAGE_SIZE = 50  # the list's page size (PAGE_SIZE in list.js)


def first_pages(index: EvidenceIndex, spec: dict[str, Any]) -> dict[str, Any]:
    """The list's default view of every tab, so it can show without opening the database.

    Each page is read exactly as list.js reads page 1 of the default sort: the range of
    sort ranks at the top (or bottom) of the tab, so ties come out in the same order.
    """
    meta = index.meta()
    names = ["key", *(c["name"] for c in spec["columns"])]
    sort = spec["default_sort"]
    rank = meta["rank_columns"].get(sort["column"]) if sort else None
    pages: dict[str, list[dict[str, Any]]] = {}
    for tab, count in meta["tab_counts"].items():
        clauses, params = (["tab = ?"], [tab]) if spec["tabs"] else ([], [])
        select = ", ".join(_ident(n) for n in names)
        if rank is not None and sort is not None:
            desc = sort["direction"] == "desc"
            start = count - FIRST_PAGE_SIZE if desc else 0
            clauses.append(f"{_ident(rank)} > ? AND {_ident(rank)} <= ?")
            params += [start, start + FIRST_PAGE_SIZE]
            select += f", {_ident(rank)} AS __rank"
            order = f"{_ident(rank)} {'DESC' if desc else 'ASC'}"
        else:
            order = "rowid"
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        cursor = index.conn.execute(
            f"SELECT {select} FROM records {where} ORDER BY {order} LIMIT {FIRST_PAGE_SIZE}",
            params,
        )
        columns = [d[0] for d in cursor.description]
        pages[tab] = [dict(zip(columns, row, strict=True)) for row in cursor]
    return {"meta": meta, "pages": pages}


def _ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def versioned_name(name: str, digest: str) -> str:
    """A file name with a content digest before its extensions.

    >>> versioned_name("evidence.sqlite.png", "0123456789ab"), versioned_name("x.db", "f00")
    ('evidence.0123456789ab.sqlite.png', 'x.f00.db')
    """
    stem, dot, extensions = name.partition(".")
    return f"{stem}.{digest}{dot}{extensions}" if dot else f"{name}.{digest}"


def _file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()[:12]


def _publish_db(index_path: Path, data: Path, base_url: str, name: str) -> dict[str, Any]:
    """Copy the index into ``data`` under ``name`` with its content digest, at ``base_url``.

    The full records are left out: they are published as files (``record_files.py``).

    Browsers and CDNs cache the database's range reads by URL, so a new build must never
    reuse an old build's URL: a reader would mix pages of both ("database disk image is
    malformed"). Returns the sql.js-httpvfs config.
    """
    data.mkdir(parents=True, exist_ok=True)
    copy = data / f"{name}.building"
    shutil.copy2(index_path, copy)
    drop_records(copy)
    published = versioned_name(name, _file_digest(copy))
    os.replace(copy, data / published)
    return {"serverMode": "full", "url": f"{base_url}{published}", "requestChunkSize": 4096}


def build(cfg: BuildConfig) -> BuildReport:
    """Build the index and the static site."""
    if cfg.data_url and cfg.data_dir is None:
        raise BuildError("data_url is set, so give data_dir: where to write the data files")
    spec = build_view_spec(cfg.schema_path)
    try:  # checked first, so a bad template fails the build before the long part
        links = load_links(cfg.config_dir / "links.yaml")
    except LinksError as error:
        raise BuildError(f"config/links.yaml: {error}") from error
    mondo = MondoRelease.from_obo(cfg.mondo_obo)
    builder = RecordBuilder(mondo)
    if cfg.decisions_path is None:
        decisions: dict[str, list[dict[str, Any]]] = {}
    elif cfg.decisions_path.is_dir():  # a checkout of the decisions repository
        decisions = DirectoryDecisionStore(cfg.decisions_path).by_record()
    else:
        decisions = DecisionLog(cfg.decisions_path).by_record()
    report = BuildReport()
    # Record ids change when the packet format does (mondo-ai's SIEVE profile did); a
    # sign-off follows its statement to the record that has it now.
    by_statement: dict[tuple[str, str, str], list[str]] = {}
    for record_id, history in decisions.items():
        said = history[-1].get("statement") or {}
        if said.get("subject") and said.get("predicate") and said.get("object") is not None:
            key = statement_key(said["subject"], said["predicate"], said["object"])
            by_statement.setdefault(key, []).append(record_id)
    carried: set[str] = set()

    def earlier_ids(raw: dict[str, Any]) -> list[str]:
        statement = raw.get("statement") or {}
        key = statement_key(
            str(statement.get("subject") or ""),
            str((statement.get("predicate") or {}).get("code") or ""),
            str(statement.get("object") or ""),
        )
        return sorted(i for i in by_statement.get(key, []) if i != raw.get("id"))

    files: list[str] = []
    seen: dict[str, tuple[int, int, bytes]] = {}
    lookups = LookupWriter()

    # What the packets' own reference snapshots say, for the site: source names, and the
    # aggregation rules (and their bands) the scores came from.
    names: dict[str, str] = {}
    rules: dict[str, str] = {}
    bands: set[tuple[str, ...]] = set()
    # Each IN_MONDO synonym record's (term, normalised text, scope), compared as
    # membership is, so the term page can list the synonyms no record backs (#23).
    backed: set[tuple[str, str, str]] = set()

    def records() -> Iterator[dict[str, Any]]:
        for file_name, number, raw in _packets(cfg.store_dir):
            earlier = earlier_ids(raw)
            history = sorted(
                [d for i in [raw.get("id", ""), *earlier] for d in decisions.get(i, [])],
                key=lambda d: d["decided_at"],
            )
            try:
                record = builder.build(raw, history, previous_ids=earlier)
            except ScoreMismatch as error:
                raise BuildError(f"{file_name}:{number}: {error}") from error
            if record is not None:
                carried.update(earlier)
                names.update(resource_names(raw))
                for rule in (raw.get("reference_snapshot") or {}).get("aggregation_rules") or []:
                    rules[rule["id"]] = str(rule.get("version"))
                    bands.add(tuple(rule.get("strength_bands") or ()))
            if record is None:
                report.skipped += 1
                if len(report.skipped_examples) < 20:
                    report.skipped_examples.append(f"{file_name}:{number}")
                continue
            if not files or files[-1] != file_name:
                files.append(file_name)
            key, digest = str(record[spec["key"]]), _statement_digest(record)
            if key in seen:
                first_file, first_line, first_digest = seen[key]
                where = f"{files[first_file]}:{first_line} and {file_name}:{number}"
                if first_digest != digest:
                    raise DuplicateRecordError(
                        f"Record id {key} is used by two different statements ({where}). "
                        "Mondo links by this id, so one link would show the wrong statement: "
                        "the id scheme upstream needs to change (e.g. a longer hash)."
                    )
                raise DuplicateRecordError(
                    f"Record {key} appears twice ({where}): the packet store is not merged, "
                    "and building would drop one packet's evidence. Merge packets for the "
                    "same statement upstream."
                )
            seen[key] = (len(files) - 1, number, digest)
            lookups.add(key, record)
            statement = record["statement"]
            scope = SCOPES.get(statement["predicate"]["code"])
            if scope and record.get("mondo_membership") == "IN_MONDO":
                backed.add((statement["subject"], normalise_text(str(statement["object"])), scope))
            yield record
        # Read by the index once every record is in (its metadata is written last).
        provenance["rule_id"] = ", ".join(sorted(rules))
        provenance["rule_version"] = ", ".join(sorted(set(rules.values())))

    provenance: dict[str, Any] = {
        "mondo_release": mondo.version,
        "as_of": cfg.as_of.isoformat(),
        "source": str(cfg.store_dir),
    }
    # Built beside the last good index and swapped in only once it has records, so a
    # build that stops leaves the index (which the service reads) and the site as they were.
    cfg.index_path.parent.mkdir(parents=True, exist_ok=True)
    building = cfg.index_path.with_name(cfg.index_path.name + ".building")

    def unbacked() -> Iterator[tuple[str, str, str]]:
        for term, scope, text in mondo.unbacked_synonyms(backed):
            yield term, SCOPE_PREDICATES[scope], text

    current = (
        (t.id, t.name)
        for t in mondo.terms.values()
        if t.id.startswith("MONDO:") and t.name and not t.obsolete
    )
    report.records = build_index(building, records(), spec, provenance, unbacked, current)
    if report.records == 0:
        building.unlink()
        if report.skipped:
            raise BuildError(
                f"none of the {report.skipped:,} packets in {cfg.store_dir} are in a format "
                "the browser reads (mondo-ai's SIEVE profile packets; first one: "
                f"{report.skipped_examples[0]}). Is the packet store up to date? "
                "`just fetch-packets` downloads mondo-ai's current one."
            )
        raise BuildError(f"{cfg.store_dir} has no packets")
    os.replace(building, cfg.index_path)
    report.unmatched_decisions = sum(
        len(history)
        for record_id, history in decisions.items()
        if record_id not in seen and record_id not in carried
    )
    if len(bands) > 1:
        raise BuildError(
            f"The packets' aggregation rules band scores differently ({sorted(bands)}); "
            "the list's score gauge can only show one set of bands."
        )

    _prepare_site_dir(cfg.site_dir)
    _vendor(cfg.site_dir, cfg.node_modules)
    if cfg.data_url and cfg.data_dir is not None:
        data_dir, base_url = cfg.data_dir, cfg.data_url.rstrip("/") + "/"
    else:
        data_dir, base_url = cfg.site_dir / "data", "data/"
    db_config = _publish_db(cfg.index_path, data_dir, base_url, cfg.db_file)
    record_files = write_record_files(cfg.index_path, data_dir)
    meta = EvidenceIndex(cfg.index_path).meta()
    lookups.write(
        data_dir / "lookup",
        {
            k: meta[k]
            for k in (
                "record_count",
                "schema_version",
                "rule_id",
                "rule_version",
                "mondo_release",
                "built_at",
            )
            if k in meta
        },
    )
    site_config = {
        "schema_version": spec["schema"]["version"],
        "db": db_config,
        # The full records; a record's file is named by the first digits of its id's SHA-256.
        "records": {"url": f"{base_url}{record_files}/", "shard_width": SHARD_WIDTH},
        # "" means the sign-off service serves this site itself (same origin).
        "service": {"url": cfg.service_url.rstrip("/")} if cfg.service_url is not None else None,
        # The newest sign-off in this build; the list asks the service for later ones.
        "decisions": {
            "as_of": max((h[-1]["decided_at"] for h in decisions.values()), default=None)
        },
        "orcid": (
            {"clientId": cfg.orcid_client_id, "baseUrl": cfg.orcid_base_url.rstrip("/")}
            if cfg.orcid_client_id
            else None
        ),
    }
    # Part of the site, not the data: it must match this build's index exactly.
    first = first_pages(EvidenceIndex(cfg.index_path), spec)
    (cfg.site_dir / "first-page.json").write_text(json.dumps(first, separators=(",", ":")))
    site_config["first_page"] = "first-page.json"
    (cfg.site_dir / "config.json").write_text(json.dumps(site_config, indent=2) + "\n")
    # Names for values the schema marks with browser_labels, from the registries.
    spec["labels"] = {**spec.get("labels", {}), "resources": dict(sorted(names.items()))}
    # The aggregation rules' bands (D-047) on the -1 .. +1 gauge, strongest first.
    spec["score_bands"] = gauge_bands(list(next(iter(bands)))) if bands else []
    # Where ids link to, by prefix (#38).
    spec["links"] = links
    (cfg.site_dir / "view-spec.json").write_text(json.dumps(spec, indent=1) + "\n")

    report.tab_counts = EvidenceIndex(cfg.index_path).meta()["tab_counts"]
    report.db_bytes = cfg.index_path.stat().st_size
    return report
