"""Where ids link to (#38): a URL template per prefix, from ``config/links.yaml``.

The front end builds every id's link from these templates. Prefixes with a template
link straight to the source; the rest go through the ``default`` (bioregistry.io).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml


class LinksError(ValueError):
    """``config/links.yaml`` is malformed."""


def check_links(config: dict[str, Any]) -> dict[str, Any]:
    """The link templates, checked: every template must say where the id goes.

    >>> check_links({"default": "https://bioregistry.io/{prefix}:{id}",
    ...              "prefixes": {"OMIM": "https://omim.org/entry/{id}"}})["prefixes"]
    {'OMIM': 'https://omim.org/entry/{id}'}
    >>> check_links({"default": "https://bioregistry.io/{prefix}:{id}",
    ...              "prefixes": {"OMIM": "https://omim.org/entry"}})
    Traceback (most recent call last):
    ...
    mondo_evidence_browser.links.LinksError: the link template for OMIM has no {id}: https://omim.org/entry
    """
    default = config.get("default")
    prefixes = config.get("prefixes") or {}
    if not isinstance(default, str) or "{id}" not in default:
        raise LinksError(f"the default link template has no {{id}}: {default!r}")
    for prefix, template in prefixes.items():
        if not isinstance(template, str) or "{id}" not in template:
            raise LinksError(f"the link template for {prefix} has no {{id}}: {template}")
    return {"default": default, "prefixes": dict(prefixes)}


def load_links(path: Path) -> dict[str, Any]:
    """The checked link templates in ``path``."""
    return check_links(yaml.safe_load(path.read_text()) or {})
