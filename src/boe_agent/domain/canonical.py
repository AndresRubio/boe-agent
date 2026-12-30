"""Canonical serialisation and content hash, standard library only.

L0 and the grants parser share it, and the parser cannot import `psycopg` through the store."""

import hashlib
import json


def serialize_canonical(records: list[dict]) -> str:
    """The canonical text of a page's records: same keys and values, same bytes, on any run.

    Keys are sorted and there is no incidental space; record order is kept, since position is part of what was seen.
    A lone UTF-16 surrogate is written as its JSON escape, so the page can be hashed and stored."""
    canonical = json.dumps(
        records, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    )
    # UTF-8 only rejects lone surrogates, and `backslashreplace` writes them as JSON does.
    return canonical.encode("utf-8", "backslashreplace").decode("utf-8")


def canonical_hash(canonical: str) -> str:
    """sha256 (hex) of the UTF-8 bytes of the canonical text."""
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
