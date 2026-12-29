"""The NIFs of a line as links to their dossier, and the masking of a natural person's NIF.

A token is linked only if `domain.dossier_input.classify` calls it a `Nif` without the shape of a
natural person: the development database holds unmasked DNI and NIE, and a demo shared on screen
builds no dossier of a person. Nothing is ever unmasked.

A natural person is a NIF of that shape with at least one digit: the K, L and M forms also match
nine-letter words (`MOVILIDAD`, `LANZAROTE`), which are neither masked nor linked.

Masking covers what is drawn. Typed searches also go through `is_person_search`, and the chat's log
line through `mask_for_log`, which adds emails, phones and IBANs.
"""

import re
import unicodedata
from collections.abc import Callable

from markupsafe import Markup, escape

from boe_agent.domain.dossier_input import Nif, classify
from boe_agent.domain.mask import MASK_PATTERN
from boe_agent.domain.nif import has_natural_person_shape

#: Nine alphanumerics on their own, with or without the `nif:` prefix of the keys. Only for `link`.
_TOKEN = re.compile(r"(?<![0-9A-Za-z*])(?:nif:)?([0-9A-Za-z]{9})(?![0-9A-Za-z*])")

#: Prefixes glued to a NIF, in any case. They stay as typed before its mask (`dni12345678z` → `dni****5678*`).
_PREFIX = r"(?:[Ee][Ss]|[Nn][Ii][FfEe]|[Dd][Nn][Ii])"

#: What `mask_persons` covers once the separated forms are done. A `*` is an edge like any other, or
#: markdown bold (`**12345678Z**`) would leave the NIF whole. A mask never matches again: its four
#: digits sit between asterisks.
_TOKEN_TO_MASK = re.compile(
    rf"(?<![0-9A-Za-z])(?P<prefix>(?:nif:)?{_PREFIX}?)([0-9A-Za-z]{{9}})(?![0-9A-Za-z])")

#: A DNI or NIE written with separators (`12.345.678-Z`, `12 345 678Z`), for masking only: it is never
#: linked. `demo_chat.mask` in `deploy/demo_roles.sql` is its SQL twin, and a test compares them.
#: Left open on purpose: grouped digits, a space and the letter (`12 345 678 Z`), which an upper-case
#: title with a figure and a `Y` would match, and non-ASCII digits or other separators.
_CONTROL_LETTERS = "TRWAGMYFPDXBNJZSQVHLCKE"
_WITH_SEPARATORS = re.compile(
    rf"(?<![0-9A-Za-z])(?P<prefix>{_PREFIX})?(?:"
    r"[0-9](?:\.?[0-9]){7}[-.]?[A-Za-z]"
    r"|[XYZxyz][- ]?[0-9](?:\.?[0-9]){6}[-.]?[A-Za-z]"
    rf"|(?:[XYZxyz][- ]?[0-9]{{7}}|[0-9]{{8}}) [{_CONTROL_LETTERS}]"
    r"|(?:[0-9]{2}[-, ][0-9]{3}[-, ][0-9]{3}|[0-9]{4}[- ][0-9]{4})-?[A-Za-z]"
    r")(?![0-9A-Za-z])"
)


def is_person_nif(value: str) -> bool:
    """`True` if `value` is a NIF with the shape of a natural person and at least one digit: without
    the digit, words such as `MOVILIDAD` would be masked in the middle of a text. The rule is here
    and not in `domain/nif.py` because it is about what the demo draws."""
    if not value.strip():
        return False
    entry = classify(value)
    return (
        isinstance(entry, Nif)
        and has_natural_person_shape(entry.value)
        and any(c.isdigit() for c in entry.value)
    )


def is_linkable(value: str) -> bool:
    """`True` if `value` is a published NIF that is not a natural person's. `not is_person_nif` would
    not do: `MOVILIDAD` is no person and no NIF to link either."""
    if not value.strip():
        return False
    entry = classify(value)
    return isinstance(entry, Nif) and not has_natural_person_shape(entry.value)


def link(text, *, without_link: frozenset[str] = frozenset()) -> Markup:
    """`text` escaped, with each linkable NIF linked to `/dossier/<NIF>`; `None` is the empty string.

    The lines stay the command's, byte for byte: the link is only how they are drawn. `without_link`
    (upper case) holds the buyers' NIFs, which stay as text: their dossier would show what they won,
    which is almost always nothing, and only the app knows who they are."""
    text = "" if text is None else str(text)
    fragments = []
    copied = 0
    for m in _TOKEN.finditer(text):
        if not is_linkable(m.group(1)) or m.group(1).upper() in without_link:
            continue
        fragments.append(escape(text[copied:m.start()]))
        fragments.append(
            Markup('<a href="/dossier/{}">{}</a>').format(m.group(1).upper(), m.group(0)))
        copied = m.end()
    fragments.append(escape(text[copied:]))
    return Markup("").join(fragments)


def linkable_nifs(text, *, without_link: frozenset[str] = frozenset()) -> tuple[str, ...]:
    """The NIFs of `text` that `link` would link, in upper case, in order and once each. The chat card
    offers a dossier for each NIF of the question."""
    text = "" if text is None else str(text)
    nifs = (m.group(1).upper() for m in _TOKEN.finditer(text) if is_linkable(m.group(1)))
    return tuple(dict.fromkeys(nif for nif in nifs if nif not in without_link))


def _masked(value: str) -> str:
    """The BDNS mask of a NIF already in upper case and without separators."""
    return MASK_PATTERN * 4 + value[4:8] + MASK_PATTERN


def mask_persons(text) -> str:
    """`text` with each natural person's NIF masked as BDNS does (`12345678Z` → `****5678*`), also when
    written with separators; a glued prefix stays. `None` is the empty string.

    It masks at drawing time and not in the database: the evaluator compares the real rows."""
    text = "" if text is None else str(text)

    def mask_separated(m: re.Match) -> str:
        prefix = m.group("prefix") or ""
        value = re.sub(r"[-., ]", "", m.group(0)[len(prefix):]).upper()
        return prefix + _masked(value) if is_person_nif(value) else m.group(0)

    def mask_token(m: re.Match) -> str:
        value = m.group(2)
        if not is_person_nif(value):
            return m.group(0)
        return m.group("prefix") + _masked(value.upper())

    return _TOKEN_TO_MASK.sub(mask_token, _WITH_SEPARATORS.sub(mask_separated, text))


def _fold(c: str) -> str:
    """`c` as the search matches it: ASCII stays, a character that without accents and in upper case
    is one ASCII character becomes it (`á` → `A`, `ſ` → `S`), and any other is a space, an edge.

    PostgreSQL turns some non-ASCII letters into ASCII ones, so `12345678á` matches `12345678A`.
    Folding too much only refuses more; joining what the database splits would not. So it decomposes
    with `NFD`, never `NFKD`, and `test_links_search.py` checks the whole basic plane."""
    if c.isascii():
        return c
    folded = "".join(
        x for x in unicodedata.normalize("NFD", c) if not unicodedata.combining(x)).upper()
    return folded if len(folded) == 1 and folded.isascii() else " "


#: The one replacement of `normalize_search` that ends in ASCII: it turns `Ã‰` into `É` and then into
#: `E`, so `K1234Ã‰67L` matches `K1234E67L`. The others give an `Ñ`, which no NIF holds.
_ASCII_REPLACEMENT = ("Ã‰", "É")


#: Seven digits in a row already tell more than the mask shows (four of a NIF's).
_SEVEN_DIGITS = re.compile(r"[0-9]{7}")


def _has_seven_digits(text: str) -> bool:
    """`True` if a space-separated chunk, with everything but ASCII letters and digits removed, holds
    seven digits in a row, unless the chunk as typed is exactly an organisation's NIF.

    A `to_tsvector` lexeme never crosses a space, so this needs no knowledge of how the parser cuts
    hosts, emails or dotted numbers."""
    for chunk in text.split():
        if is_linkable(chunk):
            continue
        clean = "".join(c for c in chunk if c.isascii() and c.isalnum())
        if _SEVEN_DIGITS.search(clean):
            return True
    return False


def is_person_search(text) -> bool:
    """`True` if searching `text` could confirm the hidden digits of a natural person's NIF: seven
    digits in a row, or, once folded as the search folds it, a person's NIF or something to mask.

    Matching is by whole lexemes, so only one of the NIF's lexemes confirms it. It also refuses phones,
    dates and long references. It lets through a NIF stored in groups of under seven digits
    (`1234 5678Z`), since refusing those would refuse years and short numbers."""
    text = "" if text is None else str(text).replace(*_ASCII_REPLACEMENT)
    folded = "".join(_fold(c) for c in text)
    return (
        _has_seven_digits(text)
        or is_person_nif(folded)
        or mask_persons(folded) != folded
    )


def _mask_iban(m: re.Match[str]) -> str:
    """`[IBAN]` if the match is an IBAN, else unchanged. All digits after the first four is enough (a
    miscopied Spanish IBAN); with letters there the ISO 13616 check must pass, or hexadecimal
    fingerprints (`af06b740fe82537a`) would be masked. One in 97 passes by chance."""
    compact = re.sub(r"[ -]", "", m.group(0)).upper()
    if compact[4:].isdigit():
        return "[IBAN]"
    digits = "".join(str(int(c, 36)) for c in compact[4:] + compact[:4])
    return "[IBAN]" if int(digits) % 97 == 1 else m.group(0)


#: In this order, and before persons: `612345678@gmail.com` starts like a phone. A lower-case IBAN only
#: unspaced, or grouping eats the next word. A phone only in its usual groupings, or a CPV
#: (`72000000-5`) passes for one. Some contacts escape and some amounts are masked: it is a log line.
_CONTACTS: tuple[tuple[re.Pattern[str], str | Callable[[re.Match[str]], str]], ...] = (
    (re.compile(r"(?<![\w.+-])[\w.+-]+(?:'[\w.+-]+)*@[\w-]+(?:\.[\w-]+)+"), "[email]"),
    (re.compile(
        r"(?<![0-9A-Za-z])[A-Za-z]{2}[0-9]{2}"
        r"(?: ?[0-9A-Za-z]{10,30}|(?:[ -][0-9A-Z]{4}){2,7}(?:[ -][0-9A-Z]{1,3})?)"
        r"(?![0-9A-Za-z])"), _mask_iban),
    (re.compile(
        r"(?<![0-9A-Za-z])(?:(?:\+|00)?34[ -]?)?[6-9]"
        r"(?:[0-9]{8}|[0-9]{2}(?:[ -][0-9]{3}){2}|[0-9]{2}(?:[ .-][0-9]{2}){3}"
        r"|[0-9][ .-][0-9]{3}(?:[ .-][0-9]{2}){2})"
        r"(?![0-9A-Za-z])(?![.,][0-9]{1,2}(?![0-9]))"), "[phone]"),
)


def mask_for_log(text) -> str:
    """`text` with emails, IBANs and phones replaced by `[email]`, `[IBAN]` and `[phone]`, and persons
    masked as `mask_persons` does. `None` is the empty string.

    Only for the log: the `chat.question` line keeps what the visitor typed and may travel to
    CloudWatch. On screen, a nine-digit amount must not read as a phone."""
    text = "" if text is None else str(text)
    for pattern, replacement in _CONTACTS:
        text = pattern.sub(replacement, text)
    return mask_persons(text)


def for_chat(text, *, without_link: frozenset[str] = frozenset()) -> Markup:
    """A chat cell or explanation: persons masked first, then the NIFs linked except `without_link`."""
    return link(mask_persons(text), without_link=without_link)
