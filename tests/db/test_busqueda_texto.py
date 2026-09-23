"""Ataduras de texto de `migraciones/0018_busqueda.sql` (unidad P3,
criterios P3-C1..C4 del diseño `2026-09-23-unidad-p3-busqueda-design.md`).

Tres promesas que el comportamiento solo no vigila bien:

- **las cinco familias de mojibake medidas** (diseño §1.1,
  `ingestion/08-measurements.md`) están en el cuerpo del normalizador. Una
  que se cayera seguiría pasando cualquier test cuya consulta llevase la
  misma corrupción que la grafía, porque los dos lados se romperían igual;
- **el normalizador se aplica a los dos lados**: dentro de cada expresión de
  índice y dentro de cada función `buscar_*`. Un índice sin él no sirve a
  ninguna consulta (la expresión no casa) y lo dice sólo un `EXPLAIN`; una
  función sin él deja de encontrar lo que la fuente publicó corrompido;
- **lo crudo no se toca**: ni `UPDATE`, ni `DELETE`, ni `CREATE EXTENSION`.

Se lee el `.sql` sin comentarios (`tests/apoyo/migracion_texto.py`): la
cabecera de `0018` nombra `UPDATE` y `unaccent` al razonar por qué no están.
Sin base de datos: no lleva `db`.
"""

import re

from tests.apoyo.migracion_texto import RAIZ, sin_comentarios

MIGRACION = RAIZ / "migraciones" / "0018_busqueda.sql"

#: Las cinco familias del diseño §1.1, como literales SQL, en el orden en
#: que tienen que aplicarse: las de dos caracteres antes que `¿` suelto,
#: porque `Ã¿` contiene `¿` y reemplazar primero el corto dejaría `ÃÑ`.
#: El `¿` va el último y sólo entre letras (`regexp_replace`), para que una
#: pregunta (`¿cruz roja?`) no se convierta en `ÑCRUZ`.
FAMILIAS = ("'&XD1'", "'Ã‘'", "'Ã¿'", "'Ã?'", "'Ã‰'", "'Ð'", "¿(?=")

#: Las cuatro funciones de consulta del diseño §2.3.
FUNCIONES_DE_BUSQUEDA = (
    "buscar_entidades",
    "buscar_convocantes",
    "buscar_organos",
    "buscar_convocatorias",
)

#: Los seis índices del diseño §2.2.
INDICES = (
    "entidad_nombre_busqueda_idx",
    "entidad_busqueda_idx",
    "convocante_grafia_busqueda_idx",
    "organo_grafia_busqueda_idx",
    "concesion_busqueda_idx",
    "contrato_busqueda_idx",
)


def _sql() -> str:
    return sin_comentarios(MIGRACION.read_text(encoding="utf-8"))


def _cuerpo_de_funcion(nombre: str) -> str:
    """El cuerpo `$$ ... $$` de `CREATE FUNCTION <nombre>`."""
    encontrada = re.search(
        rf"CREATE\s+FUNCTION\s+{nombre}\s*\(.*?\$\$(.*?)\$\$",
        _sql(),
        flags=re.DOTALL | re.IGNORECASE,
    )
    assert encontrada, f"`0018` no define la función {nombre}"
    return encontrada.group(1)


def _sentencias_create_index() -> dict[str, str]:
    """Cada `CREATE INDEX`, por nombre, hasta su `;`."""
    return {
        m.group(1): m.group(0)
        for m in re.finditer(
            r"CREATE\s+INDEX\s+(\w+)\b[^;]*;", _sql(), flags=re.IGNORECASE
        )
    }


class TestElNormalizador:
    def test_la_migracion_existe(self):
        assert MIGRACION.is_file()

    def test_es_inmutable_y_estricta(self):
        cabecera = re.search(
            r"CREATE\s+FUNCTION\s+normalizar_busqueda\s*\(([^)]*)\)(.*?)\$\$",
            _sql(),
            flags=re.DOTALL | re.IGNORECASE,
        )
        assert cabecera, "`0018` no define normalizar_busqueda"
        firma = cabecera.group(2).upper()
        assert "IMMUTABLE" in firma
        assert "STRICT" in firma
        assert "LANGUAGE SQL" in re.sub(r"\s+", " ", firma)

    def test_lleva_las_cinco_familias_en_orden_largo_primero(self):
        cuerpo = _cuerpo_de_funcion("normalizar_busqueda")
        posiciones = [cuerpo.find(literal) for literal in FAMILIAS]
        faltan = [f for f, p in zip(FAMILIAS, posiciones, strict=True) if p < 0]
        assert faltan == [], f"familias ausentes del normalizador: {faltan}"
        assert posiciones == sorted(posiciones), (
            "las familias de dos caracteres van antes que `¿` y `Ð` sueltos: "
            f"orden encontrado {sorted(zip(posiciones, FAMILIAS, strict=True))}"
        )

    def test_quita_acentos_y_conserva_la_enye(self):
        cuerpo = _cuerpo_de_funcion("normalizar_busqueda")
        assert "upper(" in cuerpo.lower()
        pares = re.findall(r",\s*'([^']*)'\s*,\s*'([^']*)'\s*\)\s*;?\s*$", cuerpo.strip())
        # El último par de literales del cuerpo es el de `translate`, que es
        # lo último que se aplica. Exactamente esas seis vocales: `Ñ` no está
        # entre lo que se traduce, porque quitarla fundiría `año` y `ano`.
        # Las minúsculas y `ñ` van también: `upper()` sólo sube lo que
        # `lc_ctype` conoce, y bajo `C` `española` se quedaría en `ESPAñOLA`.
        assert pares == [("ÁÉÍÓÚÜáéíóúüñ", "AEIOUUAEIOUUÑ")]
        assert "translate(" in cuerpo.lower()


class TestLosDosLados:
    def test_estan_los_seis_indices_y_ninguno_mas(self):
        assert set(_sentencias_create_index()) == set(INDICES)

    def test_cada_indice_normaliza(self):
        sin_normalizar = [
            nombre
            for nombre, sentencia in _sentencias_create_index().items()
            if "normalizar_busqueda(" not in sentencia
        ]
        assert sin_normalizar == []

    def test_cada_indice_es_gin_sobre_spanish(self):
        for nombre, sentencia in _sentencias_create_index().items():
            assert re.search(r"USING\s+gin", sentencia, re.IGNORECASE), nombre
            assert "to_tsvector('spanish'," in sentencia, nombre

    def test_los_indices_de_tablas_versionadas_son_parciales(self):
        indices = _sentencias_create_index()
        for nombre in ("concesion_busqueda_idx", "contrato_busqueda_idx"):
            assert re.search(
                r"WHERE\s+valid_to\s+IS\s+NULL", indices[nombre], re.IGNORECASE
            ), nombre

    def test_cada_funcion_normaliza_la_consulta_y_la_columna(self):
        for nombre in FUNCIONES_DE_BUSQUEDA:
            cuerpo = _cuerpo_de_funcion(nombre)
            assert "plainto_tsquery('spanish', normalizar_busqueda($1))" in cuerpo, (
                f"{nombre}: la consulta no pasa por el normalizador"
            )
            assert re.search(
                r"to_tsvector\('spanish',\s*normalizar_busqueda\(", cuerpo
            ), f"{nombre}: la columna no pasa por el normalizador"

    def test_cada_funcion_es_stable_y_sql(self):
        for nombre in FUNCIONES_DE_BUSQUEDA:
            firma = re.search(
                rf"CREATE\s+FUNCTION\s+{nombre}\s*\(.*?\)(.*?)\$\$",
                _sql(),
                flags=re.DOTALL | re.IGNORECASE,
            ).group(1)
            plana = re.sub(r"\s+", " ", firma.upper())
            assert "STABLE" in plana, nombre
            assert "LANGUAGE SQL" in plana, nombre

    def test_las_llamadas_cuadran_con_las_expresiones_de_indice(self):
        """Toda llamada al normalizador fuera de su propia definición es una
        de dos cosas: la consulta (`$1`) o una expresión de columna. Cuenta
        mínima: seis índices, y en cada función una llamada por la consulta
        y al menos una por la columna. Borrar una sola llamada baja la cuenta."""
        sql = _sql()
        propia = re.search(
            r"CREATE\s+FUNCTION\s+normalizar_busqueda.*?\$\$.*?\$\$",
            sql,
            flags=re.DOTALL | re.IGNORECASE,
        ).group(0)
        resto = sql.replace(propia, "")
        llamadas = resto.count("normalizar_busqueda(")
        # 6 índices + buscar_entidades (consulta y columna, por la grafía y
        # por el nombre preferido)
        # + tres funciones con consulta + columna.
        assert llamadas == 6 + 2 * 2 + 3 * 2


class TestLoCrudoNoSeToca:
    def test_ni_update_ni_delete_ni_extension(self):
        sql = _sql().upper()
        assert not re.search(r"\bUPDATE\b", sql)
        assert not re.search(r"\bDELETE\b", sql)
        assert not re.search(r"\bCREATE\s+EXTENSION\b", sql)
        assert not re.search(r"\bTRUNCATE\b", sql)
