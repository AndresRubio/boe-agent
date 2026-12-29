"""Tests of `boe_agent.domain.canonical`, the serialization that the content hashes of L0 and L1 are computed over.

That the stored bytes are the hashed ones is checked against Postgres in `tests/db/test_redacted_pages.py`."""

import json

from tests.support import grants_server

from boe_agent.domain.canonical import canonical_hash, serialize_canonical

ONE_ORGANISATION = {"id": 1, "beneficiario": "A28000000 ORG ONE", "importe": 10.5}
OTHER_ORGANISATION = {"id": 2, "beneficiario": "B28000001 ORG TWO", "importe": 20.0}


class TestCanonicalSerialization:
    """The same content has to give the same bytes, or every rerun would look like a correction and grow L0."""

    def test_the_whole_day_serializes_the_same_with_shuffled_keys(self):
        # All 600 real records with their keys reversed: a case of two or three keys could pass by chance.
        records = grants_server.day_records()
        shuffled = [dict(reversed(list(r.items()))) for r in records]
        assert [list(r) for r in shuffled] != [list(r) for r in records]

        # Compared outside the `assert`: pytest's diff of two 500 kB strings hangs in difflib.
        one, other = serialize_canonical(shuffled), serialize_canonical(records)
        same = one == other
        first_difference = next(
            (i for i, (x, y) in enumerate(zip(one, other)) if x != y), min(len(one), len(other))
        )
        assert same, f"they differ from character {first_difference}: {one[first_difference:first_difference + 60]!r}"

    def test_the_order_of_records_does_matter(self):
        # Sorting them would hide a correction that only moves records.
        assert serialize_canonical(
            [ONE_ORGANISATION, OTHER_ORGANISATION]
        ) != serialize_canonical([OTHER_ORGANISATION, ONE_ORGANISATION])

    def test_it_does_not_escape_non_ascii_characters(self):
        canonical = serialize_canonical([{"descripcion": "ES - ESPAÑA "}])
        assert "ESPAÑA" in canonical
        assert "\\u" not in canonical

    def test_a_lone_surrogate_is_written_escaped_and_comes_back(self):
        # `json.loads` takes half a UTF-16 pair and UTF-8 does not. A character outside the BMP is a whole pair.
        records = [{"titulo": "ONE \ud800 TWO \udfff THREE \\\udc00 ESPAÑA 😀"}]
        canonical = serialize_canonical(records)
        assert "\\ud800 TWO \\udfff THREE \\\\\\udc00 ESPAÑA 😀" in canonical
        assert json.loads(canonical) == records
        assert len(canonical_hash(canonical)) == 64
