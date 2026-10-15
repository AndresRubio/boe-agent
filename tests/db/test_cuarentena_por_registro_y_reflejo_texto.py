"""Ataduras de texto de `migraciones/0032_cuarentena_por_registro_y_reflejo.sql`
(B3 y B4 de la revisión del 2026-10-15, diseño
`docs/superpowers/specs/2026-10-15-revision-correcciones-design.md`, §3-§5).

`0032` re-crea una sola vista, `v_cobertura`, con el cuerpo de la anterior que
la define (se busca, no se nombra) y **exactamente** esto:

- **una fila cambiada** (`FILA_CAMBIADA`): `concesiones / cuarentena`, que
  cuenta registros y no filas;
- **tres filas añadidas**, cada una en su sitio (`ANADIDAS_DETRAS_DE`):
  `concesiones / cuarentena con concesion vigente` detrás de la que acompaña,
  `concesiones / ventanas de L0 sin reflejo en L1` detrás de las dos
  `descartes de L0`, cuyo recorte vigente reutiliza letra por letra, y
  `contratos / formalizaciones de L0 sin contrato ni cuarentena` detrás de
  `cuarentena con contrato vigente`;
- ninguna fila más movida, quitada ni cambiada, y ninguna escritura.

**Vive sólo mientras `0032` no esté congelada** (`pruebas.md`, "Text checks on
a migration's own SQL live only while it is unfrozen"): cuando el dueño la
aplique al 5433, su línea entra en `CONGELADAS` y este fichero se borra en el
mismo cambio. No afirma que `0032` sea la última que define `v_cobertura`: una
posterior sólo la extiende, y lo que de esta vista ata Python vivo está en
`tests/db/test_cobertura_texto.py`, que lee la última definición. El
comportamiento lo atan `tests/db/test_vistas.py` y los conductores. Las
comparaciones normalizan los blancos. Sin base de datos: no lleva `db`.
"""

from __future__ import annotations

import re
from pathlib import Path

from tests.apoyo.migracion_texto import RAIZ, cuerpo_de_vista, sin_comentarios

MIGRACION = RAIZ / "migraciones" / "0032_cuarentena_por_registro_y_reflejo.sql"

#: La fila de `v_cobertura` que `0032` cambia, entera.
FILA_CAMBIADA = {
    ("concesiones", "cuarentena"): """
SELECT 'concesiones', 'cuarentena', NULL::text,          -- `0032` (B3): un registro, una vez
       (SELECT count(*)
          FROM (SELECT DISTINCT ventana,
                       coalesce('id:' || id_origen, 'l0:' || page_size || '/' || pagina
                                || '/' || fetched_at || '/' || posicion)
                  FROM cuarentena WHERE resuelta_en IS NULL) AS abiertos)::numeric,
       (SELECT count(*)
          FROM (SELECT to_char(fecha_concesion, 'YYYY-MM-DD') AS ventana, 'id:' || id AS registro
                  FROM concesion WHERE valid_to IS NULL
                UNION
                SELECT ventana,
                       coalesce('id:' || id_origen, 'l0:' || page_size || '/' || pagina
                                || '/' || fetched_at || '/' || posicion)
                  FROM cuarentena WHERE resuelta_en IS NULL) AS intentados)::numeric,
       'registros de BDNS intentados (con concesion vigente o cuarentena abierta, cada uno una vez)'
""",
}

#: Cada fila añadida, y la fila de la anterior detrás de la que va.
ANADIDAS_DETRAS_DE = {
    ("concesiones", "cuarentena con concesion vigente"): ("concesiones", "cuarentena"),
    ("concesiones", "ventanas de L0 sin reflejo en L1"): ("concesiones", "descartes de L0"),
    ("contratos", "formalizaciones de L0 sin contrato ni cuarentena"): (
        "contratos", "cuarentena con contrato vigente",
    ),
}


def _crudo(camino: Path) -> str:
    return camino.read_text(encoding="utf-8")


def _sql() -> str:
    return sin_comentarios(_crudo(MIGRACION))


def _normalizado(sql: str) -> str:
    """Blancos colapsados, y ninguno junto a un paréntesis por dentro."""
    plano = " ".join(sin_comentarios(sql).split())
    return re.sub(r"\s+\)", ")", re.sub(r"\(\s+", "(", plano)).strip()


def _anterior_que_define(vista: str) -> Path:
    """La migración de mayor número ANTERIOR a `0032` que define `vista`."""
    marca = re.compile(rf"CREATE\s+(?:OR\s+REPLACE\s+)?VIEW\s+{vista}\b", re.IGNORECASE)
    previas = [
        p for p in sorted((RAIZ / "migraciones").glob("*.sql"))
        if p.name < MIGRACION.name and marca.search(sin_comentarios(_crudo(p)))
    ]
    assert previas, f"ninguna migración anterior a 0032 define {vista}"
    return previas[-1]


def _filas(cuerpo: str) -> list[str]:
    """Las ramas del `UNION ALL` de `v_cobertura`, sin la lista de columnas que
    precede a la primera y sin los blancos de los bordes. Un `UNION` a secas
    dentro de una subconsulta no parte."""
    sin_columnas = re.sub(r"^\s*\([^)]*\)\s*AS\s+", "", cuerpo)
    return [r.strip() for r in re.split(r"\bUNION\s+ALL\b", sin_columnas)]


def _figura(fila: str) -> tuple[str, str]:
    encontrada = re.search(r"SELECT\s+'(concesiones|contratos)',\s*'([^']*)'", fila)
    assert encontrada is not None, fila[:80]
    return encontrada.group(1), encontrada.group(2)


def _anteriores() -> list[str]:
    return _filas(cuerpo_de_vista(_crudo(_anterior_que_define("v_cobertura")), "v_cobertura"))


def _nuevas() -> list[str]:
    return _filas(cuerpo_de_vista(_crudo(MIGRACION), "v_cobertura"))


class TestLaSentencia:
    def test_es_una_sola_create_or_replace_view_de_v_cobertura(self):
        vistas = re.findall(r"\bCREATE\s+(?:OR\s+REPLACE\s+)?VIEW\s+(\w+)", _sql(), re.IGNORECASE)
        assert vistas == ["v_cobertura"]
        assert re.search(r"\bCREATE\s+OR\s+REPLACE\s+VIEW\s+v_cobertura\b", _sql(), re.IGNORECASE)
        assert len(re.findall(r";", _sql())) == 1

    def test_ni_escribe_ni_borra_datos(self):
        for palabra in ("INSERT", "UPDATE", "DELETE", "TRUNCATE", "DROP", "ALTER", "CREATE TABLE"):
            assert not re.search(rf"\b{palabra}\b", _sql(), flags=re.IGNORECASE), palabra

    def test_las_columnas_son_las_de_la_anterior(self):
        cabecera = r"CREATE\s+OR\s+REPLACE\s+VIEW\s+v_cobertura\s*(\([^)]*\))\s*AS"
        nueva = re.search(cabecera, _sql(), re.IGNORECASE)
        vieja = re.search(cabecera, sin_comentarios(_crudo(_anterior_que_define("v_cobertura"))),
                          re.IGNORECASE)
        assert nueva and vieja
        assert _normalizado(nueva.group(1)) == _normalizado(vieja.group(1))

    def test_la_anterior_que_define_v_cobertura_es_0031(self):
        # Las posteriores sólo la extienden; ésta no dice ser la última.
        assert _anterior_que_define("v_cobertura").name == "0031_desempate_dinero_retirado.sql"


class TestVCobertura:
    def test_las_filas_anteriores_siguen_enteras_salvo_la_cuarentena(self):
        anteriores = _anteriores()
        nuevas = {_figura(f): f for f in _nuevas() if _figura(f) not in ANADIDAS_DETRAS_DE}
        # `descartes de L0` son dos ramas (sin ventana y por ventana): se
        # comparan en orden, no por figura.
        nuevas_en_orden = [f for f in _nuevas() if _figura(f) not in ANADIDAS_DETRAS_DE]
        assert [_figura(f) for f in nuevas_en_orden] == [_figura(f) for f in anteriores]
        cambiadas = set()
        for vieja, nueva in zip(anteriores, nuevas_en_orden):
            if _figura(vieja) in FILA_CAMBIADA:
                assert _normalizado(nueva) == _normalizado(FILA_CAMBIADA[_figura(vieja)])
                assert nueva != vieja
                cambiadas.add(_figura(vieja))
            else:
                assert nueva == vieja, _figura(vieja)
        assert cambiadas == set(FILA_CAMBIADA)
        assert set(nuevas) >= set(FILA_CAMBIADA)

    def test_cada_fila_anadida_va_detras_de_la_suya(self):
        figuras = [_figura(f) for f in _nuevas()]
        for anadida, detras_de in ANADIDAS_DETRAS_DE.items():
            assert figuras.count(anadida) == 1, anadida
            posicion = figuras.index(anadida)
            assert figuras[posicion - 1] == detras_de, (anadida, figuras[posicion - 1])
        assert len(figuras) == len(_anteriores()) + len(ANADIDAS_DETRAS_DE)

    def test_el_reflejo_reutiliza_el_recorte_de_los_descartes(self):
        """La misma subconsulta, letra por letra: dos recortes vigentes escritos
        aparte divergen el día en que se arregla uno."""
        def _recorte(fila: str) -> str:
            """La subconsulta que abre `(SELECT DISTINCT ON (p.fuente`, hasta
            el paréntesis que la cierra."""
            plana = _normalizado(fila)
            inicio = plana.index("(SELECT DISTINCT ON (p.fuente")
            profundidad = 0
            for posicion in range(inicio, len(plana)):
                profundidad += {"(": 1, ")": -1}.get(plana[posicion], 0)
                if profundidad == 0:
                    return plana[inicio : posicion + 1]
            raise AssertionError(f"la subconsulta del recorte no se cierra: {plana[inicio:][:80]}")

        descartes = [f for f in _nuevas() if _figura(f) == ("concesiones", "descartes de L0")]
        (reflejo,) = [
            f for f in _nuevas() if _figura(f) == ("concesiones", "ventanas de L0 sin reflejo en L1")
        ]
        assert len(descartes) == 2
        assert {_recorte(f) for f in descartes} == {_recorte(reflejo)}
