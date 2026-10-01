"""Ataduras de texto de `migraciones/0026_procedimiento.sql` (unidad S6b).

`0026` hace cinco cosas y ninguna más, y cada una se ata aquí:

- dos `ALTER TABLE contrato` (las cuatro columnas y sus cuatro CHECK);
- **`v_adjudicacion` re-creada**: su cuerpo de `0014` con las cuatro columnas
  al final y nada más movido -- es la definición única del predicado de la
  máscara;
- **`v_cobertura` re-creada**: el cuerpo de `0023` carácter por carácter
  (sin comentarios) salvo las dos cuentas de cuarentena pendiente de
  `contratos`, que pasan de filas a anuncios (S6b, tarea 4), y UNA fila
  detrás, como `0021` y `0022`;
- **`v_metrica_procedimiento`**, con las guardas de P7: `libro` primero y
  ningún predicado de cobertura (`tests/db/test_metricas_texto.py`), y los
  nombres del §7 del diseño: agrupa por el código, nunca cuenta "contratos".

Las guardas de P7 se aplican al CUERPO de la vista y no al fichero: el
fichero re-crea `v_cobertura`, cuyo nombre está en `PROHIBIDOS` y cuyo cuerpo
lleva un `FILTER (WHERE … IS NULL)` que es justo una cifra de cobertura.

Sin base de datos: no lleva `db`.
"""

from __future__ import annotations

import re

from tests.apoyo.migracion_texto import (
    RAIZ,
    cuerpo_de_vista,
    sin_comentarios,
    ultima_que_define_vista,
)
from tests.db.test_metricas_texto import PROHIBIDOS

MIGRACION = RAIZ / "migraciones" / "0026_procedimiento.sql"
ADJUDICACION_ANTERIOR = RAIZ / "migraciones" / "0014_vistas.sql"
COBERTURA_ANTERIOR = RAIZ / "migraciones" / "0023_descartes_vigentes.sql"
COLUMNAS_NUEVAS = (
    "procedimiento_codigo",
    "procedimiento_raw",
    "tipo_contrato_codigo",
    "tipo_contrato_raw",
)

#: La única expresión del cuerpo de `0023` que `0026` cambia: las dos
#: cuentas de cuarentena pendiente de `contratos`, que pasan de filas a
#: anuncios (S6b, §7; decisión del controlador del 2026-09-25).
PENDIENTES_0023 = "count(*) FROM contrato_cuarentena WHERE resuelta_en IS NULL"
PENDIENTES_0026 = (
    "count(DISTINCT (ventana, documento_id)) FROM contrato_cuarentena"
    " WHERE resuelta_en IS NULL"
)

#: El principio de cada sentencia de `0026`, en orden, con los blancos
#: normalizados.
SENTENCIAS = (
    "ALTER TABLE contrato ADD COLUMN procedimiento_codigo text,",
    "ALTER TABLE contrato ADD CONSTRAINT contrato_procedimiento_codigo_no_vacio",
    "CREATE OR REPLACE VIEW v_adjudicacion AS",
    "CREATE OR REPLACE VIEW v_cobertura (",
    "CREATE VIEW v_metrica_procedimiento AS",
)


def _crudo(camino) -> str:
    return camino.read_text(encoding="utf-8")


def _normalizado(sql: str) -> str:
    return re.sub(r"\s+", " ", sql).strip()


def _sentencias() -> list[str]:
    # Ningún `;` vive dentro de una cadena en `0026` (comprobado): partir por
    # `;` el SQL sin comentarios da las sentencias.
    return [
        _normalizado(s) for s in sin_comentarios(_crudo(MIGRACION)).split(";") if s.strip()
    ]


class TestLasCincoSentencias:
    def test_son_exactamente_estas_cinco_y_en_este_orden(self):
        sentencias = _sentencias()
        assert len(sentencias) == len(SENTENCIAS), [s[:70] for s in sentencias]
        for sentencia, inicio in zip(sentencias, SENTENCIAS):
            assert sentencia.startswith(inicio), (sentencia[:90], inicio)

    def test_ninguna_escribe_ni_borra(self):
        sql = sin_comentarios(_crudo(MIGRACION))
        for palabra in ("INSERT", "UPDATE", "DELETE", "TRUNCATE", "DROP"):
            assert not re.search(rf"\b{palabra}\b", sql, flags=re.IGNORECASE), palabra


class TestVAdjudicacionSoloGanaLasCuatroColumnas:
    def test_0026_la_define_y_las_posteriores_solo_la_extienden(self):
        # Fue la última en definirla hasta `0029` (S9c, 2026-10-01), que la
        # extiende: su cuerpo de aquí, entero, pasa a ser una subconsulta y
        # fuera van cinco columnas al final
        # (`tests/db/test_varios_adjudicatarios_texto.py`). Lo que se ata ya
        # no es que sea la última sino que la define, y que la única
        # posterior que la re-crea es `0029`.
        assert cuerpo_de_vista(_crudo(MIGRACION), "v_adjudicacion")
        marca = re.compile(r"CREATE\s+(?:OR\s+REPLACE\s+)?VIEW\s+v_adjudicacion\b", re.IGNORECASE)
        posteriores = [
            p.name for p in sorted((RAIZ / "migraciones").glob("*.sql"))
            if p.name > MIGRACION.name and marca.search(sin_comentarios(_crudo(p)))
        ]
        assert posteriores == ["0029_varios_adjudicatarios.sql"]
        assert ultima_que_define_vista("v_adjudicacion").name == posteriores[-1]

    def test_es_el_cuerpo_de_0014_con_las_cuatro_al_final(self):
        nuevo = _normalizado(cuerpo_de_vista(_crudo(MIGRACION), "v_adjudicacion"))
        viejo = _normalizado(cuerpo_de_vista(_crudo(ADJUDICACION_ANTERIOR), "v_adjudicacion"))
        cola = ", ".join(f"k.{c}" for c in COLUMNAS_NUEVAS)
        assert "o.dominio_politica FROM" in viejo
        assert nuevo == viejo.replace(
            "o.dominio_politica FROM", f"o.dominio_politica, {cola} FROM"
        ), "v_adjudicacion en 0026 no es la de 0014 más las cuatro columnas al final"


class TestVCoberturaSoloAnadeUnaFila:
    def _anterior(self) -> str:
        return cuerpo_de_vista(_crudo(COBERTURA_ANTERIOR), "v_cobertura").rstrip()

    def _nueva(self) -> str:
        """El cuerpo de `0026` con las dos cuentas de cuarentena devueltas a
        su forma de `0023`: lo demás tiene que ser `0023` carácter a carácter."""
        return cuerpo_de_vista(_crudo(MIGRACION), "v_cobertura").replace(
            PENDIENTES_0026, PENDIENTES_0023
        )

    def test_la_cuarentena_de_contratos_cuenta_anuncios_y_no_filas(self):
        cuerpo = cuerpo_de_vista(_crudo(MIGRACION), "v_cobertura")
        assert cuerpo.count(PENDIENTES_0026) == 2, "numerador y denominador"
        assert PENDIENTES_0023 not in cuerpo

    def test_0026_la_define_y_las_posteriores_solo_la_extienden(self):
        # Fue la última en definirla hasta `0027` (P5b, 2026-09-25). Como
        # con `0022` y `0023`, lo que se ata ya no es que sea la última sino
        # que la define; y además, que toda migración posterior que la
        # re-crea empieza por su cuerpo, es decir, sólo la extiende -- hasta
        # `0029` (S9c, 2026-10-01), que cambia cinco filas de contratos para
        # contar el dinero y los lotes una vez por lote. Desde ella, la
        # atadura es `tests/db/test_varios_adjudicatarios_texto.py`: fila a
        # fila, las de antes sin tocar salvo esas cinco.
        cuerpo = cuerpo_de_vista(_crudo(MIGRACION), "v_cobertura").rstrip()
        assert cuerpo
        marca = re.compile(r"CREATE\s+(?:OR\s+REPLACE\s+)?VIEW\s+v_cobertura\b", re.IGNORECASE)
        posteriores = [
            p for p in sorted((RAIZ / "migraciones").glob("*.sql"))
            if MIGRACION.name < p.name < "0029" and marca.search(sin_comentarios(_crudo(p)))
        ]
        assert [p.name[:4] for p in posteriores] == ["0027", "0028"]
        for posterior in posteriores:
            assert cuerpo_de_vista(_crudo(posterior), "v_cobertura").startswith(cuerpo), (
                f"`{posterior.name}` re-crea `v_cobertura` sin empezar por el cuerpo de `0026`"
            )

    def test_el_cuerpo_de_0023_es_el_principio_del_de_0026(self):
        assert self._nueva().startswith(self._anterior()), (
            "el cuerpo de `v_cobertura` en `0026` no empieza por el de `0023`: "
            "una fila anterior cambió, y las cifras de cobertura tienen UNA definición"
        )

    def test_lo_anadido_es_la_fila_lote_sin_procedimiento_y_nada_mas(self):
        resto = self._nueva()[len(self._anterior()):]
        assert resto.count("UNION ALL") == 1, resto
        assert "SELECT 'contratos', 'lote sin procedimiento', NULL," in resto
        assert "FILTER (WHERE procedimiento_codigo IS NULL)" in resto
        assert "'lotes vigentes (filas vigentes de contrato)'" in resto
        assert re.search(r"FROM v_adjudicacion\s*$", resto), resto


class TestLaMetricaEnLaDisciplinaDeP7:
    def _cuerpo(self) -> str:
        return cuerpo_de_vista(_crudo(MIGRACION), "v_metrica_procedimiento")

    def test_libro_primero(self):
        assert re.match(
            r"\s*AS\s+SELECT\s+'contratos'::text\s+AS\s+libro\s*,",
            self._cuerpo(), flags=re.IGNORECASE,
        ), self._cuerpo()[:80]

    def test_ningun_predicado_de_cobertura(self):
        for nombre, patron in PROHIBIDOS.items():
            encontrado = re.search(patron, self._cuerpo(), flags=re.IGNORECASE)
            assert encontrado is None, (nombre, encontrado and encontrado.group(0))

    def test_ningun_filter_sobre_un_nulo(self):
        assert not re.search(
            r"FILTER\s*\(\s*WHERE[^)]*\bIS\s+NULL\b", self._cuerpo(), flags=re.IGNORECASE
        )

    def test_agrupa_por_el_codigo_y_no_por_el_texto(self):
        # §7: el texto es verbatim y puede variar para un mismo código.
        assert re.search(r"GROUP BY procedimiento_codigo\s*$", self._cuerpo()), (
            self._cuerpo()[-80:]
        )

    def test_ninguna_columna_se_llama_contratos(self):
        # §7: el grano es el lote; los denominadores se llaman `lotes` y
        # `anuncios`.
        assert not re.search(r"\bAS\s+contratos\b", self._cuerpo(), flags=re.IGNORECASE)
