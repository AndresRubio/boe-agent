"""`0049_english_names.sql` on a database that already holds rows: every stored status word turns
English, error names and alert keys included, and every other value comes through."""

from __future__ import annotations

import pytest

from tests.support.earlier_migrations import apply_one, apply_those_before

pytestmark = pytest.mark.db

#: Each stored word before `0049`, and what it becomes.
WORDS = {
    "pendiente": "pending", "en_curso": "in_progress", "hecho": "done", "fallido": "failed",
    "ingerida": "ingested", "repaginada": "repaginated", "sin_cambios": "unchanged",
    "vacia": "empty", "fallo": "failure",
    "xml_ilegible": "unreadable_xml", "sin_adjudicatarios": "no_awardees",
    "sin_importe": "no_amount", "contrato_incoherente": "inconsistent_contract",
    "al_dia": "up_to_date", "incompleta": "incomplete", "fallida": "failed",
    "parada_dura": "hard_stop", "rechazada": "refused",
    "bloqueo de hoy": "blocked today", "cola vacía": "empty queue",
    "bloqueo": "blocked", "tope": "cap", "fallos_seguidos": "consecutive_failures",
    "instrumento_desconocido": "unknown_instrument",
    "campo_obligatorio_ausente": "missing_required_field", "tipo_invalido": "invalid_type",
    "fecha_invalida": "invalid_date", "valor_fuera_de_rango": "value_out_of_range",
    "empresa": "company", "sin_animo_lucro": "nonprofit", "administracion": "administration",
    "otros": "other", "sin_clasificar": "unclassified",
    "sumario": "summary", "anuncio": "notice",
    "completo": "complete", "incompleto": "incomplete", "sin_5a": "no_5a",
    "sin_edicion": "no_edition",
    "volcado": "dump", "copia_local": "local_copy",
    "ninguna": "none", "concesion_directa": "direct_award", "concurrencia_competitiva": "competitive",
    "convenio": "agreement", "sin_determinar": "undetermined",
    # Error names, at the start of a stored error, and the pieces of an alert key.
    "RespuestaInvalida: el cuerpo": "InvalidResponse: el cuerpo",
    "VentanaVacia: x": "EmptyWindow: x", "VentanaVaciaPorLaFuente: x": "SourceEmptiedWindow: x",
    "VentanaMenguada (22P02): x": "ShrunkWindow (22P02): x",
    "SumarioIlegible: x": "UnreadableSummary: x", "PersonaFisicaEnL1": "NaturalPersonInL1",
    "organo_incoherente:S2800000A": "inconsistent_buyer:S2800000A",
    "cuarentena:bdns:tipo_invalido:beneficiario": "quarantine:bdns:invalid_type:beneficiario",
    "paso_fallido:boe:organos:DimensionMenguada": "failed_step:boe:buyers:ShrunkDimension",
}

#: Old table name -> new one, for every table that stores a word.
TABLES = {
    "cola_de_trabajo": "work_queue",
    "conteos_dia": "daily_counts",
    "l0_documentos": "l0_documents",
    "contrato_cuarentena": "contract_quarantine",
    "corrida": "runs",
    "corrida_fuente": "run_sources",
    "publicacion": "publications",
    "cuarentena": "quarantine",
    "entidad": "entities",
    "observaciones_boe": "boe_observations",
    "ruta_convocatoria": "call_routes",
}

#: Old view name -> new one, for every view.
VIEWS = {
    "v_concesion_rollup": "v_grant_rollup",
    "v_adjudicacion": "v_award",
    "v_anuncio_publicado": "v_published_notice",
    "v_periodo": "v_period",
    "v_cpv_anuncio": "v_notice_cpv",
    "v_recorte_l0": "v_l0_snapshot",
    "v_ruta_convocatoria": "v_call_route",
    "v_metrica_concentracion_organo": "v_metric_buyer_concentration",
    "v_metrica_procedimiento": "v_metric_procedure",
    "v_metrica_concentracion_organo_top3": "v_metric_buyer_concentration_top3",
    "v_metrica_dependencia_adjudicatario": "v_metric_awardee_dependency",
    "v_metrica_pares_organo_adjudicatario": "v_metric_buyer_awardee_pairs",
    "v_adjudicacion_pyme": "v_sme_award",
    "v_metrica_cpv": "v_metric_cpv",
    "v_metrica_composicion": "v_metric_composition",
    "v_metrica_fin_de_mes": "v_metric_month_end",
    "v_metrica_ruta": "v_metric_route",
    "v_ventanas_barridas": "v_swept_windows",
    "v_concesion_clave": "v_grant_key",
    "v_retraso_publicacion": "v_publication_delay",
    "v_retraso_convocante": "v_grantor_delay",
    "v_cobertura_paginas": "v_coverage_pages",
    "v_metrica_pyme": "v_metric_sme",
    "v_cobertura": "v_coverage",
    "v_metrica_concentracion_convocante": "v_metric_grantor_concentration",
    "v_metrica_dependencia_beneficiario": "v_metric_beneficiary_dependency",
    "v_metrica_pares_repetidos": "v_metric_repeated_pairs",
    "v_metrica_solapamiento": "v_metric_overlap",
}

#: Words a view writes that no table stores.
VIEW_WORDS = {
    "concesiones": "grants", "contratos": "contracts", "(nulo)": "(null)",
    "nivel1": "level1", "instrumento": "instrument", "dominio_politica": "policy_domain",
    "tipo_entidad": "entity_kind",
}

#: Columns of the coverage views that hold prose. `test_views.py` checks each figure by its new name.
PROSE = {"figura", "poblacion", "figure", "population"}

HASH = "'" + "a" * 64 + "'"

SEED = (
    "INSERT INTO cola_de_trabajo (fuente, ventana, estado, reclamada_en, ultimo_error) VALUES"
    " ('boe', '2025-01-01', 'pendiente', NULL, NULL), ('boe', '2025-01-02', 'en_curso', now(), NULL),"
    " ('boe', '2025-01-03', 'hecho', NULL, NULL),"
    " ('boe', '2025-01-04', 'fallido', NULL, 'ReadTimeout: x'),"
    " ('boe', '2025-01-05', 'dead_letter', NULL, 'RespuestaInvalida: el cuerpo')",

    "INSERT INTO conteos_dia (fuente, endpoint, ventana, total_elements, error, accion, error_accion) VALUES"
    " ('bdns', 'e', '2025-01-01', 3, NULL, 'ingerida', NULL),"
    " ('bdns', 'e', '2025-01-02', 3, NULL, 'repaginada', NULL),"
    " ('bdns', 'e', '2025-01-03', 3, NULL, 'sin_cambios', NULL),"
    " ('bdns', 'e', '2025-01-04', NULL, 'VentanaVacia: x', 'vacia', NULL),"
    " ('bdns', 'e', '2025-01-05', NULL, 'VentanaMenguada (22P02): x', 'fallo', NULL),"
    " ('bdns', 'e', '2025-01-06', 3, NULL, 'fallo', 'VentanaVaciaPorLaFuente: x')",

    "INSERT INTO l0_documentos (fuente, endpoint, ventana, documento_id, content_hash, contenido,"
    " source_url, parser_version) VALUES"
    f" ('boe', 'sumario', '2025-01-01', 'BOE-S-2025-1', {HASH}, 'x', 'u', 'p'),"
    f" ('boe', 'anuncio', '2025-01-01', 'BOE-B-2025-1', {HASH}, 'x', 'u', 'p')",

    "INSERT INTO contrato_cuarentena (fuente, endpoint, ventana, documento_id, fetched_at,"
    " invariante, detalle, parser_version)"
    " SELECT fuente, endpoint, ventana, documento_id, fetched_at, i, 'd', 'p' || n FROM l0_documentos,"
    " unnest(ARRAY['xml_ilegible', 'sin_adjudicatarios', 'sin_importe',"
    " 'contrato_incoherente']) WITH ORDINALITY AS v(i, n) WHERE endpoint = 'anuncio'",

    "INSERT INTO corrida (maquina, imagen, empezada_en, hoy, semanal, resultado, avisos, cuentas)"
    " SELECT 'mac', 'abc', now(), current_date, false, r,"
    " ARRAY['organo_incoherente:S2800000A', 'cuarentena:bdns:tipo_invalido:beneficiario',"
    " 'paso_fallido:boe:organos:DimensionMenguada'], '{\"n\": 1}'"
    " FROM unnest(ARRAY['al_dia', 'incompleta', 'fallida', 'parada_dura', 'rechazada']) AS r",

    "INSERT INTO corrida_fuente (corrida_id, fuente, pasadas, peticiones, parada, dias_cerrados,"
    " dias_hechos, proyeccion_terminada, sin_proyectar, parada_dura, omitida)"
    " SELECT c.id, f, 1, 2, p, 3, 4, true, ARRAY['2025-01-01'], 'PersonaFisicaEnL1', o"
    " FROM corrida c, (VALUES ('al_dia', 'bdns', 'bloqueo', 'bloqueo de hoy'),"
    " ('al_dia', 'boe', 'tope', 'cola vacía'), ('fallida', 'bdns', 'fallos_seguidos', NULL),"
    " ('fallida', 'boe', NULL, NULL)) AS v(r, f, p, o)"
    " WHERE c.resultado = v.r",

    "INSERT INTO publicacion (corrida_id, destino, sha256, bytes)"
    " SELECT min(id), d, 'x', 1 FROM corrida, unnest(ARRAY['volcado', 'copia_local']) AS d"
    " GROUP BY d",

    "INSERT INTO l0_paginas (fuente, endpoint, ventana, pagina, contenido, content_hash,"
    " registros, registros_descartados, page_size, total_elements, source_url, parser_version)"
    f" VALUES ('bdns', 'concesiones/busqueda', '2025-01-01', 0, '[]', {HASH}, 1, 0, 1, 1, 'u', 'p')",

    "INSERT INTO cuarentena (fuente, endpoint, ventana, page_size, pagina, fetched_at, posicion,"
    " invariante, detalle, parser_version)"
    " SELECT fuente, endpoint, ventana, page_size, pagina, fetched_at, n, i, 'd', 'p'"
    " FROM l0_paginas, unnest(ARRAY['instrumento_desconocido', 'campo_obligatorio_ausente',"
    " 'tipo_invalido', 'fecha_invalida', 'valor_fuera_de_rango']) WITH ORDINALITY AS v(i, n)",

    "INSERT INTO entidad (nif, nombre_preferido, nombre_preferido_fuente, tipo_entidad)"
    " SELECT nif, 'ORG', 'bdns', t FROM (VALUES ('A08435356', 'empresa'),"
    " ('G28197564', 'sin_animo_lucro'), ('Q2866001G', 'administracion'),"
    " ('B96863766', 'otros'), ('A28000000', 'sin_clasificar')) AS v(nif, t)",

    "INSERT INTO entidad_nombre (entidad_clave, nombre_raw, fuente, veces)"
    " SELECT clave, 'ORG', 'bdns', 1 FROM entidad",

    "INSERT INTO observaciones_boe (ventana, desenlace, sumario_id, declarados, almacenados, error)"
    " VALUES ('2025-01-01', 'completo', 'BOE-S-2025-1', 2, 2, NULL),"
    " ('2025-01-02', 'incompleto', 'BOE-S-2025-2', 2, 1, NULL),"
    " ('2025-01-03', 'sin_5a', 'BOE-S-2025-3', 0, 0, NULL),"
    " ('2025-01-04', 'sin_edicion', NULL, NULL, NULL, NULL),"
    " ('2025-01-05', 'fallo', NULL, NULL, NULL, 'SumarioIlegible: x')",

    "INSERT INTO ruta_convocatoria (id_convocatoria, version, clase, regla, metodo)"
    " SELECT n, 'regex-v1', c, 'ninguna', 'm' FROM unnest(ARRAY['concesion_directa',"
    " 'concurrencia_competitiva', 'convenio', 'sin_determinar']) WITH ORDINALITY AS v(c, n)",

    "INSERT INTO concesion (id, cod_concesion, fecha_concesion, fecha_alta, nif_beneficiario,"
    " beneficiario_raw, id_persona, importe, ayuda_equivalente, ayuda_supera_importe, instrumento,"
    " instrumento_raw, id_convocatoria, numero_convocatoria, convocatoria, nivel1, nivel2, nivel3,"
    " tiene_proyecto, content_hash, fila_hash, source_url, parser_version)"
    " SELECT n, 'SB' || n, '2025-01-15', '2025-01-20', nif, 'ORG', person, 100, 10 * n, false, 1,"
    f" 'SUBVENCION', n, 'NC' || n, 'CONVOCATORIA', 'ESTADO', 'MINISTERIO', NULL, false, {HASH}, {HASH},"
    " 'u', 'p' FROM (VALUES (1, 'A08435356', 11), (2, 'A08435356', 11), (3, 'G28197564', 12),"
    " (4, NULL, 13)) AS v(n, nif, person)",

    "INSERT INTO convocante (nivel1, nivel2, nivel3, concesiones_vigentes, ayuda_equivalente_vigente,"
    " grafias) VALUES ('ESTADO', 'MINISTERIO', NULL, 4, 100, 1)",

    "INSERT INTO convocante_grafia (convocante_id, nivel1_raw, nivel2_raw, nivel3_raw, veces)"
    " SELECT id, nivel1, nivel2, nivel3, 4 FROM convocante",

    "INSERT INTO contrato (documento_id, lote, adjudicatario_raw, nif_adjudicatario,"
    " importe_adjudicacion, nif_organo, organo_raw, procedimiento_codigo, procedimiento_raw,"
    " cpv_codigos, cpv_raw, es_pyme, fila_hash, source_url, parser_version)"
    " SELECT 'BOE-B-2025-1', lote, 'ORG', nif, euros, 'S2800000A', 'ORGANO', '1', 'Abierto',"
    f" ARRAY['45000000'], '45000000 Obras', pyme, {HASH}, 'u', 'p'"
    " FROM (VALUES ('1', 'A08435356', 50, true), ('2', 'A08435356', 70, NULL),"
    " ('2', 'B96863766', 70, NULL)) AS v(lote, nif, euros, pyme)",

    "INSERT INTO organo (nif_organo, dominio_politica, contratos_vigentes,"
    " importe_adjudicacion_vigente, grafias) VALUES ('S2800000A', 1, 3, 120, 1)",
)


def _rows(conn, relation: str) -> list[tuple]:
    """The rows of `relation`, without its columns of prose."""
    cursor = conn.execute(f"SELECT * FROM {relation}")
    kept = [i for i, column in enumerate(cursor.description) if column.name not in PROSE]
    return [tuple(row[i] for i in kept) for row in cursor.fetchall()]


RENAMED = {**TABLES, **VIEWS}


def _flat(rows) -> list[object]:
    """Every value of `rows`, with arrays opened."""
    return [v for row in rows for cell in row for v in (cell if isinstance(cell, list) else [cell])]


def _translated(value):
    if isinstance(value, list):
        return [_translated(v) for v in value]
    return {**WORDS, **VIEW_WORDS}.get(value, value) if isinstance(value, str) else value


@pytest.fixture
def upgraded(db_connection, tmp_path):
    """The rows of each table and view before `0049`, and the database after it."""
    conn = db_connection
    previous = apply_those_before(conn, tmp_path, "0049")
    for statement in SEED:
        conn.execute(statement)
    conn.commit()
    before = {relation: _rows(conn, relation) for relation in RENAMED}
    conn.commit()
    apply_one(conn, previous, "0049_english_names.sql")
    return before, conn


def _comparable(rows) -> list[str]:
    # By `repr`, because arrays and JSON do not hash and the words change the sort order.
    return sorted(map(repr, rows))


def test_only_the_words_change(upgraded):
    before, conn = upgraded
    empty = [relation for relation in RENAMED if not before[relation]]
    assert not empty, "nothing was seeded"
    changed = [
        relation for relation, new_name in RENAMED.items()
        if _comparable(_rows(conn, new_name))
        != _comparable(tuple(map(_translated, row)) for row in before[relation])
    ]
    assert not changed


def test_every_word_is_seeded(upgraded):
    before, _ = upgraded
    seeded = {v for table in TABLES for v in _flat(before[table]) if isinstance(v, str)}
    assert set(WORDS) <= seeded, set(WORDS) - seeded


def test_every_view_is_compared(upgraded):
    _, conn = upgraded
    views = conn.execute("SELECT viewname FROM pg_views WHERE schemaname = 'public'").fetchall()
    assert {name for name, in views} == set(VIEWS.values())


def test_no_default_index_or_constraint_keeps_an_old_word(migrated_connection):
    definitions = migrated_connection.execute(
        "SELECT table_name || '.' || column_name, column_default FROM information_schema.columns"
        " WHERE table_schema = 'public' AND column_default IS NOT NULL"
        " UNION ALL SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = 'public'"
        " UNION ALL SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint"
        " WHERE connamespace = 'public'::regnamespace"
    ).fetchall()
    stale = [(name, word) for name, text in definitions for word in WORDS if f"'{word}'" in text]
    assert not stale, stale
