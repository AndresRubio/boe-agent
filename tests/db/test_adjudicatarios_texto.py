"""Ataduras de texto de `migraciones/0024_buscar_adjudicatarios.sql` (unidad
P3b). El índice `contrato_busqueda_idx` de `0018` sólo sirve a una consulta
cuya expresión es la suya carácter por carácter; se comprueba contra el
texto de `0018`, no contra una copia escrita aquí. Y `0024` sólo crea una
función: ni índice, ni tabla, ni escritura.
"""

import re

from tests.apoyo.migracion_texto import RAIZ, sin_comentarios

MIGRACION = RAIZ / "migraciones" / "0024_buscar_adjudicatarios.sql"
BUSQUEDA = RAIZ / "migraciones" / "0018_busqueda.sql"


def _sql() -> str:
    return sin_comentarios(MIGRACION.read_text(encoding="utf-8"))


def _expresion_del_indice() -> str:
    """La expresión de `contrato_busqueda_idx` tal y como la escribe `0018`."""
    sql = sin_comentarios(BUSQUEDA.read_text(encoding="utf-8"))
    sentencia = re.search(
        r"CREATE\s+INDEX\s+contrato_busqueda_idx\s+ON\s+contrato\s+USING\s+gin\s*\((.*?)\)\s*WHERE",
        sql, flags=re.DOTALL | re.IGNORECASE,
    )
    assert sentencia, "`0018` ya no define contrato_busqueda_idx como se esperaba"
    return re.sub(r"\s+", " ", sentencia.group(1)).strip()


def _cuerpo() -> str:
    encontrada = re.search(
        r"CREATE\s+FUNCTION\s+buscar_adjudicatarios\s*\(.*?\$\$(.*?)\$\$",
        _sql(), flags=re.DOTALL | re.IGNORECASE,
    )
    assert encontrada, "`0024` no define buscar_adjudicatarios"
    return encontrada.group(1)


class TestLaFuncion:
    def test_la_columna_con_la_expresion_del_indice(self):
        # Sin la expresión idéntica el índice no sirve y sólo `EXPLAIN` lo diría.
        cuerpo = re.sub(r"\s+", " ", _cuerpo())
        expresion = _expresion_del_indice().replace(
            "adjudicatario_raw", "c.adjudicatario_raw"
        )
        assert expresion in cuerpo

    def test_la_consulta_pasa_por_el_normalizador(self):
        assert "plainto_tsquery('spanish', normalizar_busqueda($1))" in _cuerpo()

    def test_solo_vigentes(self):
        assert re.search(r"c\.valid_to\s+IS\s+NULL", _cuerpo(), re.IGNORECASE)

    def test_es_stable_y_sql(self):
        firma = re.search(
            r"CREATE\s+FUNCTION\s+buscar_adjudicatarios\s*\(.*?\)(.*?)\$\$",
            _sql(), flags=re.DOTALL | re.IGNORECASE,
        ).group(1)
        plana = re.sub(r"\s+", " ", firma.upper())
        assert "STABLE" in plana and "LANGUAGE SQL" in plana


class TestElDesempatePorPuntoDeCodigo:
    # El contenedor de test usa la colación por defecto del sistema, que ya
    # ordena byte a byte: ningún test en tiempo de ejecución puede ver la
    # diferencia entre llevar `COLLATE "C"` y no llevarlo, así que se ata
    # al TEXTO de la migración en vez de al comportamiento.
    def test_el_array_agg_desempata_la_grafia_preferida_con_collate_c(self):
        cuerpo = re.sub(r"\s+", " ", _cuerpo())
        assert 'adjudicatario_raw COLLATE "C"' in cuerpo

    def test_el_order_by_final_desempata_el_nombre_con_collate_c(self):
        cuerpo = re.sub(r"\s+", " ", _cuerpo())
        assert 'r.nombre COLLATE "C"' in cuerpo


class TestSoloUnaFuncion:
    def test_una_sola_sentencia_create_y_ninguna_escritura(self):
        sql = _sql().upper()
        assert len(re.findall(r"\bCREATE\b", sql)) == 1
        # `RETURNS TABLE (...)` es la forma de retorno que pide el diseño
        # (§2.1): no crea una tabla ni escribe nada, así que se retira antes
        # de vigilar la lista de palabras prohibidas -- si no, la propia
        # firma de la función haría fallar el barrido de `TABLE`.
        sin_returns_table = sql.replace("RETURNS TABLE", "")
        for palabra in ("INDEX", "TABLE", "VIEW", "EXTENSION", "UPDATE", "DELETE",
                        "INSERT", "TRUNCATE", "DROP", "ALTER"):
            assert not re.search(rf"\b{palabra}\b", sin_returns_table), palabra

    def test_no_lee_el_importe(self):
        assert "importe" not in _cuerpo().lower()
