"""Derive the browser's view spec from the LinkML schema.

The view spec is the only thing the front end and the index builder read: tabs, table
columns (with their sort and filter hints), the default order, the shape of every
class for the generic detail view, the enums, and the sign-off form. It is computed
from ``schema/browser.yaml`` and its ``browser_*`` annotations (documented at the top
of that file), so a schema change means regenerating, never editing UI code.

Mistakes in the annotations raise :class:`SpecError` instead of silently dropping a
column: a misspelled ``browser_*`` key, a column on a class-valued slot without
``browser_field``, a tab slot that is not an enum, two default sorts.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from jsonasobj2 import as_dict
from linkml_runtime import SchemaView
from linkml_runtime.linkml_model.meta import ClassDefinition, PermissibleValue, SlotDefinition

SCHEMA_PATH = Path(__file__).parent / "schema" / "browser.yaml"

SLOT_ANNOTATIONS = {
    "browser_key",
    "browser_tab",
    "browser_column",
    "browser_preview",
    "browser_sortable",
    "browser_default_sort",
    "browser_search",
    "browser_filter",
    "browser_field",
    "browser_format",
    "browser_layout",
    "browser_widget",
    "browser_status",
    "browser_section",
    "browser_section_title",
    "browser_collapsed",
    "browser_role",
    "browser_labels",
    "browser_quick",
    "browser_titles",
    "browser_lookup",
    "browser_tab_titles",
}
CLASS_ANNOTATIONS = {
    "browser_root",
    "browser_form",
    "browser_history",
    "browser_explain",
    "browser_title",
    "browser_overlay",
    "browser_renderer",
    "browser_reviewer",
    "browser_support",
    "browser_vote_form",
    "browser_votes",
    "browser_addition_form",
    "browser_profile_form",
}
ENUM_VALUE_ANNOTATIONS = {
    "browser_meaning",
    "browser_title",
    "browser_support",
    "browser_role",
    "browser_statement",
    "browser_term_title",
}

# What a form field's browser_lookup can look its value up in (the page knows how).
LOOKUPS = {"pubmed", "mondo_terms"}

# The parts of a support box a vote's statement can name (browser_statement).
QUESTION_PARTS = {
    "source",
    "source_term",
    "source_label",
    "term",
    "mapping_predicate",
    "source_predicate",
    "source_assertion",
}

NUMBER_TYPES = {"float", "double", "decimal"}
CURIE_TYPES = {"uriorcurie", "uri", "curie"}
DATE_TYPES = {"date", "datetime"}


def _default_title(name: str) -> str:
    """A readable title for a slot the schema gives no title.

    >>> _default_title("has_evidence_items")
    'Has evidence items'
    """
    return name.replace("_", " ").capitalize()


class SpecError(ValueError):
    """The schema's browser annotations are inconsistent."""


def _tab_titles(text: str | None) -> dict[str, str]:
    """A column's name on each tab, from ``browser_tab_titles`` ("<tab>: <title>; ...").

    >>> _tab_titles("C003: Synonym; C006: Mapped term")
    {'C003': 'Synonym', 'C006': 'Mapped term'}
    >>> _tab_titles(None)
    {}
    """
    titles: dict[str, str] = {}
    for part in (text or "").split(";"):
        if part.strip():
            tab, sep, title = part.partition(":")
            if not sep or not tab.strip() or not title.strip():
                raise SpecError(f"browser_tab_titles: expected '<tab>: <title>', got {part!r}")
            titles[tab.strip()] = title.strip()
    return titles


def _annotations(
    element: SlotDefinition | ClassDefinition | PermissibleValue, allowed: set[str]
) -> dict[str, Any]:
    """The ``browser_*`` annotations of a schema element, checked for typos."""
    found = {key: value["value"] for key, value in as_dict(element.annotations).items()}
    unknown = {k for k in found if k.startswith("browser_") and k not in allowed}
    if unknown:
        name = element.text if isinstance(element, PermissibleValue) else element.name
        raise SpecError(
            f"{name}: unknown annotation(s) {', '.join(sorted(unknown))}; "
            f"expected one of {', '.join(sorted(allowed))}"
        )
    return {k: v for k, v in found.items() if k.startswith("browser_")}


def _overlays(sv: SchemaView) -> dict[str, str]:
    """Overlay classes by the imported class they show (browser_overlay)."""
    overlays: dict[str, str] = {}
    for name in sv.all_classes():
        cls = sv.get_class(name)
        if _annotations(cls, CLASS_ANNOTATIONS).get("browser_overlay"):
            if not cls.is_a:
                raise SpecError(f"overlay class {name} needs is_a: the class it shows")
            if cls.is_a in overlays:
                raise SpecError(
                    f"{cls.is_a} has two overlay classes, {overlays[cls.is_a]} and {name}"
                )
            overlays[cls.is_a] = name
    return overlays


class _Builder:
    def __init__(self, sv: SchemaView) -> None:
        self.sv = sv
        self.overlays = _overlays(sv)
        self.enums = set(sv.all_enums())
        self.classes = set(sv.all_classes())

    def shown(self, cls: str) -> str:
        """The class whose slots describe instances of ``cls``: its overlay, if it has one."""
        return self.overlays.get(cls, cls)

    def kind(self, slot: SlotDefinition) -> str:
        """What kind of value a slot holds: class, enum, number, integer, ..."""
        rng = slot.range or self.sv.schema.default_range or "string"
        if rng in self.classes:
            return "class"
        if rng in self.enums:
            return "enum"
        if rng in self.sv.all_types():
            base = self.sv.type_ancestors(rng)
            names = set(base) | {rng}
            if names & NUMBER_TYPES:
                return "number"
            if "integer" in names:
                return "integer"
            if "boolean" in names:
                return "boolean"
            if names & DATE_TYPES:
                return "date"
            if names & CURIE_TYPES:
                return "curie"
        return "string"

    def slot_entry(self, slot: SlotDefinition) -> dict[str, Any]:
        ann = _annotations(slot, SLOT_ANNOTATIONS)
        kind = self.kind(slot)
        return {
            "name": slot.name,
            "title": slot.title or _default_title(slot.name),
            "description": slot.description,
            "kind": kind,
            "range": slot.range,
            "class": slot.range if kind == "class" else None,
            "enum": slot.range if kind == "enum" else None,
            "multivalued": bool(slot.multivalued),
            "required": bool(slot.required),
            "layout": ann.get("browser_layout"),
            "format": ann.get("browser_format"),
            "section": ann.get("browser_section"),
            "section_title": ann.get("browser_section_title"),
            "collapsed": ann.get("browser_collapsed"),
            "role": ann.get("browser_role"),
            "labels": ann.get("browser_labels"),
            "field": ann.get("browser_field"),
        }

    def roles(self, cls: str, path: list[str], seen: tuple[str, ...]) -> dict[str, list[str]]:
        """Record-level roles (browser_role) reachable through single-valued class slots."""
        out: dict[str, list[str]] = {}
        for slot in self.sv.class_induced_slots(cls):
            ann = _annotations(slot, SLOT_ANNOTATIONS)
            here = [*path, slot.name]
            if "browser_role" in ann:
                out.setdefault(ann["browser_role"], here)
            if self.kind(slot) == "class" and not slot.multivalued and slot.range not in seen:
                inner = self.shown(slot.range)
                for role, where in self.roles(inner, here, (*seen, slot.range)).items():
                    out.setdefault(role, where)
        return out

    def enum_labels(self) -> dict[str, dict[str, str]]:
        """Titles of the enums that slots name in browser_labels, by value."""
        named = {
            str(ann["browser_labels"])
            for cls in self.sv.all_classes()
            for slot in self.sv.class_induced_slots(cls)
            if "browser_labels" in (ann := _annotations(slot, SLOT_ANNOTATIONS))
        }
        return {
            enum: {v["value"]: v["title"] for v in _enum_values(self.sv, enum)}
            for enum in sorted(named & self.enums)
        }

    def annotated(
        self, cls: str, key: str, path: list[str], seen: tuple[str, ...]
    ) -> tuple[SlotDefinition, list[str]] | None:
        """The first slot with annotation ``key`` reachable through single-valued class
        slots (following overlays), with its path; None if there is none."""
        for slot in self.sv.class_induced_slots(cls):
            here = [*path, slot.name]
            if key in _annotations(slot, SLOT_ANNOTATIONS):
                return slot, here
            if self.kind(slot) == "class" and not slot.multivalued and slot.range not in seen:
                found = self.annotated(self.shown(slot.range), key, here, (*seen, slot.range))
                if found:
                    return found
        return None

    def has_path(self, cls: str, path: list[str]) -> bool:
        """Whether a dotted path of slots exists from ``cls`` (following overlays)."""
        for step in path:
            slots = {s.name: s for s in self.sv.class_induced_slots(cls)}
            if step not in slots:
                return False
            cls = self.shown(slots[step].range or "")
        return True

    def title_templates(self, root: str) -> dict[str, Any] | None:
        """Headings by the value of a slot (browser_titles), e.g. one per predicate.

        Each template's paths must exist from the root, or the build stops.
        """
        found = self.annotated(root, "browser_titles", [], (root,))
        if found is None:
            return None
        slot, path = found
        spec = str(_annotations(slot, SLOT_ANNOTATIONS)["browser_titles"]).split()
        if len(spec) != 2 or spec[0] not in self.enums:
            raise SpecError(f"browser_titles on {slot.name} must be '<Enum> <field>', got {spec}")
        enum, field = spec
        inner = {s.name for s in self.sv.class_induced_slots(slot.range or "")}
        if field not in inner:
            raise SpecError(f"browser_titles field {field!r} is not a slot of {slot.range}")
        templates = {
            value: title
            for value, pv in (self.sv.get_enum(enum).permissible_values or {}).items()
            if (title := _annotations(pv, ENUM_VALUE_ANNOTATIONS).get("browser_title"))
        }
        for value, template in templates.items():
            missing = [
                p for p in _template_paths(template) if not self.has_path(root, p.split("."))
            ]
            if missing:
                raise SpecError(
                    f"browser_title of {enum} {value} uses {', '.join(missing)}, "
                    "which records do not have"
                )
        return {"path": [*path, field], "templates": templates}

    def term_titles(self, root: str) -> dict[str, str]:
        """The statement without its subject, by the browser_titles slot's value (#24:
        browser_term_title), as a term page's rows say it. Paths as for the titles."""
        found = self.annotated(root, "browser_titles", [], (root,))
        if found is None:
            return {}
        enum = str(_annotations(found[0], SLOT_ANNOTATIONS)["browser_titles"]).split()[0]
        templates = {
            value: title
            for value, pv in (self.sv.get_enum(enum).permissible_values or {}).items()
            if (title := _annotations(pv, ENUM_VALUE_ANNOTATIONS).get("browser_term_title"))
        }
        for value, template in templates.items():
            missing = [
                p for p in _template_paths(template) if not self.has_path(root, p.split("."))
            ]
            if missing:
                raise SpecError(
                    f"browser_term_title of {enum} {value} uses {', '.join(missing)}, "
                    "which records do not have"
                )
        return templates

    def class_entry(self, name: str) -> dict[str, Any]:
        cls = self.sv.get_class(name)
        ann = _annotations(cls, CLASS_ANNOTATIONS)
        return {
            "name": name,
            "title": cls.title or name,
            "title_template": ann.get("browser_title"),
            "renderer": ann.get("browser_renderer"),
            "reviewer_template": ann.get("browser_reviewer"),
            "support_title": ann.get("browser_support"),
            "votes": str(ann.get("browser_votes", "")).split(),
            "description": cls.description,
            "ancestors": list(self.sv.class_ancestors(name))[1:],
            "slots": [self.slot_entry(s) for s in self.sv.class_induced_slots(name)],
        }

    def columns(self, cls: str, path: list[str], seen: tuple[str, ...]) -> list[dict[str, Any]]:
        """Annotated columns reachable through single-valued, class-valued slots."""
        out: list[dict[str, Any]] = []
        for slot in self.sv.class_induced_slots(cls):
            ann = _annotations(slot, SLOT_ANNOTATIONS)
            kind = self.kind(slot)
            here = [*path, slot.name]
            if "browser_column" in ann:
                out.append(self.column(slot, ann, kind, here))
            elif kind == "class" and not slot.multivalued and slot.range not in seen:
                out.extend(self.columns(self.shown(slot.range), here, (*seen, slot.range)))
        return out

    def previews(self, cls: str, path: list[str], seen: tuple[str, ...]) -> list[dict[str, Any]]:
        """Slots annotated browser_preview, found like columns; shown on row expand."""
        out: list[dict[str, Any]] = []
        for slot in self.sv.class_induced_slots(cls):
            ann = _annotations(slot, SLOT_ANNOTATIONS)
            here = [*path, slot.name]
            if "browser_preview" in ann:
                entry = self.slot_entry(slot)
                out.append(
                    {
                        **entry,
                        "name": "__".join(here),
                        "path": here,
                        "order": float(ann["browser_preview"]),
                    }
                )
            elif self.kind(slot) == "class" and not slot.multivalued and slot.range not in seen:
                out.extend(self.previews(self.shown(slot.range), here, (*seen, slot.range)))
        return out

    def column(
        self, slot: SlotDefinition, ann: dict[str, Any], kind: str, path: list[str]
    ) -> dict[str, Any]:
        enum = slot.range if kind == "enum" else None
        if kind == "class":
            field = ann.get("browser_field")
            if field is None:
                raise SpecError(
                    f"column {'.'.join(path)} has class range {slot.range}: "
                    "add browser_field to say which of its slots to show"
                )
            inner = {s.name: s for s in self.sv.class_induced_slots(slot.range)}
            if field not in inner:
                raise SpecError(f"browser_field {field!r} is not a slot of {slot.range}")
            kind = self.kind(inner[field])
            enum = inner[field].range if kind == "enum" else None
            path = [*path, field]
        if slot.multivalued and ann.get("browser_sortable"):
            raise SpecError(f"column {'.'.join(path)} is multivalued and cannot be sortable")
        return {
            "name": "__".join(path),
            "path": path,
            "order": float(ann["browser_column"]),
            "title": slot.title or _default_title(slot.name),
            "tab_titles": _tab_titles(ann.get("browser_tab_titles")),
            "description": slot.description,
            "kind": kind,
            "enum": enum,
            "multivalued": bool(slot.multivalued),
            "format": ann.get("browser_format"),
            "labels": ann.get("browser_labels"),
            "sortable": bool(ann.get("browser_sortable", False)),
            "search": bool(ann.get("browser_search", False)),
            "filter": bool(ann.get("browser_filter", False)),
            "default_sort": ann.get("browser_default_sort"),
        }


def _marked_classes(
    sv: SchemaView,
) -> tuple[str, str | None, str | None, str | None, str | None, str | None, str | None]:
    """The root, form, history, explained, vote form, addition form and profile form
    classes."""
    marked: dict[str, list[str]] = {
        "browser_root": [],
        "browser_form": [],
        "browser_history": [],
        "browser_explain": [],
        "browser_vote_form": [],
        "browser_addition_form": [],
        "browser_profile_form": [],
    }
    for name in sv.all_classes():
        ann = _annotations(sv.get_class(name), CLASS_ANNOTATIONS)
        for key, names in marked.items():
            if ann.get(key):
                names.append(name)
    roots = marked["browser_root"]
    if len(roots) != 1:
        raise SpecError(f"exactly one class needs browser_root: true, found {roots or 'none'}")
    singles = (
        "browser_form",
        "browser_history",
        "browser_explain",
        "browser_vote_form",
        "browser_addition_form",
        "browser_profile_form",
    )
    for key in singles:
        if len(marked[key]) > 1:
            raise SpecError(f"at most one class may have {key}, found {marked[key]}")
    form, history, explain, vote, addition, profile = (
        marked[k][0] if marked[k] else None for k in singles
    )
    return roots[0], form, history, explain, vote, addition, profile


def _history_title(sv: SchemaView, history_class: str | None) -> str | None:
    """The history section's title: the browser_history value, or "History" for ``true``.

    >>> _history_title(SchemaView(SCHEMA_PATH), "Decision")
    'Review history'
    """
    if history_class is None:
        return None
    value = _annotations(sv.get_class(history_class), CLASS_ANNOTATIONS)["browser_history"]
    text = str(value).strip()
    return "History" if text.lower() == "true" else text


def _check_slot_usage(sv: SchemaView) -> None:
    """Every slot_usage in the browser schema must refine a slot its parents have.

    Otherwise an upstream rename (say subject_label -> subject_name) would leave
    the annotation on a slot nothing fills, and the column would silently be empty.
    """
    for name in sv.all_classes(imports=False):
        cls = sv.get_class(name)
        parents = [p for p in [cls.is_a, *cls.mixins] if p]
        inherited = {s.name for p in parents for s in sv.class_induced_slots(p)}
        own = set(cls.attributes or {}) | set(cls.slots or [])
        for slot in cls.slot_usage or {}:
            if slot not in inherited and slot not in own:
                raise SpecError(
                    f"{name} refines slot {slot!r}, but {', '.join(parents) or 'it'} has no such "
                    "slot: was it renamed or removed in the evidence schema?"
                )


def _enum_values(sv: SchemaView, name: str) -> list[dict[str, Any]]:
    enum = sv.get_enum(name)
    return [
        {
            "value": value,
            "title": pv.title or value,
            "description": pv.description,
            "meaning": _annotations(pv, ENUM_VALUE_ANNOTATIONS).get("browser_meaning"),
            "support": _annotations(pv, ENUM_VALUE_ANNOTATIONS).get("browser_support"),
        }
        for value, pv in (enum.permissible_values or {}).items()
    ]


def _form_fields(
    sv: SchemaView, builder: _Builder, form_class: str, columns: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """The fields of a form class (the sign-off form, the vote form), checked."""
    fields = []
    column_names = {c["name"] for c in columns}
    for slot in sv.class_induced_slots(form_class):
        entry = builder.slot_entry(slot)
        ann = _annotations(slot, SLOT_ANNOTATIONS)
        widget = ann.get("browser_widget") or ("select" if entry["kind"] == "enum" else "text")
        options = _enum_values(sv, slot.range) if entry["kind"] == "enum" else None
        quick = str(ann.get("browser_quick", "")).split()
        lookup = ann.get("browser_lookup")
        if lookup is not None and lookup not in LOOKUPS:
            raise SpecError(
                f"browser_lookup on {slot.name} must be one of {', '.join(sorted(LOOKUPS))}, "
                f"not {lookup!r}"
            )
        unknown = [q for q in quick if q not in {o["value"] for o in options or []}]
        if unknown:
            raise SpecError(
                f"browser_quick on {slot.name} names {', '.join(unknown)}, "
                "which are not options of the field"
            )
        for option in options or []:
            if option["support"] not in (None, "supports", "disputes"):
                raise SpecError(
                    f"browser_support of {option['value']} must be supports or disputes, "
                    f"got {option['support']!r}"
                )
            missing = [
                p
                for p in _template_paths(option["meaning"])
                if p.replace(".", "__") not in column_names
            ]
            if missing:
                raise SpecError(
                    f"browser_meaning of {option['value']} uses {', '.join(missing)}, "
                    "which the table has no column for"
                )
        fields.append(
            {
                **entry,
                "widget": widget,
                "options": options,
                "quick": quick,
                "pattern": slot.pattern,
                "lookup": lookup,
            }
        )
    return fields


def _vote_spec(
    sv: SchemaView, builder: _Builder, vote_class: str, columns: list[dict[str, Any]]
) -> dict[str, Any]:
    """The vote form (#45): its fields, and the aspects of a support a vote can be about,
    each with the part of the box (browser_role) its thumbs go next to. Every evidence
    item class's browser_votes must name those aspects."""
    aspect_enum = str(
        _annotations(sv.get_class(vote_class), CLASS_ANNOTATIONS)["browser_vote_form"]
    )
    if aspect_enum not in sv.all_enums():
        raise SpecError(f"browser_vote_form of {vote_class} must name an enum, not {aspect_enum!r}")
    aspects = [
        {
            **value,
            "role": _annotations(pv, ENUM_VALUE_ANNOTATIONS).get("browser_role"),
            "statement": _annotations(pv, ENUM_VALUE_ANNOTATIONS).get("browser_statement"),
        }
        for value, pv in zip(
            _enum_values(sv, aspect_enum),
            (sv.get_enum(aspect_enum).permissible_values or {}).values(),
            strict=True,
        )
    ]
    for aspect in aspects:
        parts = _statement_parts(aspect["statement"])
        unknown = sorted(set(parts) - QUESTION_PARTS)
        if unknown:
            raise SpecError(
                f"browser_statement of {aspect_enum}.{aspect['value']} names {', '.join(unknown)}, "
                f"which a support box does not have ({', '.join(sorted(QUESTION_PARTS))})"
            )
    known = {a["value"] for a in aspects}
    for name in sv.all_classes():
        votes = str(_annotations(sv.get_class(name), CLASS_ANNOTATIONS).get("browser_votes", ""))
        unknown = [v for v in votes.split() if v not in known]
        if unknown:
            raise SpecError(
                f"browser_votes on {name} names {', '.join(unknown)}, which {aspect_enum} "
                f"does not have ({', '.join(sorted(known))})"
            )
    return {
        "class": vote_class,
        "fields": _form_fields(sv, builder, vote_class, columns),
        "aspect_enum": aspect_enum,
        "aspects": aspects,
    }


def _addition_spec(
    sv: SchemaView, builder: _Builder, form_class: str, columns: list[dict[str, Any]]
) -> dict[str, Any]:
    """The "Add support" form (#44): its title (the class title), its fields, the class an
    addition is recorded as, and the kind of evidence an addition is shown as
    (browser_support)."""
    ann = _annotations(sv.get_class(form_class), CLASS_ANNOTATIONS)
    record_class = str(ann["browser_addition_form"])
    if record_class not in sv.all_classes():
        raise SpecError(
            f"browser_addition_form of {form_class} must name a class, not {record_class!r}"
        )
    return {
        "class": form_class,
        "record_class": record_class,
        "title": sv.get_class(form_class).title,
        "support_title": ann.get("browser_support"),
        "fields": _form_fields(sv, builder, form_class, columns),
    }


def _profile_spec(
    sv: SchemaView, builder: _Builder, form_class: str, columns: list[dict[str, Any]]
) -> dict[str, Any]:
    """A reviewer's profile form (#65): its title (the class title), its fields, and the
    class a profile is recorded as."""
    ann = _annotations(sv.get_class(form_class), CLASS_ANNOTATIONS)
    record_class = str(ann["browser_profile_form"])
    if record_class not in sv.all_classes():
        raise SpecError(
            f"browser_profile_form of {form_class} must name a class, not {record_class!r}"
        )
    return {
        "class": form_class,
        "record_class": record_class,
        "title": sv.get_class(form_class).title,
        "fields": _form_fields(sv, builder, form_class, columns),
    }


def _term_page(
    columns: list[dict[str, Any]],
    roles: Mapping[str, list[str]],
    titles: Mapping[str, Any] | None,
    term_titles: Mapping[str, str],
) -> dict[str, Any] | None:
    """What a term page shows of each record (#24), when records have a Mondo term
    (browser_role: term): each statement without its subject (``templates``, chosen by
    the value at ``path``) and the verdict line (``lede``), with the table's columns
    except those it ``covered`` (the term's own, and what the sentence says). ``fields``
    are the values the index keeps for it beyond the columns, named like columns: the
    sentence's, the verdict line and the term's label (for the page's heading).

    >>> cols = [{"name": "term", "path": ["term"]}, {"name": "p__label", "path": ["p", "label"]},
    ...         {"name": "value", "path": ["value"]}, {"name": "score", "path": ["score"]}]
    >>> page = _term_page(cols, {"term": ["term"], "lede": ["why"]},
    ...                   {"path": ["p", "code"]}, {"x:syn": "“{value}” is a synonym of {other}"})
    >>> page["covered"], [f["name"] for f in page["fields"]]
    (['term', 'p__label', 'value'], ['p__code', 'value', 'other', 'why'])
    """
    term = roles.get("term")
    if term is None:
        return None
    path = titles["path"] if titles and term_titles else None
    named = list(dict.fromkeys(p for t in term_titles.values() for p in _template_paths(t)))
    covered = [
        c["name"]
        for c in columns
        if c["path"] in (term, roles.get("term_label"))
        or (path and c["path"][:-1] == path[:-1])
        or ".".join(c["path"]) in named
    ]
    have = {".".join(c["path"]) for c in columns if c["name"] not in covered}  # shown
    wanted = [path] if path else []
    wanted += [p.split(".") for p in named if p not in have]
    if roles.get("lede"):
        wanted.append(roles["lede"])
    if roles.get("term_label"):  # for the page's heading
        wanted.append(roles["term_label"])
    fields: list[dict[str, Any]] = []
    for p in wanted:
        if all(f["path"] != p for f in fields):
            fields.append({"name": "__".join(p), "path": list(p)})
    return {
        "path": path,
        "templates": dict(term_titles),
        "lede": roles.get("lede"),
        "covered": covered,
        "fields": fields,
    }


def _statement_parts(statement: str | None) -> list[str]:
    """The parts of a support box a vote's statement names ("{a x}" names x).

    >>> _statement_parts("{source_term} is {a mapping_predicate} for {term}.")
    ['source_term', 'mapping_predicate', 'term']
    >>> _statement_parts(None)
    []
    """
    return re.findall(r"\{(?:a )?(\w+)\}", statement or "")


def _template_paths(template: str | None) -> list[str]:
    """The record paths a template names.

    >>> _template_paths("I agree that {statement.subject_label} ({statement.subject})")
    ['statement.subject_label', 'statement.subject']
    >>> _template_paths(None)
    []
    """
    return re.findall(r"\{([\w.]+)\}", template or "")


def build_view_spec(schema_path: Path = SCHEMA_PATH) -> dict[str, Any]:
    """Compute the view spec for a browser schema.

    >>> spec = build_view_spec()
    >>> spec["default_sort"]
    {'column': 'inclusion_score__value', 'direction': 'desc'}
    """
    sv = SchemaView(str(schema_path))
    _check_slot_usage(sv)
    builder = _Builder(sv)
    root, form_class, history_class, explain_class, vote_class, addition_class, profile_class = (
        _marked_classes(sv)
    )

    keys, tabs, statuses = [], [], []
    for slot in sv.class_induced_slots(root):
        ann = _annotations(slot, SLOT_ANNOTATIONS)
        if ann.get("browser_key"):
            keys.append(slot.name)
        if ann.get("browser_status"):
            statuses.append(slot.name)
        if ann.get("browser_tab"):
            if builder.kind(slot) != "enum":
                raise SpecError(f"tab slot {slot.name} must have an enum range, not {slot.range}")
            tabs.append(slot)
    if len(keys) != 1:
        raise SpecError(f"exactly one slot of {root} needs browser_key: true, found {keys}")
    if len(tabs) > 1:
        raise SpecError(f"at most one tab slot, found {[t.name for t in tabs]}")
    if len(statuses) > 1:
        raise SpecError(f"at most one browser_status slot, found {statuses}")

    columns = sorted(builder.columns(root, [], (root,)), key=lambda c: c["order"])
    if not columns:
        raise SpecError("no slot has browser_column: the table would be empty")
    sorts = [c for c in columns if c["default_sort"]]
    if len(sorts) > 1:
        raise SpecError(f"only one default sort allowed, found {[c['name'] for c in sorts]}")
    for column in sorts:
        if column["default_sort"] not in ("asc", "desc"):
            raise SpecError(f"browser_default_sort must be asc or desc on {column['name']}")
        if not column["sortable"]:
            raise SpecError(f"default sort column {column['name']} must be browser_sortable")
    default_sort = (
        {"column": sorts[0]["name"], "direction": sorts[0]["default_sort"]} if sorts else None
    )
    # The review status column, which the list updates live from recent sign-offs.
    if statuses and statuses[0] not in [c["name"] for c in columns]:
        raise SpecError(f"browser_status slot {statuses[0]} must also be a browser_column")

    form = (
        {"class": form_class, "fields": _form_fields(sv, builder, form_class, columns)}
        if form_class is not None
        else None
    )
    vote = _vote_spec(sv, builder, vote_class, columns) if vote_class is not None else None
    addition = (
        _addition_spec(sv, builder, addition_class, columns) if addition_class is not None else None
    )
    profile = (
        _profile_spec(sv, builder, profile_class, columns) if profile_class is not None else None
    )

    # Overlays: browser subclasses that add display hints to imported classes; the
    # front end shows any instance of the parent as the overlay.
    overlays = builder.overlays
    roles = builder.roles(root, [], (root,))

    tab = tabs[0] if tabs else None
    tab_values = {v["value"] for v in _enum_values(sv, tab.range)} if tab else set()
    for column in columns:
        unknown = sorted(set(column["tab_titles"]) - tab_values)
        if unknown:
            raise SpecError(f"column {column['name']}: browser_tab_titles names no tab {unknown}")
    return {
        "schema": {
            "id": sv.schema.id,
            "name": sv.schema.name,
            "version": sv.schema.version,
            "title": sv.schema.title,
        },
        "root": root,
        "key": keys[0],
        "title_template": _annotations(sv.get_class(root), CLASS_ANNOTATIONS).get("browser_title"),
        "title_templates": builder.title_templates(root),
        "labels": builder.enum_labels(),
        "tabs": {"slot": tab.name, "values": _enum_values(sv, tab.range)} if tab else None,
        "columns": columns,
        "preview": sorted(builder.previews(root, [], (root,)), key=lambda p: p["order"]),
        "default_sort": default_sort,
        "classes": {name: builder.class_entry(name) for name in sorted(sv.all_classes())},
        "enums": {name: _enum_values(sv, name) for name in sorted(sv.all_enums())},
        "form": form,
        "vote": vote,
        "addition": addition,
        "profile": profile,
        "history": history_class,
        "history_title": _history_title(sv, history_class),
        "status": statuses[0] if statuses else None,
        "overlays": overlays,
        "roles": roles,
        "lede": roles.get("lede"),
        "term_page": _term_page(
            columns, roles, builder.title_templates(root), builder.term_titles(root)
        ),
        "explain": explain_class,
    }
