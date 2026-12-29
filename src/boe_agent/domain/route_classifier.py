"""The award route of a call, read from its title by an ordered regex: the first rule that matches decides.

- The class is always one of `award_route.CLASSES`.
- `VERSION` changes with any change of pattern or order: a test pins what `regex-v1` measured."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import NamedTuple

from boe_agent.domain.award_route import CLASSES, Pair, evaluable_set

METHOD = "regex"
VERSION = "regex-v1"


@dataclass(frozen=True)
class Classification:
    """The class of a title and the rule that decided it.

    `rule` is a code of `docs/labelling-guide.md` (`R1`, `R1+D`, `R2` to `R7`, `R4-PAC` for the CAP trap) or
    `"none"`, so it can be compared with the prefix of a label's `note`."""

    route_class: str
    rule: str


def normalize(title: str) -> str:
    """`casefold`, without diacritics (NFKD) and with spaces collapsed. SQL search has its own normalisation."""
    without_markers = "".join(
        c for c in unicodedata.normalize("NFKD", title) if not unicodedata.combining(c)
    )
    return " ".join(without_markers.casefold().split())


# Shared pieces, over the normalised text (Spanish, Catalan, Galician).

#: The instrument is an agreement; `\b` leaves out "conveniencia".
_AGREEMENT = r"\bconveni(?:o|os|s)?\b"

#: A direct award in so many words (guide R2). Every branch needs "directa" next to concesión or subvención, so
#: "Línea Directa de Innovación" and the CAP "ayudas directas" do not match.
_DIRECT = (
    r"\bconcess?io(?:n|nes)? direct(?:a|as|e|es)\b"  # concesión / concessió directa
    r"|\bsubv(?:\.|encion|enciones|encio|encions) direct(?:a|as|e|es)\b"
    r"|\bde (?:forma|manera) directa\b"
    r"|\b(?:concedid|otorgad|adjudicad)\w* directamente\b"
    r"|\bnominativ\w*"  # nominativa, -o, -as, -es, -ament, -amente
    r"|\bexcepcional(?:es)?\b"
    r"|\b(?:excluid|exceptuad|exent)\w* de (?:la )?conc[ou]rrencia\b"
    r"|\bsin conc[ou]rrencia\b"
)

#: R6: a single recipient. Head and entity are singular, so "subvenciones a asociaciones" does not match.
_SINGULAR_HEAD = r"(?:subvencion|subvencio|subv\.|ayuda|axuda|aportacion|aportacio)"
_SINGULAR_ENTITY = (
    # Private and third sector organisations.
    r"(?:asociacion|associacio|fundacion|fundacio|club|cofradia|confraria"
    r"|hermandad|germandat|federacion|federacio|parroquia|ampa|agrupacion|agrupacio"
    r"|sociedad|societat|cooperativa|colegio|entidad|entitat|comunidad|comunitat"
    r"|orfeon|coral|banda(?! ancha)|pena|cruz roja|caritas"
    # Public bodies that receive a grant.
    r"|ayuntamiento|ajuntament|concello|diputacion|diputacio|mancomunidad|mancomunitat"
    r"|comarca|consorcio|consorci|patronato|universidad|universitat)"
)
#: Optional preposition and article, since many titles name the recipient bare. Not "para", which introduces the
#: purpose ("para la sociedad de la información").
_RECIPIENT = r"(?:(?:a|al|ao|a favor de) )?(?:la |el |l['’`] ?)?"

#: (rule, pattern on the normalised title, class) in the order of precedence of `docs/labelling-guide.md`:
#: agreement before direct, the traps before the word "directa".
_RULES: tuple[tuple[str, re.Pattern[str], str], ...] = (
    # R1+D: an agreement that also says the grant is direct is still an agreement.
    ("R1+D", re.compile(rf"^(?=.*{_AGREEMENT})(?=.*(?:{_DIRECT}))"), "agreement"),
    # R1: the title names the instrument as an agreement.
    ("R1", re.compile(_AGREEMENT), "agreement"),
    # R4, the trap: CAP direct payments, before any "directa".
    (
        "R4-PAC",
        re.compile(
            r"\bpagos? directos?\b"
            r"|\bayudas directas a la (?:agricultura|ganaderia)\b"
            r"|\b(?:pago|ayuda) complementari[oa]\b.*\bjovenes agricultor"
        ),
        "competitive",
    ),
    # R2: an explicit direct award.
    ("R2", re.compile(_DIRECT), "direct_award"),
    # R3: explicit competition, contest or prizes, and their Catalan forms.
    (
        "R3",
        re.compile(
            r"\bconc[ou]rrencia competitiva\b"
            r"|\bconcurs(?:o|os)?\b(?! de (?:acreedores|creditors))"
            r"|\bpremi(?:o|os|s)?\b"
        ),
        "competitive",
    ),
    # R4: open but not competitive; it goes to the nearest class, marked.
    ("R4", re.compile(r"\bconc[ou]rrencia non? competitiva\b"), "competitive"),
    # R5: allocations to political groups or parties, set without a call.
    (
        "R5",
        re.compile(
            r"\bgrup(?:o|os|s)? (?:politic|municipal|parlamentari)\w*"
            r"|\b(?:formaciones|partidos) politic\w*"
        ),
        "direct_award",
    ),
    # R6: one grant, in the singular, to one named entity in the singular.
    (
        "R6",
        re.compile(rf"\b{_SINGULAR_HEAD} {_RECIPIENT}{_SINGULAR_ENTITY}\b"),
        "direct_award",
    ),
    # R7: a call open to a class of applicants (convoca, convocatoria, bases).
    (
        "R7",
        re.compile(
            # Also Galician "convócase(n)" and Catalan "convoquen"; not "convocadas" nor "convocante".
            r"\bconvoca(?:n|r|se|nse|toria|torias|tories)?\b|\bconvoquen\b"
            r"|\bbases (?:regulador|que rigen|especific|generales)\w*"
            r"|^bases\b|\bbbrr\b"  # BBRR: short for "bases reguladoras"
        ),
        "competitive",
    ),
)

assert all(route_class in CLASSES for _, _, route_class in _RULES)


def classify(title: str) -> Classification:
    """The first rule of `_RULES` that matches the normalised title; otherwise `undetermined` (R8)."""
    text = normalize(title)
    for rule, pattern, route_class in _RULES:
        if pattern.search(text):
            return Classification(route_class, rule)
    return Classification("undetermined", "none")


EVALUATED_STRATA = ("ESTADO", "AUTONOMICA", "LOCAL", "OTROS", "ALL")
CLASS_ORDER = ("direct_award", "competitive", "agreement", "undetermined")
assert set(CLASS_ORDER) == CLASSES


class Evaluation(NamedTuple):
    """The measure of one stratum, or all: the labelled by predicted matrix, precision and recall per class, and the
    direct award share as labelled and as predicted. All are pairs: no predictions is `0/0`, not 0 %."""

    stratum: str
    rows: int
    matrix: dict[tuple[str, str], int]
    precision: dict[str, Pair]
    recall: dict[str, Pair]
    direct_labelled: Pair
    direct_predicted: Pair


def _measure_stratum(stratum: str, pairs: list[tuple[str, str]]) -> Evaluation:
    matrix = {(a, b): 0 for a in CLASS_ORDER for b in CLASS_ORDER}
    for labelled, predicted in pairs:
        matrix[(labelled, predicted)] += 1
    precision, recall = {}, {}
    for route_class in CLASS_ORDER:
        hits = matrix[(route_class, route_class)]
        predicted_total = sum(matrix[(a, route_class)] for a in CLASS_ORDER)
        labelled_total = sum(matrix[(route_class, b)] for b in CLASS_ORDER)
        precision[route_class] = Pair(hits, predicted_total, f"predicted {route_class} in {stratum}")
        recall[route_class] = Pair(hits, labelled_total, f"labelled {route_class} in {stratum}")
    rows = len(pairs)
    population = f"calls of {stratum}"
    return Evaluation(
        stratum, rows, matrix, precision, recall,
        Pair(sum(1 for a, _ in pairs if a == "direct_award"), rows, population),
        Pair(sum(1 for _, b in pairs if b == "direct_award"), rows, population),
    )


def evaluate(labels, classify=classify) -> tuple[Evaluation, ...]:
    """Measures `classify` on the labelled rows, per stratum of `EVALUATED_STRATA` and all together.

    Raises `UnlabelledSet` if a stratum that is not exempt has too few labels."""
    evaluable = evaluable_set(labels)
    pairs: list[tuple[str, str, str]] = []
    for e in evaluable:
        assert e.award_route is not None  # evaluable_set returns only labelled rows
        pairs.append((e.level1, e.award_route, classify(e.call_title).route_class))
    output = [
        _measure_stratum(stratum, [(a, b) for n, a, b in pairs if n == stratum])
        for stratum in EVALUATED_STRATA[:-1]
    ]
    output.append(_measure_stratum("ALL", [(a, b) for _, a, b in pairs]))
    return tuple(output)
