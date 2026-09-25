"""Ataduras de texto de `migraciones/0023_descartes_vigentes.sql` (unidad
S8b, criterio S8b-C6 del diseño `2026-09-23-unidad-s8b-descartes-design.md`).

`0023` es la primera re-creación de `v_cobertura` que no sólo añade filas
detrás: cambia el `FROM` de las dos filas `descartes de L0`. Por eso no vale
la atadura de `0021` y `0022` ("el cuerpo anterior es el principio del
nuevo"), y se ata lo que sí se promete:

- **`0023` sólo re-crea `v_cobertura`**: una sentencia, ni `DELETE`, ni
  `UPDATE`, ni `TRUNCATE`, ni `DROP`, ni `ALTER`, ni `CREATE TABLE`;
- **define `v_cobertura`** (fue la última hasta `0026`);
- **las dos subconsultas `FROM (...) AS l0` son idénticas carácter por
  carácter**: son dos copias de una regla, y dos copias divergen el día que
  alguien toca una sola;
- **volver a poner `l0_paginas` en lugar de cada una da el cuerpo de `0022`
  exacto**, comentarios incluidos: ninguna otra fila, población ni
  comentario se ha movido;
- **el desempate de la subconsulta es el de `db/paginas_redactadas.py`**
  (`fetched_at DESC, id DESC`): la vista es la segunda copia de la regla de
  `_recorte_vigente`, y esto ata las dos.

Sin base de datos: no lleva `db`. El comportamiento (S8b-C1..C5) está en
`tests/db/test_vistas.py`, `TestCadaPaginaCuentaUnaVez`.
"""

from __future__ import annotations

import re

from tests.apoyo.migracion_texto import (
    RAIZ,
    cuerpo_de_vista,
    sin_comentarios,
)

MIGRACION = RAIZ / "migraciones" / "0023_descartes_vigentes.sql"
ANTERIOR = RAIZ / "migraciones" / "0022_retiradas.sql"
PYTHON = RAIZ / "src" / "boe_agent" / "db" / "paginas_redactadas.py"

_MARCA = "CREATE OR REPLACE VIEW v_cobertura"
_DESEMPATE = "fetched_at DESC, id DESC"


def _crudo(camino) -> str:
    return camino.read_text(encoding="utf-8")


def _vista_cruda(camino) -> str:
    """Desde `CREATE OR REPLACE VIEW v_cobertura` hasta el final del fichero,
    comentarios incluidos, sin el `;` final ni el blanco que lo sigue. La
    misma lectura que `test_cola_texto.py`: la vista es lo último de los dos
    ficheros, y "carácter por carácter" incluye los comentarios del cuerpo."""
    texto = _crudo(camino)
    assert texto.count(_MARCA) == 1, f"{camino.name}: se esperaba una sola {_MARCA!r}"
    cuerpo = texto[texto.index(_MARCA) :].rstrip()
    assert cuerpo.endswith(";"), f"{camino.name}: la vista no acaba en `;`"
    return cuerpo[:-1]


def _subconsultas_l0(texto: str) -> list[tuple[int, int]]:
    """Las posiciones `(inicio, fin)` de cada `(SELECT ...) AS l0` que sigue
    a un `FROM`, del paréntesis de apertura al ` AS l0` inclusive.

    Se cuentan paréntesis desde el de apertura hasta su pareja: la
    subconsulta lleva otra dentro (`AS r`) y un corte por expresión regular
    no codiciosa se quedaría en su primer `)`."""
    encontradas = []
    for marca in re.finditer(r"FROM \(", texto):
        apertura = marca.end() - 1
        profundidad = 0
        for pos in range(apertura, len(texto)):
            if texto[pos] == "(":
                profundidad += 1
            elif texto[pos] == ")":
                profundidad -= 1
                if profundidad == 0:
                    break
        else:
            raise AssertionError(f"un `FROM (` en la posición {apertura} no se cierra")
        if texto.startswith(" AS l0", pos + 1) and not texto[pos + 7 : pos + 8].isalnum():
            encontradas.append((apertura, pos + 1 + len(" AS l0")))
    return encontradas


def _con_l0_paginas(texto: str) -> str:
    """`texto` con cada `(SELECT ...) AS l0` devuelto a `l0_paginas`."""
    for inicio, fin in reversed(_subconsultas_l0(texto)):
        texto = texto[:inicio] + "l0_paginas" + texto[fin:]
    return texto


class TestSoloReCreaLaVista:
    def test_la_migracion_existe(self):
        assert MIGRACION.is_file()

    def test_ni_delete_ni_update_ni_truncate_ni_drop_ni_alter_ni_tabla(self):
        sql = sin_comentarios(_crudo(MIGRACION))
        for palabra in ("DELETE", "UPDATE", "TRUNCATE", "DROP", "ALTER", "CREATE TABLE"):
            assert not re.search(rf"\b{palabra}\b", sql, flags=re.IGNORECASE), (
                f"`0023` contiene {palabra}: sólo re-crea `v_cobertura`"
            )

    def test_una_sola_sentencia_y_es_la_vista(self):
        sentencias = [
            s.strip() for s in sin_comentarios(_crudo(MIGRACION)).split(";") if s.strip()
        ]
        assert len(sentencias) == 1, sentencias
        assert sentencias[0].startswith(_MARCA)

    def test_0023_define_v_cobertura(self):
        # Fue la última en definirla hasta `0026` (S6b, 2026-09-25); lo que se
        # ata aquí es que la define, no que sea la última -- como `0022`.
        assert cuerpo_de_vista(_crudo(MIGRACION), "v_cobertura")


class TestSoloCambianLosDosFromDeDescartes:
    def test_hay_dos_subconsultas_y_son_identicas_caracter_a_caracter(self):
        vista = _vista_cruda(MIGRACION)
        copias = [vista[inicio:fin] for inicio, fin in _subconsultas_l0(vista)]
        assert len(copias) == 2, (
            "`0023` debería llevar exactamente dos `FROM (...) AS l0`, uno por "
            f"fila `descartes de L0`; lleva {len(copias)}"
        )
        assert copias[0] == copias[1], (
            "las dos copias de la subconsulta de `descartes de L0` difieren: la "
            "fila total y las filas por ventana contarían poblaciones distintas"
        )

    def test_las_dos_estan_en_las_filas_de_descartes(self):
        vista = _vista_cruda(MIGRACION)
        for inicio, _ in _subconsultas_l0(vista):
            rama = vista[: inicio].rsplit("UNION ALL", 1)[-1]
            assert "SELECT 'concesiones', 'descartes de L0'," in rama, rama

    def test_devolviendo_l0_paginas_sale_el_cuerpo_de_0022_exacto(self):
        assert _con_l0_paginas(_vista_cruda(MIGRACION)) == _vista_cruda(ANTERIOR), (
            "con `l0_paginas` en lugar de cada subconsulta, el cuerpo de "
            "`v_cobertura` en `0023` no es el de `0022` carácter por carácter: "
            "otra fila, población o comentario ha cambiado, y las cifras de "
            "cobertura tienen UNA definición"
        )

    def test_tambien_sin_comentarios(self):
        # La misma promesa sobre el SQL solo, leído con el recorte que usan
        # las demás ataduras de vistas.
        nueva = cuerpo_de_vista(_crudo(MIGRACION), "v_cobertura")
        anterior = cuerpo_de_vista(_crudo(ANTERIOR), "v_cobertura")
        assert _con_l0_paginas(nueva) == anterior


class TestElDesempateEsElDePaginasRedactadas:
    def test_el_python_desempata_por_fetched_at_e_id_en_los_dos_pasos(self):
        # `_recorte_vigente`: paso 1 (`page_size` de la última observación)
        # y paso 2 (la última observación de cada página).
        python = _crudo(PYTHON)
        assert f"ORDER BY {_DESEMPATE} LIMIT 1" in python
        assert f"ORDER BY pagina, {_DESEMPATE}" in python

    def test_la_subconsulta_desempata_igual_en_los_dos_pasos(self):
        vista = _vista_cruda(MIGRACION)
        inicio, fin = _subconsultas_l0(vista)[0]
        ordenes = re.findall(r"ORDER BY ([^)]*)\)", vista[inicio:fin])
        assert len(ordenes) == 2, ordenes
        for orden in ordenes:
            assert orden.replace("p.", "").endswith(_DESEMPATE), orden
