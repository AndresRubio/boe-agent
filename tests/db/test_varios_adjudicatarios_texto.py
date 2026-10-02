"""Ataduras de texto de las vistas de `migraciones/0029_varios_adjudicatarios.sql`
(unidad S9c, diseño
`docs/superpowers/specs/2026-10-01-unidad-s9c-varios-adjudicatarios-design.md`,
§2.2).

`0029` re-crea seis vistas para que el dinero de un lote con varios
adjudicatarios cuente una vez. Cada cuerpo nuevo es el de la migración
anterior que la definía (se busca, no se nombra) con **exactamente** los
cambios que aquí se listan, y nada más:

- **`v_adjudicacion`**: su cuerpo anterior, entero, es ahora la subconsulta
  `a`; fuera van las cinco columnas nuevas, al final. El predicado de la
  máscara sigue escrito una sola vez, y su primer `LIKE` sigue siendo el de
  la máscara (`tests/dominio/test_mascara.py`);
- **las cuatro métricas** (`v_metrica_composicion`,
  `v_metrica_concentracion_organo`, `v_metrica_solapamiento`,
  `v_metrica_procedimiento`): las sustituciones de `CAMBIOS_DE_METRICA`, y
  las reglas de P7 (`tests/db/test_metricas_texto.py`) sobre su cuerpo;
- **`v_cobertura`**: fila a fila, las de `0028` sin tocar salvo las cinco de
  `FILAS_CAMBIADAS`, y detrás las dos de `FILAS_ANADIDAS`.

"Compartido" se escribe `adjudicatarios_del_lote > 1`, nunca
`importe_propio IS NULL` (la regla del `IS NULL` de P7 no alcanza a
`v_cobertura`, así que aquí se ata en todo el fichero).

Las comparaciones normalizan los blancos (y los de junto a un paréntesis):
lo que se ata es el SQL, no su sangría. Sin base de datos: no lleva `db`.
"""

from __future__ import annotations

import re
from pathlib import Path

from tests.apoyo.migracion_texto import (
    RAIZ,
    cuerpo_de_vista,
    sin_comentarios,
    ultima_que_define_vista,
)
from tests.db.test_metricas_texto import PROHIBIDOS

MIGRACION = RAIZ / "migraciones" / "0029_varios_adjudicatarios.sql"

#: Las vistas que `0029` re-crea, en su orden en el fichero.
VISTAS = (
    "v_adjudicacion",
    "v_metrica_composicion",
    "v_metrica_concentracion_organo",
    "v_metrica_solapamiento",
    "v_metrica_procedimiento",
    "v_cobertura",
)

#: Las cinco columnas de `v_adjudicacion` (diseño §2.2), detrás de `a.*`.
COLUMNAS_NUEVAS = """
       count(*) OVER lote AS adjudicatarios_del_lote,
       max(a.importe_adjudicacion) OVER lote AS importe_lote,
       row_number() OVER (lote ORDER BY clave_adjudicatario(a.nif_adjudicatario,
                                                            a.adjudicatario_raw) COLLATE "C") = 1
                                            AS representa_al_lote,
       bool_and(a.adjudicatario_sin_clave) OVER lote AS lote_sin_clave,
       CASE WHEN count(*) OVER lote = 1 THEN a.importe_adjudicacion END AS importe_propio
"""
VENTANA = "WINDOW lote AS (PARTITION BY a.documento_id, coalesce(a.lote, '-'))"

#: El predicado de la máscara, tal como lo escribe `v_adjudicacion` desde `0014`.
PREDICADO_DE_MASCARA = "(k.nif_adjudicatario IS NULL OR k.nif_adjudicatario LIKE '%*%')"

#: Por vista de métrica, las sustituciones `(antes, después)` sobre el cuerpo
#: anterior, en blancos normalizados. Cada `antes` aparece una sola vez.
CAMBIOS_DE_METRICA = {
    "v_metrica_composicion": [
        (
            "count(*), sum(importe_adjudicacion) FROM v_adjudicacion",
            "count(*), sum(importe_lote) FILTER (WHERE representa_al_lote) FROM v_adjudicacion",
        ),
    ],
    "v_metrica_concentracion_organo": [
        ("sum(euros) AS euros,", "euros_lotes AS euros,"),
        (
            "coalesce(sum(euros) FILTER (WHERE sin_clave), 0) AS euros_sin_clave,",
            "euros_lotes_sin_clave AS euros_sin_clave,",
        ),
        (
            "* 10000, 2) AS hhi FROM",
            "* 10000, 2) AS hhi, euros_lotes_compartidos AS euros_compartidos FROM",
        ),
        (
            "sum(importe_adjudicacion) AS euros",
            "coalesce(sum(importe_propio), 0) AS euros",
        ),
        (
            "GROUP BY 1, 2, 3) AS b) AS c GROUP BY nif_organo",
            "GROUP BY 1, 2, 3) AS b) AS c"
            " JOIN (SELECT nif_organo,"
            " sum(importe_lote) FILTER (WHERE representa_al_lote) AS euros_lotes,"
            " coalesce(sum(importe_lote) FILTER (WHERE representa_al_lote"
            " AND lote_sin_clave), 0) AS euros_lotes_sin_clave,"
            " coalesce(sum(importe_lote) FILTER (WHERE representa_al_lote"
            " AND adjudicatarios_del_lote > 1"
            " AND NOT lote_sin_clave), 0) AS euros_lotes_compartidos"
            " FROM v_adjudicacion"
            " WHERE nif_organo IS NOT NULL"
            " GROUP BY nif_organo) AS l USING (nif_organo)"
            " GROUP BY nif_organo, euros_lotes, euros_lotes_sin_clave, euros_lotes_compartidos",
        ),
    ],
    "v_metrica_solapamiento": [
        (
            "coalesce(g.euros, 0) AS euros_concesiones FROM",
            "coalesce(g.euros, 0) AS euros_concesiones, k.euros_compartidos FROM",
        ),
        (
            "sum(importe_adjudicacion) AS euros_contratos FROM",
            "coalesce(sum(importe_propio), 0) AS euros_contratos,"
            " coalesce(sum(importe_lote) FILTER (WHERE adjudicatarios_del_lote > 1), 0)"
            " AS euros_compartidos FROM",
        ),
    ],
    "v_metrica_procedimiento": [
        ("count(*) AS lotes,", "count(*) FILTER (WHERE representa_al_lote) AS lotes,"),
        (
            "sum(importe_adjudicacion) AS euros,",
            "sum(importe_lote) FILTER (WHERE representa_al_lote) AS euros,",
        ),
        (
            "coalesce(sum(importe_adjudicacion) FILTER (WHERE adjudicatario_sin_clave), 0)",
            "coalesce(sum(importe_lote) FILTER (WHERE representa_al_lote AND lote_sin_clave), 0)",
        ),
    ],
}

#: Las filas de `v_cobertura` que `0029` cambia (diseño §2.2), enteras.
FILAS_CAMBIADAS = {
    ("contratos", "dinero sin clave"): """
SELECT 'contratos', 'dinero sin clave', NULL,
       coalesce(sum(importe_lote) FILTER (WHERE representa_al_lote AND lote_sin_clave), 0),
       coalesce(sum(importe_lote) FILTER (WHERE representa_al_lote), 0),
       'euros adjudicados vigentes, una vez por lote'
  FROM v_adjudicacion
""",
    ("contratos", "registros retirados"): """
SELECT 'contratos', 'registros retirados', NULL,
       count(*) FILTER (WHERE NOT vigente)::numeric,
       count(*)::numeric,
       'adjudicaciones del BOE vistas alguna vez (documento, lote y adjudicatario)'
  FROM (SELECT bool_or(valid_to IS NULL) AS vigente
          FROM contrato
         GROUP BY documento_id, coalesce(lote, '-'),
                  clave_adjudicatario(nif_adjudicatario, adjudicatario_raw)) AS r
""",
    ("contratos", "dinero retirado"): """
SELECT 'contratos', 'dinero retirado', NULL,
       coalesce(sum(euros) FILTER (WHERE NOT vigente), 0),
       coalesce(sum(euros) FILTER (WHERE NOT vigente), 0)
       + (SELECT coalesce(sum(importe_lote) FILTER (WHERE representa_al_lote), 0)
            FROM v_adjudicacion),
       'euros adjudicados vigentes una vez por lote, mas los de la ultima version de cada lote retirado'
  FROM (SELECT bool_or(vigente) AS vigente, max(importe_adjudicacion) AS euros
          FROM (SELECT DISTINCT ON (documento_id, coalesce(lote, '-'),
                                    clave_adjudicatario(nif_adjudicatario, adjudicatario_raw))
                       documento_id, coalesce(lote, '-') AS lote, importe_adjudicacion,
                       bool_or(valid_to IS NULL) OVER (
                         PARTITION BY documento_id, coalesce(lote, '-'),
                                      clave_adjudicatario(nif_adjudicatario, adjudicatario_raw)
                       ) AS vigente
                  FROM contrato
                 ORDER BY documento_id, coalesce(lote, '-'),
                          clave_adjudicatario(nif_adjudicatario, adjudicatario_raw),
                          valid_from DESC) AS u
         GROUP BY documento_id, lote) AS l
""",
    ("contratos", "lote sin procedimiento"): """
SELECT 'contratos', 'lote sin procedimiento', NULL,
       count(*) FILTER (WHERE representa_al_lote AND procedimiento_codigo IS NULL)::numeric,
       count(*) FILTER (WHERE representa_al_lote)::numeric,
       'lotes vigentes'
  FROM v_adjudicacion
""",
    ("contratos", "lote adjudicado en 0,00 euros"): """
SELECT 'contratos', 'lote adjudicado en 0,00 euros', NULL,
       count(*) FILTER (WHERE representa_al_lote AND importe_lote = 0)::numeric,
       count(*) FILTER (WHERE representa_al_lote)::numeric,
       'lotes vigentes'
  FROM v_adjudicacion
""",
}

#: Las dos filas que `0029` añade detrás de las de `0028`, en este orden.
FILAS_ANADIDAS = [
    """
SELECT 'contratos', 'lote con varios adjudicatarios', NULL,
       count(*) FILTER (WHERE representa_al_lote AND adjudicatarios_del_lote > 1)::numeric,
       count(*) FILTER (WHERE representa_al_lote)::numeric,
       'lotes vigentes'
  FROM v_adjudicacion
""",
    """
SELECT 'contratos', 'dinero en lotes compartidos', NULL,
       coalesce(sum(importe_lote) FILTER (WHERE representa_al_lote
                                            AND adjudicatarios_del_lote > 1
                                            AND NOT lote_sin_clave), 0),
       coalesce(sum(importe_lote) FILTER (WHERE representa_al_lote), 0),
       'euros adjudicados vigentes, una vez por lote (un lote compartido sin ninguna clave cuenta en dinero sin clave)'
  FROM v_adjudicacion
""",
]


def _crudo(camino: Path) -> str:
    return camino.read_text(encoding="utf-8")


def _sql() -> str:
    return sin_comentarios(_crudo(MIGRACION))


def _normalizado(sql: str) -> str:
    """Blancos colapsados, y ninguno junto a un paréntesis por dentro.

    Por qué: lo que se ata es el SQL, y la sangría de una subconsulta (un
    `(` al final de línea, un `)` al principio de la siguiente) no lo cambia."""
    plano = " ".join(sql.split())
    return re.sub(r"\s+\)", ")", re.sub(r"\(\s+", "(", plano)).strip()


def _anterior_que_define(vista: str) -> Path:
    """La migración de mayor número ANTERIOR a `0029` que define `vista`.
    Se busca, no se nombra, como en `test_importe_cero_texto.py`: lo que se
    ata es "parte del cuerpo vigente", no "parte del de tal fichero"."""
    marca = re.compile(rf"CREATE\s+(?:OR\s+REPLACE\s+)?VIEW\s+{vista}\b", re.IGNORECASE)
    previas = [
        p for p in sorted((RAIZ / "migraciones").glob("*.sql"))
        if p.name < MIGRACION.name and marca.search(sin_comentarios(_crudo(p)))
    ]
    assert previas, f"ninguna migración anterior a 0029 define {vista}"
    return previas[-1]


def _cuerpo(vista: str, camino: Path = MIGRACION) -> str:
    return cuerpo_de_vista(_crudo(camino), vista)


class TestLasSentencias:
    def test_las_seis_vistas_se_re_crean_en_este_orden(self):
        vistas = re.findall(
            r"\bCREATE\s+(?:OR\s+REPLACE\s+)?VIEW\s+(\w+)", _sql(), flags=re.IGNORECASE
        )
        assert vistas == list(VISTAS)

    def test_cada_una_es_create_or_replace(self):
        # Sólo se añaden columnas al final: `CREATE OR REPLACE VIEW` basta, y
        # un `DROP VIEW` arrastraría a las que dependen de ellas.
        for vista in VISTAS:
            assert re.search(
                rf"\bCREATE\s+OR\s+REPLACE\s+VIEW\s+{vista}\b", _sql(), flags=re.IGNORECASE
            ), vista
        assert not re.search(r"\bDROP\s+VIEW\b", _sql(), flags=re.IGNORECASE)

    def test_0029_es_la_ultima_que_define_cada_una(self):
        # `v_cobertura` fue la última hasta `0030` (S9e, 2026-10-02), que la
        # re-crea con una fila cambiada y otra añadida. Lo que se ata de ella
        # ya no es que `0029` sea la última sino que la define y que las únicas
        # posteriores son `0030` y `0031` (S9f, 2026-10-02); el resto, fila a
        # fila, lo atan `tests/db/test_cuarentena_parcial_texto.py` y
        # `tests/db/test_desempate_dinero_retirado_texto.py`.
        for vista in VISTAS:
            if vista == "v_cobertura":
                marca = re.compile(
                    rf"CREATE\s+(?:OR\s+REPLACE\s+)?VIEW\s+{vista}\b", re.IGNORECASE
                )
                posteriores = [
                    p.name for p in sorted((RAIZ / "migraciones").glob("*.sql"))
                    if p.name > MIGRACION.name and marca.search(sin_comentarios(_crudo(p)))
                ]
                assert cuerpo_de_vista(_crudo(MIGRACION), vista), vista
                # lista a propósito: cada migración que redefine la vista la
                # añade aquí y trae su propia prueba fila a fila (diseño S9f, 7b)
                assert posteriores == [
                    "0030_cuarentena_parcial.sql",
                    "0031_desempate_dinero_retirado.sql",
                ], vista
                assert ultima_que_define_vista(vista).name == posteriores[-1], vista
            else:
                assert ultima_que_define_vista(vista) == MIGRACION, vista

    def test_ni_escribe_ni_borra_datos(self):
        for palabra in ("INSERT", "UPDATE", "DELETE", "TRUNCATE"):
            assert not re.search(rf"\b{palabra}\b", _sql(), flags=re.IGNORECASE), palabra


class TestVAdjudicacion:
    def test_es_el_cuerpo_anterior_envuelto_con_las_cinco_columnas_detras(self):
        anterior = _normalizado(_cuerpo("v_adjudicacion", _anterior_que_define("v_adjudicacion")))
        assert anterior.startswith("AS SELECT k.documento_id,")
        esperado = _normalizado(
            "AS SELECT a.*," + COLUMNAS_NUEVAS
            + "FROM (" + anterior[len("AS "):] + ") AS a " + VENTANA
        )
        assert _normalizado(_cuerpo("v_adjudicacion")) == esperado

    def test_el_predicado_de_la_mascara_sigue_escrito_una_sola_vez(self):
        # `lote_sin_clave` lee `a.adjudicatario_sin_clave`, no repite el
        # `LIKE`: dos copias de la máscara se comportan igual hasta el día en
        # que divergen (`tests/dominio/test_mascara.py`).
        cuerpo = _normalizado(_cuerpo("v_adjudicacion"))
        assert cuerpo.count("LIKE") == 1
        assert cuerpo.count(PREDICADO_DE_MASCARA) == 1
        primer_like = re.search(r"(?<!NOT )\bLIKE\s*'([^']*)'", cuerpo)
        assert primer_like is not None and primer_like.group(1) == "%*%"

    def test_el_representante_es_la_clave_mas_baja_en_c(self):
        cuerpo = _normalizado(_cuerpo("v_adjudicacion"))
        assert (
            'ORDER BY clave_adjudicatario(a.nif_adjudicatario, a.adjudicatario_raw)'
            ' COLLATE "C") = 1 AS representa_al_lote'
        ) in cuerpo


class TestLasMetricas:
    def test_cada_cuerpo_es_el_anterior_con_los_cambios_listados(self):
        for vista, cambios in CAMBIOS_DE_METRICA.items():
            anterior = _normalizado(_cuerpo(vista, _anterior_que_define(vista)))
            for antes, despues in cambios:
                antes, despues = _normalizado(antes), _normalizado(despues)
                assert anterior.count(antes) == 1, (vista, antes)
                anterior = anterior.replace(antes, despues)
            assert _normalizado(_cuerpo(vista)) == anterior, vista

    def test_las_reglas_de_p7_valen_en_los_cuatro_cuerpos(self):
        for vista in CAMBIOS_DE_METRICA:
            cuerpo = _cuerpo(vista)
            for nombre, patron in PROHIBIDOS.items():
                encontrado = re.search(patron, cuerpo, flags=re.IGNORECASE)
                assert encontrado is None, (vista, nombre, encontrado and encontrado.group(0))
            assert not re.search(
                r"FILTER\s*\(\s*WHERE[^)]*\bIS\s+NULL\b", cuerpo, flags=re.IGNORECASE
            ), vista
            ramas = re.split(r"\bUNION\s+ALL\b", cuerpo, flags=re.IGNORECASE)
            assert re.match(
                r"\s*AS\s+SELECT\s+'(concesiones|contratos)'::text\s+AS\s+libro\s*,",
                ramas[0], flags=re.IGNORECASE,
            ), vista
            for rama in ramas[1:]:
                assert re.match(
                    r"\s*SELECT\s+'(concesiones|contratos)'(::text)?\s*(AS\s+libro\s*)?,",
                    rama, flags=re.IGNORECASE,
                ), vista

    def test_ningun_nif_adjudicatario_queda_sin_upper(self):
        # La regla de `0025` (P7b) sigue en los dos cuerpos que nombran al
        # adjudicatario.
        for vista in ("v_metrica_concentracion_organo", "v_metrica_solapamiento"):
            desnudos = re.findall(r"(?<!upper\()\bnif_adjudicatario\b", _cuerpo(vista))
            assert desnudos == [], vista

    def test_el_dinero_de_un_lote_solo_se_suma_por_su_representante(self):
        # Diseño §2.2: `importe_lote` sólo se suma bajo `representa_al_lote`.
        # La única excepción es `euros_compartidos` de `v_metrica_solapamiento`,
        # que es por NIF y lleva cada lote compartido del NIF una vez.
        sumas = [
            _normalizado(s)
            for s in re.findall(r"sum\(importe_lote\)\s*(FILTER\s*\(\s*WHERE\s+\w+)?", _sql())
        ]
        assert sumas
        excepciones = [s for s in sumas if s != "FILTER (WHERE representa_al_lote"]
        assert excepciones == ["FILTER (WHERE adjudicatarios_del_lote"]


class TestCompartidoSeEscribeComoTal:
    def test_nunca_importe_propio_is_null(self):
        assert not re.search(r"\bimporte_propio\s+IS\s+(NOT\s+)?NULL\b", _sql(), re.IGNORECASE)

    def test_siempre_adjudicatarios_del_lote_mayor_que_uno(self):
        # Toda comparación con la columna, en cualquier forma (`>= 2`, `<> 1`,
        # `= 1`...), sale aquí; sólo una es la escrita.
        comparaciones = re.findall(
            r"\badjudicatarios_del_lote\s*([<>=!]+)\s*(\S+?)[\s),]", _sql()
        )
        assert comparaciones
        assert set(comparaciones) == {(">", "1")}, comparaciones


def _filas(cuerpo: str) -> list[str]:
    """Las ramas del `UNION ALL` de `v_cobertura`, sin comentarios y sin los
    blancos de los bordes (donde quedan los huecos de los comentarios).

    Por qué fila a fila y no `startswith`: `0029` cambia filas del medio, así
    que lo que se ata es que cada una de antes sigue igual salvo las listadas."""
    return [r.strip() for r in re.split(r"\bUNION\s+ALL\b", cuerpo)]


def _figura(fila: str) -> tuple[str, str]:
    encontrada = re.search(r"SELECT\s+'(concesiones|contratos)',\s*'([^']*)'", fila)
    assert encontrada is not None, fila[:80]
    return encontrada.group(1), encontrada.group(2)


class TestVCobertura:
    def _anteriores(self) -> list[str]:
        return _filas(_cuerpo("v_cobertura", _anterior_que_define("v_cobertura")))

    def _nuevas(self) -> list[str]:
        return _filas(_cuerpo("v_cobertura"))

    def test_las_filas_anteriores_no_cambian_salvo_las_cinco(self):
        anteriores, nuevas = self._anteriores(), self._nuevas()
        assert len(nuevas) == len(anteriores) + len(FILAS_ANADIDAS)
        cambiadas = set()
        for vieja, nueva in zip(anteriores, nuevas):
            assert _figura(nueva) == _figura(vieja)
            if _figura(vieja) in FILAS_CAMBIADAS:
                assert _normalizado(nueva) == _normalizado(FILAS_CAMBIADAS[_figura(vieja)]), (
                    _figura(vieja)
                )
                assert nueva != vieja
                cambiadas.add(_figura(vieja))
            else:
                assert nueva == vieja, _figura(vieja)
        assert cambiadas == set(FILAS_CAMBIADAS)

    def test_detras_van_las_dos_filas_nuevas(self):
        anadidas = self._nuevas()[len(self._anteriores()):]
        assert [_normalizado(f) for f in anadidas] == [
            _normalizado(f) for f in FILAS_ANADIDAS
        ]

    def test_las_filas_de_contratos_vigentes_siguen_por_fila(self):
        # Cada adjudicatario de un lote marco es su propio contrato: estas
        # tres siguen contando filas vigentes, no lotes.
        for figura in ("adjudicatario sin clave", "comprador sin fila en organo",
                       "contrato sin comprador"):
            fila = next(f for f in self._nuevas() if _figura(f) == ("contratos", figura))
            assert "'contratos vigentes'" in fila
            assert "representa_al_lote" not in fila
