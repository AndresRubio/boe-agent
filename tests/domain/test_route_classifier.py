"""Tests of `boe_agent.domain.route_classifier`: invented titles, one per rule of docs/labelling-guide.md and the
known traps. No network, no database."""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from datetime import date

import pytest

from boe_agent.domain.route_classifier import (
    EVALUATED_STRATA,
    METHOD,
    VERSION,
    Classification,
    classify,
    evaluate,
    normalize,
)
from boe_agent.domain.award_route import CLASSES, UnlabelledSet, Label, Pair, load_labels, load_test_set, load_february_test_set

CASES = [
    # R1: agreement
    ("Convenio de colaboración entre el Ayuntamiento de Villanueva y la Asociación Cultural El Olivo 2025", "agreement"),
    ("Conveni de col·laboració amb l'Associació de Veïns del Carme", "agreement"),
    # R1+D: an agreement even when it says nominative
    ("CONVENIO DE SUBVENCIÓN NOMINATIVA AL CLUB ATLETISMO RIBERA 2025", "agreement"),
    # R2: explicitly direct
    ("Subvención nominativa a la Asociación de Vecinos San Roque para 2025", "direct_award"),
    ("Concesión directa de una subvención a la Federación Provincial de Bandas de Música", "direct_award"),
    ("Subvencions previstes nominativament en el pressupost municipal 2025", "direct_award"),
    ("Subvención excepcional a la Fundación Hospital de la Villa", "direct_award"),
    # R3: explicitly competitive
    ("Convocatoria de subvenciones en régimen de concurrencia competitiva para asociaciones juveniles 2025", "competitive"),
    ("Concurso de escaparates navideños 2024", "competitive"),
    ("Premios a la innovación educativa 2025", "competitive"),
    # R4: open non competitive calls and CAP payments count as competitive
    ("Subvenciones en régimen de concurrencia no competitiva para la digitalización de comercios", "competitive"),
    ("Pagos directos a la agricultura y la ganadería, campaña 2025", "competitive"),
    # R5: allocations to political groups
    ("Asignación económica al grupo político municipal Vecinos por Alameda, enero 2025", "direct_award"),
    # R6: one named recipient, in the singular
    ("Subvención a la Asociación Protectora de Animales La Huella", "direct_award"),
    # R7: an open call
    ("Resolución por la que se convocan ayudas para la contratación de personas desempleadas", "competitive"),
    ("Bases reguladoras de las ayudas a la rehabilitación de fachadas en el casco histórico", "competitive"),
    # R8 and traps: undetermined
    ("Línea Directa de Innovación del CDTI para medianas empresas", "undetermined"),
    ("Línea ICO Empresas y Emprendedores 2025", "undetermined"),
    ("Ayudas para la mejora de explotaciones ganaderas", "undetermined"),
    ("Subvenciones a asociaciones culturales del municipio", "undetermined"),
]


@pytest.mark.parametrize("title,route_class", CASES, ids=[c[0][:40] for c in CASES])
def test_every_rule_of_the_guide(title, route_class):
    assert classify(title).route_class == route_class


def test_the_innovation_direct_line_is_not_a_direct_grant():
    assert classify("LÍNEA DIRECTA DE INNOVACIÓN").route_class != "direct_award"


def test_cap_direct_payments_are_not_direct_grants():
    title = "Ayudas directas a la agricultura y la ganadería y otros regímenes de ayuda, campaña 2025"
    assert classify(title).route_class != "direct_award"


def test_agreement_beats_nominative_in_any_order():
    assert classify("Subvención nominativa en el marco del convenio con la Fundación Mar").route_class == "agreement"


def test_case_accents_and_spaces_do_not_change_the_class():
    a = classify("CONCESIÓN   DIRECTA de subvención a la Cofradía del Carmen")
    b = classify("concesion directa de subvencion a la cofradia del carmen")
    assert a == b and a.route_class == "direct_award"


def test_normalize():
    assert normalize("  CONCESIÓN\tDirecta  ") == "concesion directa"


def test_no_pattern_is_undetermined_with_no_rule():
    assert classify("Xyzzy 2025") == Classification("undetermined", "none")


def test_constants():
    assert (METHOD, VERSION) == ("regex", "regex-v1")


def test_the_classification_is_immutable():
    c = classify("Premios de pintura 2025")
    with pytest.raises(FrozenInstanceError):
        c.route_class = "agreement"


@pytest.mark.parametrize("load", [load_labels, load_test_set], ids=["development", "test_set"])
def test_every_returned_class_is_in_the_classes(load):
    # Membership only: nothing of the test set is printed or counted.
    assert all(classify(e.call_title).route_class in CLASSES for e in load())


# Invented titles, none from the test set.

CASES_WITH_RULE = [
    # The rule name is the code of the guide, compared with `note`.
    ("Convenio de colaboración con la Peña Ciclista, subvención nominativa", "agreement", "R1+D"),
    ("Convenio de colaboración con la Peña Ciclista", "agreement", "R1"),
    ("Pagos directos a la agricultura, campaña 2026", "competitive", "R4-PAC"),
    ("Subvención directa al Orfeón del Pueblo", "direct_award", "R2"),
    ("Premios de fotografía 2026", "competitive", "R3"),
    ("Ayudas en régimen de concurrencia no competitiva para el comercio", "competitive", "R4"),
    ("Asignaciones a los grupos políticos, primer trimestre", "direct_award", "R5"),
    ("Subvención a la Asociación de Mayores El Roble", "direct_award", "R6"),
    ("Se convocan ayudas para el alquiler de vivienda", "competitive", "R7"),
    # R2: its own patterns.
    ("Subvención excluida de concurrencia a la Fundación del Mar", "direct_award", "R2"),
    ("Ayuda sin concurrencia a la Hermandad de Pescadores", "direct_award", "R2"),
    ("Subvencions directes a entitats esportives", "direct_award", "R2"),
    # R2: a direct award in other words.
    ("Subvenciones concedidas de forma directa a entidades del tercer sector", "direct_award", "R2"),
    ("Ayudas otorgadas directamente a los municipios afectados por el temporal", "direct_award", "R2"),
    # R3 and R4 in Galician.
    ("Axudas en réxime de concorrencia competitiva para o comercio", "competitive", "R3"),
    ("Axudas en réxime de concorrencia non competitiva", "competitive", "R4"),
    # R4-PAC: the official name of the payment to young farmers, and the singular.
    ("Ayuda complementaria a la renta para jóvenes agricultores 2026", "competitive", "R4-PAC"),
    ("Pago directo a los agricultores, campaña 2026", "competitive", "R4-PAC"),
    # R6: the commonest single recipients.
    ("Subvención al Ayuntamiento de Villanueva para la piscina", "direct_award", "R6"),
    ("Subvenció a l'Ajuntament de Vic", "direct_award", "R6"),
    ("Axuda ao Concello de Lalín", "direct_award", "R6"),
    ("Subvención a la Comunidad de Regantes del Canal", "direct_award", "R6"),
    ("Subvención a la Sociedad Cultural La Amistad", "direct_award", "R6"),
    ("Subvención a la Cooperativa Agraria San Isidro", "direct_award", "R6"),
    ("Subvención al Colegio Oficial de Médicos", "direct_award", "R6"),
    ("Subvención a la Mancomunidad del Valle", "direct_award", "R6"),
    ("Subvención a la Diputación Provincial para el archivo", "direct_award", "R6"),
    ("Subvención a la Comarca del Bajo Río", "direct_award", "R6"),
    ("Ayuda a la Entidad Local Menor de Fuentes", "direct_award", "R6"),
    ("SUBVENCIÓN COFRADÍA DEL SANTO ENTIERRO", "direct_award", "R6"),
    ("Subvención a la Banda de Música La Lira", "direct_award", "R6"),
    # R6: plurals stay out.
    ("Subvenciones a ayuntamientos de la comarca", "undetermined", "none"),
    ("Subvención a cooperativas agrarias", "undetermined", "none"),
    # R6: broadband (`banda ancha`) is not a music band.
    ("Subvención para banda ancha en zonas rurales", "undetermined", "none"),
    ("Ayuda a la banda ancha ultrarrápida", "undetermined", "none"),
    # R6: `para` introduces the purpose, not the recipient.
    ("Subvención para la sociedad de la información", "undetermined", "none"),
    # R7: its own patterns.
    ("Bases para la concesión de ayudas al pequeño comercio", "competitive", "R7"),
    ("BBRR ayudas al pequeño comercio 2026", "competitive", "R7"),
    ("Resolució per la qual es convoquen ajuts a la creació", "competitive", "R7"),
    ("Convócanse axudas para a mellora de vivendas", "competitive", "R7"),
    # R7: a participle and `convocante` are not a call (R8).
    ("Resolución por la que se conceden las ayudas convocadas por Orden de 3 de marzo", "undetermined", "none"),
    ("Resolución de la entidad convocante sobre la justificación de ayudas", "undetermined", "none"),
    # R3: `concurso de acreedores` is insolvency, not a contest.
    ("Ayudas a trabajadores de empresas en concurso de acreedores", "undetermined", "none"),
    # No typo is tolerated on the evidence of a single title.
    ("Ayuda excecional a la vivienda", "undetermined", "none"),
]


@pytest.mark.parametrize("title,route_class,rule", CASES_WITH_RULE, ids=[c[0][:40] for c in CASES_WITH_RULE])
def test_class_and_rule(title, route_class, rule):
    assert classify(title) == Classification(route_class, rule)


D, C, V, S = "direct_award", "competitive", "agreement", "undetermined"


def _set_of():
    """A hand made set and its classifier, from rows of (level1, labelled, predicted, times):
    ESTADO 30: 8 D→D, 2 D→C, 18 C→C, 2 C→D. AUTONOMICA 30: 5 V→V, 20 S→S, 5 S→D. LOCAL 30: 30 C→C. OTROS: none."""
    plan = [
        ("ESTADO", D, D, 8), ("ESTADO", D, C, 2), ("ESTADO", C, C, 18), ("ESTADO", C, D, 2),
        ("AUTONOMICA", V, V, 5), ("AUTONOMICA", S, S, 20), ("AUTONOMICA", S, D, 5),
        ("LOCAL", C, C, 30),
    ]
    labels, predicted = [], {}
    for level1, labelled, pred, occurrences in plan:
        for _ in range(occurrences):
            n = len(labels) + 1
            title = f"T{n}"
            labels.append(Label(n, level1, title, labelled, "x", date(2026, 9, 25), ""))
            predicted[title] = pred
    return tuple(labels), (lambda t: Classification(predicted[t], "stored_view"))


def _by_stratum():
    labels, fake = _set_of()
    return {e.stratum: e for e in evaluate(labels, fake)}


def test_order_of_strata():
    labels, fake = _set_of()
    assert tuple(e.stratum for e in evaluate(labels, fake)) == EVALUATED_STRATA


def test_state_by_hand():
    e = _by_stratum()["ESTADO"]
    assert e.rows == 30
    assert e.matrix[(D, D)] == 8 and e.matrix[(D, C)] == 2 and e.matrix[(C, C)] == 18 and e.matrix[(C, D)] == 2
    assert sum(e.matrix.values()) == 30 and len(e.matrix) == 16
    assert e.precision[D] == Pair(8, 10, "predicted direct_award in ESTADO")
    assert e.recall[D] == Pair(8, 10, "labelled direct_award in ESTADO")
    assert e.precision[V] == Pair(0, 0, "predicted agreement in ESTADO")
    assert e.direct_labelled == Pair(10, 30, "calls of ESTADO")
    assert e.direct_predicted == Pair(10, 30, "calls of ESTADO")


def test_regional_tells_precision_from_recall():
    e = _by_stratum()["AUTONOMICA"]
    assert e.precision[S] == Pair(20, 20, "predicted undetermined in AUTONOMICA")
    assert e.recall[S] == Pair(20, 25, "labelled undetermined in AUTONOMICA")
    assert e.precision[D] == Pair(0, 5, "predicted direct_award in AUTONOMICA")
    assert e.recall[D] == Pair(0, 0, "labelled direct_award in AUTONOMICA")
    assert e.direct_labelled == Pair(0, 30, "calls of AUTONOMICA")
    assert e.direct_predicted == Pair(5, 30, "calls of AUTONOMICA")


def test_others_without_rows_gives_pairs_over_zero():
    e = _by_stratum()["OTROS"]
    assert e.rows == 0 and sum(e.matrix.values()) == 0
    assert e.direct_labelled == Pair(0, 0, "calls of OTROS")
    assert all(p.denominator == 0 for p in e.precision.values())


def test_all_adds_up_the_strata():
    e = _by_stratum()["ALL"]
    assert e.rows == 90
    assert e.matrix[(C, C)] == 48 and e.matrix[(S, D)] == 5
    assert e.precision[D] == Pair(8, 15, "predicted direct_award in ALL")
    assert e.recall[C] == Pair(48, 50, "labelled competitive in ALL")


def test_below_the_minimum_it_raises():
    # A stratum under 30 rows is exempt, so ESTADO keeps its 30 rows and loses 5 labels.
    labels, fake = _set_of()
    without_five = tuple(
        e._replace(award_route=None, labeller=None, label_date=None) if i < 5 else e
        for i, e in enumerate(labels)
    )
    with pytest.raises(UnlabelledSet, match="ESTADO 25/30"):
        evaluate(without_five, fake)


#: The test matrix of regex-v1 from its one measurement (2026-09-25): non zero cells, keyed `(labelled, predicted)`.
#: A new version does not inherit it.
TEST_MATRIX = {
    "regex-v1": {
        "ESTADO": {(D, D): 3, (D, S): 6, (C, C): 25, (S, S): 20},
        "AUTONOMICA": {(D, D): 2, (D, S): 1, (C, C): 26, (C, S): 1, (V, V): 9, (S, S): 21},
        "LOCAL": {(D, D): 24, (D, C): 1, (D, S): 6, (C, C): 10, (V, V): 13, (S, S): 6},
        "OTROS": {},
        "ALL": {(D, D): 29, (D, C): 1, (D, S): 13, (C, C): 61, (C, S): 1, (V, V): 22, (S, S): 47},
    },
}


def test_the_test_set_matrix_of_the_current_version_is_pinned():
    pinned = TEST_MATRIX.get(VERSION)
    if pinned is None:
        # A new version does not claim the measurement of regex-v1.
        assert VERSION != "regex-v1"
        return
    measure = {e.stratum: {k: v for k, v in e.matrix.items() if v} for e in evaluate(load_test_set())}
    assert measure == pinned


#: The second measurement, on the February 2025 draw (2026-09-28), with labels set blind and committed before
#: measuring. Copied from that output, not adjusted, and never added to `TEST_MATRIX`.
FEBRUARY_TEST_MATRIX = {
    "regex-v1": {
        "ESTADO": {(D, D): 10, (D, C): 1, (D, S): 2, (C, C): 38, (S, S): 9},
        "AUTONOMICA": {(D, D): 15, (D, S): 4, (C, C): 16, (V, V): 7, (S, S): 18},
        "LOCAL": {(D, D): 25, (D, C): 1, (D, V): 1, (D, S): 14, (C, C): 2, (V, V): 14, (S, S): 3},
        "OTROS": {(D, D): 3, (C, C): 12, (V, V): 2},
        "ALL": {(D, D): 53, (D, C): 2, (D, V): 1, (D, S): 20, (C, C): 68, (V, V): 23, (S, S): 30},
    },
}


def test_the_february_matrix_of_the_current_version_is_pinned():
    pinned = FEBRUARY_TEST_MATRIX.get(VERSION)
    if pinned is None:
        assert VERSION != "regex-v1"
        return
    measure = {
        e.stratum: {k: v for k, v in e.matrix.items() if v}
        for e in evaluate(load_february_test_set())
    }
    assert measure == pinned
