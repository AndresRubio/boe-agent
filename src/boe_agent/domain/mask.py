"""The character BDNS masks a natural person with, and the only definition of where it counts.

- The pattern is tied to the schema CHECK `'%*%'`, any position: the two change together.
- It says which character it is and where, not what to do with a masked row.
- `db/versioned_grants.py` applies the predicates again before writing, as the last line of defence.
- Nothing is ever unmasked."""

#: What BDNS masks a name with (`"****1234* NOMBRE APELLIDO"`); CHECKs reject it in any position.
MASK_PATTERN = "*"


def is_initial_mask(value: str) -> bool:
    """True if `value`, stripped, starts with the mask: the way BDNS hides a natural person's name.

    It strips first because BDNS pads other fields with spaces."""
    return value.strip().startswith(MASK_PATTERN)


def contains_mask(value: str) -> bool:
    """True if the mask appears anywhere, the mirror of `NOT LIKE '%*%'`.

    That is what separates "a natural person" from "a row that cannot be written"."""
    return MASK_PATTERN in value
