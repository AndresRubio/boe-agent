"""The normalised key of a BDNS grantor: a triple of levels.

- It merges only spellings of the same string (spaces and case), never accents, punctuation or word order:
  no measurement supports it.
- An absent level is `None`, never the empty string."""

#: Separates the levels in the generated column of migration `0012`. U+001F: no level holds it, which the parser
#: and a CHECK ensure.
SEPARATOR = "\x1f"

#: "The source did not publish this level". U+001E, not the empty string, which `0007` forbids.
ABSENT = "\x1e"


def _level(value: str | None) -> str | None:
    """One level with spaces collapsed and casefolded, or `None`.

    On the measured population anything more merged no spelling and broke real names such as `ALICANTE/ALACANT`."""
    if value is None:
        return None
    normalized = " ".join(value.split()).casefold()
    return normalized or None


def grantor_key(
    level1: str, level2: str | None, level3: str | None
) -> tuple[str, str | None, str | None]:
    """The normalised triple of a grantor. Raises `ValueError` if the first level is empty.

    `grants` requires `level1`; the other two are missing in the source at times, and that is data."""
    first = _level(level1)
    if first is None:
        raise ValueError("a grantor without `level1` is not a grantor")
    return first, _level(level2), _level(level3)
