"""`0049_english_names.sql` on a database that already holds rows: every stored status word turns
English and every other value comes through."""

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

HASH = "'" + "a" * 64 + "'"

SEED = (
    "INSERT INTO cola_de_trabajo (fuente, ventana, estado, reclamada_en) VALUES"
    " ('boe', '2025-01-01', 'pendiente', NULL), ('boe', '2025-01-02', 'en_curso', now()),"
    " ('boe', '2025-01-03', 'hecho', NULL), ('boe', '2025-01-04', 'fallido', NULL),"
    " ('boe', '2025-01-05', 'dead_letter', NULL)",

    "INSERT INTO conteos_dia (fuente, endpoint, ventana, total_elements, error, accion) VALUES"
    " ('bdns', 'e', '2025-01-01', 3, NULL, 'ingerida'),"
    " ('bdns', 'e', '2025-01-02', 3, NULL, 'repaginada'),"
    " ('bdns', 'e', '2025-01-03', 3, NULL, 'sin_cambios'),"
    " ('bdns', 'e', '2025-01-04', NULL, 'x', 'vacia'),"
    " ('bdns', 'e', '2025-01-05', NULL, 'x', 'fallo')",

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
    " SELECT 'mac', 'abc', now(), current_date, false, r, ARRAY['a'], '{\"n\": 1}'"
    " FROM unnest(ARRAY['al_dia', 'incompleta', 'fallida', 'parada_dura', 'rechazada']) AS r",

    "INSERT INTO corrida_fuente (corrida_id, fuente, pasadas, peticiones, parada, dias_cerrados,"
    " dias_hechos, proyeccion_terminada, sin_proyectar)"
    " SELECT c.id, f, 1, 2, p, 3, 4, true, ARRAY['2025-01-01'] FROM corrida c,"
    " (VALUES ('al_dia', 'bdns', 'bloqueo'), ('al_dia', 'boe', 'tope'),"
    " ('fallida', 'bdns', 'fallos_seguidos'), ('fallida', 'boe', NULL)) AS v(r, f, p)"
    " WHERE c.resultado = v.r",

    "INSERT INTO publicacion (corrida_id, destino, sha256, bytes)"
    " SELECT min(id), d, 'x', 1 FROM corrida, unnest(ARRAY['volcado', 'copia_local']) AS d"
    " GROUP BY d",

    "INSERT INTO l0_paginas (fuente, endpoint, ventana, pagina, contenido, content_hash,"
    " registros, registros_descartados, page_size, total_elements, source_url, parser_version)"
    f" VALUES ('bdns', 'e', '2025-01-01', 0, '[]', {HASH}, 1, 0, 1, 1, 'u', 'p')",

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
    " ('2025-01-05', 'fallo', NULL, NULL, NULL, 'x')",

    "INSERT INTO ruta_convocatoria (id_convocatoria, version, clase, regla, metodo)"
    " SELECT n, 'v', c, 'ninguna', 'm' FROM unnest(ARRAY['concesion_directa',"
    " 'concurrencia_competitiva', 'convenio', 'sin_determinar']) WITH ORDINALITY AS v(c, n)",
)


def _rows(conn, table: str) -> list[tuple]:
    return conn.execute(f"SELECT * FROM {table}").fetchall()


@pytest.fixture
def upgraded(db_connection, tmp_path):
    """The rows of each table before `0049`, and the database after it."""
    conn = db_connection
    previous = apply_those_before(conn, tmp_path, "0049")
    for statement in SEED:
        conn.execute(statement)
    conn.commit()
    before = {table: _rows(conn, table) for table in TABLES}
    conn.commit()
    apply_one(conn, previous, "0049_english_names.sql")
    return before, conn


@pytest.mark.parametrize("table", TABLES)
def test_only_the_stored_words_change(upgraded, table):
    before, conn = upgraded
    assert before[table], "nothing was seeded"
    expected = [tuple(WORDS.get(v, v) if isinstance(v, str) else v for v in row) for row in before[table]]
    # By `repr`, because arrays and JSON do not hash and the words change the sort order.
    assert sorted(map(repr, _rows(conn, TABLES[table]))) == sorted(map(repr, expected))


def test_every_word_is_seeded(upgraded):
    before, _ = upgraded
    seeded = {v for rows in before.values() for row in rows for v in row if isinstance(v, str)}
    assert set(WORDS) <= seeded, set(WORDS) - seeded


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
