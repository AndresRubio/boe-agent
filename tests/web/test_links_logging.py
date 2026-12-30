"""The mask of the chat's log line: that of natural persons plus the emails, phones and IBANs a
visitor types.

Apart from `test_links.py`: the parity with `demo_chat.mask` reads that file's tables, and this mask
has no SQL twin.
"""

import time

import pytest

from boe_agent.web.links import mask_for_log, mask_persons


@pytest.mark.parametrize("entry, output", (
    # Emails.
    ("write to me at ana.garcia@gmail.com", "write to me at [email]"),
    ("JOSÉ_PÉREZ+demo@mail.example.es", "[email]"),
    ("ana@sub.domain.org.", "[email]."),                   # the final dot is not the email's
    ("WHERE x ILIKE '%ana@x.es%'", "WHERE x ILIKE '%[email]%'"),   # copied into the SQL
    ("612345678@gmail.com", "[email]"),                    # an email that starts with digits
    ("12345678z@gmail.com", "[email]"),                    # ...or with a DNI: taken whole too
    ("o'neil@x.es", "[email]"),                            # an apostrophe inside the name
    ("WHERE x = 'ana@x.es'", "WHERE x = '[email]'"),       # ...and that of the literal stays
    # Phones.
    ("my mobile is 612345678", "my mobile is [phone]"),
    ("612 345 678", "[phone]"),
    ("612-34-56-78", "[phone]"),
    ("91 234 56 78", "[phone]"),
    ("+34 612345678", "[phone]"),
    ("+34612345678", "[phone]"),
    ("0034 612 345 678", "[phone]"),
    ("(712345678)", "([phone])"),
    ("tel:812345678", "tel:[phone]"),
    ("612345678,612345679", "[phone],[phone]"),            # a list without spaces
    ("Tel.612345678", "Tel.[phone]"),                      # a dot before
    ("612.34.56.78", "[phone]"),                           # dotted groups that cannot be an amount
    ("91.234.56.78", "[phone]"),
    ("34612345678", "[phone]"),                            # 34 without the `+`
    ("34 612 345 678", "[phone]"),
    # IBANs.
    ("ES9121000418450200051332", "[IBAN]"),
    ("ES91 2100 0418 4502 0005 1332", "[IBAN]"),
    ("es91 2100 0418 4502 0005 1332", "[IBAN]"),
    ("ES91-2100-0418-4502-0005-1332", "[IBAN]"),
    ("GB29 NWBK 6016 1331 9268 19", "[IBAN]"),
    ("IBAN ES91 2100 0418 4502 0005 1332 in the name of", "IBAN [IBAN] in the name of"),
    ("ES91 2100 0418 4502 0005 1332 from Ana", "[IBAN] from Ana"),   # the next word is not eaten
    ("GB29NWBK60161331926819", "[IBAN]"),             # letters and unspaced: its check digits pass
    ("es9121000418450200051332", "[IBAN]"),
    ("ES9121000418450200051333", "[IBAN]"),           # all digits: masked though the check fails
    ("ES91 21000418450200051332", "[IBAN]"),          # one space after the first four
    # Persons too, and everything in one string.
    ("ana@x.es, 612345678 and ES9121000418450200051332 of 12345678Z",
     "[email], [phone] and [IBAN] of ****5678*"),
    (None, ""),
))
def test_redacts_contacts(entry, output):
    assert mask_for_log(entry) == output


@pytest.mark.parametrize("text", (
    # With letters after the first four, only a passing check makes it an IBAN: fingerprints and
    # hexadecimal identifiers fail it.
    "fingerprint af06b740fe82537a",
    "hash ab12cdef0123456789abcdef01234567",
    "documentId=EB8219B625756308C1258287002C69C0",
    "boe-demo-gemma4:af06b740fe82537a",
    # The tail of a UUID (from `urlBR` in `tests/fixtures/grants_nif_Q2866001G.json`) passes the
    # check by chance, so it must not even reach it: after the first four of an unspaced IBAN a
    # space may come, never a hyphen.
    "https://dipcas.sedelectronica.es/transparency/9972860f-c174-4838-ad52-4ff2a03fe573/",
    "over 600.000.000 euros",           # a dotted figure is an amount
    "amount 612.345.678,90",
    "612345678,50",                     # with decimals, too
    "612345678.50",
    "612.345.678",                      # three dotted groups of three: an amount
    "91.234.567",
    "61.234.567,89",
    "6123456789",                       # ten digits
    "61234567",                         # eight
    "512345678",                        # no phone starts with 5
    "cpv 72000000-5",                   # a CPV with its check digit
    "posts 7 8 9 10 11 12",             # loose digits
    "612 345 6789",
    "2025-06-12", "BOE-B-2025-12345", "15/01/2025",
    "call_id IN (812345, 912345)",
    "SELECT 1 WHERE a @@ to_tsquery('x')", "x @> y", "a@@b",
    "@user", "a@b",                     # without a dotted domain there is no email
    "boe-demo-gemma4:612345678abc",     # a model name with its fingerprint
    "qwen2.5:3b",
    "ES2025", "ES12345678", "ES91 2100",
    "2025 plan for 7 towns",
))
def test_leaves_what_is_not_a_contact(text):
    assert mask_for_log(text) == text


def test_a_long_token_without_at_sign_is_not_slow():
    # Without a left edge the email's name was read again from every letter (40,000 letters, 5 s).
    start = time.perf_counter()
    mask_for_log("a" * 50_000)
    assert time.perf_counter() - start < 1


@pytest.mark.parametrize("text", (
    "12345678Z", "X-1234567-L", "nif:K1234567A", "ES12345678Z", "**12345678Z**",
    "A08435356", "MOVILIDAD", "", " "))
def test_persons_come_out_as_the_screen_masks_them(text):
    assert mask_for_log(text) == mask_persons(text)
