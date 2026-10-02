"""Ataduras de texto de la vista de `migraciones/0030_cuarentena_parcial.sql`
(unidad S9e, diseño
`docs/superpowers/specs/2026-10-02-unidad-s9e-cuarentena-parcial-design.md`,
§2.1).

`0030` re-crea una sola vista, `v_cobertura`, para que la cuota de
cuarentena de los contratos cuente cada anuncio una vez. Su cuerpo es el de
`0029` (se busca, no se nombra) con **exactamente** esto y nada más:

- **una fila cambiada**, `contratos / cuarentena` (`FILAS_CAMBIADAS`): un
  grano, el anuncio, y el denominador sobre la unión;
- **una fila añadida** (`FILAS_ANADIDAS`), justo detrás de la cambiada y no
  al final: `contratos / cuarentena con contrato vigente`.

Modelo: `tests/db/test_varios_adjudicatarios_texto.py`. Las comparaciones
normalizan los blancos: lo que se ata es el SQL, no su sangría. Sin base de
datos: no lleva `db`.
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

MIGRACION = RAIZ / "migraciones" / "0030_cuarentena_parcial.sql"

#: La única fila de `v_cobertura` que `0030` cambia, entera.
FILAS_CAMBIADAS = {
    ("contratos", "cuarentena"): """
SELECT 'contratos', 'cuarentena', NULL,
       (SELECT count(DISTINCT documento_id) FROM contrato_cuarentena WHERE resuelta_en IS NULL)::numeric,
       (SELECT count(DISTINCT documento_id)
          FROM (SELECT documento_id FROM contrato WHERE valid_to IS NULL
                UNION
                SELECT documento_id FROM contrato_cuarentena WHERE resuelta_en IS NULL) AS intentados)::numeric,
       'anuncios del BOE intentados (con contrato vigente o cuarentena abierta, cada uno una vez)'
""",
}

#: La fila que `0030` añade, justo detrás de `cuarentena` (no al final).
FILAS_ANADIDAS = [
    """
SELECT 'contratos', 'cuarentena con contrato vigente', NULL,
       (SELECT count(DISTINCT q.documento_id)
          FROM contrato_cuarentena q
         WHERE q.resuelta_en IS NULL
           AND EXISTS (SELECT 1 FROM contrato c
                        WHERE c.documento_id = q.documento_id AND c.valid_to IS NULL))::numeric,
       (SELECT count(DISTINCT documento_id) FROM contrato_cuarentena WHERE resuelta_en IS NULL)::numeric,
       'anuncios en cuarentena abierta (con algun contrato vigente: lotes escritos en esta u otra pasada, o versiones anteriores que siguen vigentes)'
""",
]


def _crudo(camino: Path) -> str:
    return camino.read_text(encoding="utf-8")


def _sql() -> str:
    return sin_comentarios(_crudo(MIGRACION))


def _normalizado(sql: str) -> str:
    """Blancos colapsados, y ninguno junto a un paréntesis por dentro."""
    plano = " ".join(sql.split())
    return re.sub(r"\s+\)", ")", re.sub(r"\(\s+", "(", plano)).strip()


def _anterior_que_define(vista: str) -> Path:
    """La migración de mayor número ANTERIOR a `0030` que define `vista`."""
    marca = re.compile(rf"CREATE\s+(?:OR\s+REPLACE\s+)?VIEW\s+{vista}\b", re.IGNORECASE)
    previas = [
        p for p in sorted((RAIZ / "migraciones").glob("*.sql"))
        if p.name < MIGRACION.name and marca.search(sin_comentarios(_crudo(p)))
    ]
    assert previas, f"ninguna migración anterior a 0030 define {vista}"
    return previas[-1]


def _filas(cuerpo: str) -> list[str]:
    """Las ramas del `UNION ALL` de `v_cobertura`, sin comentarios y sin los
    blancos de los bordes. El `UNION` (a secas) de la fila cambiada no parte:
    `\\bUNION\\s+ALL\\b` no lo reconoce."""
    return [r.strip() for r in re.split(r"\bUNION\s+ALL\b", cuerpo)]


def _figura(fila: str) -> tuple[str, str]:
    encontrada = re.search(r"SELECT\s+'(concesiones|contratos)',\s*'([^']*)'", fila)
    assert encontrada is not None, fila[:80]
    return encontrada.group(1), encontrada.group(2)


class TestLaSentencia:
    def test_es_una_sola_create_or_replace_view_de_v_cobertura(self):
        vistas = re.findall(
            r"\bCREATE\s+(?:OR\s+REPLACE\s+)?VIEW\s+(\w+)", _sql(), flags=re.IGNORECASE
        )
        assert vistas == ["v_cobertura"]
        assert re.search(r"\bCREATE\s+OR\s+REPLACE\s+VIEW\s+v_cobertura\b", _sql(), re.IGNORECASE)
        assert len(re.findall(r";", _sql())) == 1

    def test_ni_escribe_ni_borra_datos(self):
        for palabra in ("INSERT", "UPDATE", "DELETE", "TRUNCATE", "DROP"):
            assert not re.search(rf"\b{palabra}\b", _sql(), flags=re.IGNORECASE), palabra

    def test_las_columnas_son_las_de_0029(self):
        # `CREATE OR REPLACE VIEW` no admite cambiar las columnas: la lista
        # de nombres de `0029` se repite tal cual.
        cabecera = r"CREATE\s+OR\s+REPLACE\s+VIEW\s+v_cobertura\s*(\([^)]*\))\s*AS"
        nueva = re.search(cabecera, _sql(), re.IGNORECASE)
        vieja = re.search(
            cabecera, sin_comentarios(_crudo(_anterior_que_define("v_cobertura"))), re.IGNORECASE
        )
        assert nueva and vieja
        assert _normalizado(nueva.group(1)) == _normalizado(vieja.group(1))

    def test_0029_es_la_anterior_y_0030_define_v_cobertura(self):
        # `0030` fue la última que define `v_cobertura` hasta `0031` (S9f,
        # 2026-10-02), que la re-crea con dos filas cambiadas. Lo que se ata
        # aquí es que `0029` es su anterior, que `0030` la define y que la
        # única posterior es `0031`; el resto, fila a fila, lo ata
        # `tests/db/test_desempate_dinero_retirado_texto.py`.
        assert _anterior_que_define("v_cobertura").name == "0029_varios_adjudicatarios.sql"
        marca = re.compile(r"CREATE\s+(?:OR\s+REPLACE\s+)?VIEW\s+v_cobertura\b", re.IGNORECASE)
        posteriores = [
            p.name for p in sorted((RAIZ / "migraciones").glob("*.sql"))
            if p.name > MIGRACION.name and marca.search(sin_comentarios(_crudo(p)))
        ]
        assert cuerpo_de_vista(_crudo(MIGRACION), "v_cobertura")
        # lista a propósito: cada migración que redefine la vista la añade aquí
        # y trae su propia prueba fila a fila (diseño S9f, 7b)
        assert posteriores == ["0031_desempate_dinero_retirado.sql"]
        assert ultima_que_define_vista("v_cobertura").name == posteriores[-1]


class TestVCobertura:
    def _anteriores(self) -> list[str]:
        return _filas(cuerpo_de_vista(_crudo(_anterior_que_define("v_cobertura")), "v_cobertura"))

    def _nuevas(self) -> list[str]:
        return _filas(cuerpo_de_vista(_crudo(MIGRACION), "v_cobertura"))

    def test_las_filas_anteriores_no_cambian_salvo_la_de_cuarentena(self):
        anteriores, nuevas = self._anteriores(), self._nuevas()
        assert len(nuevas) == len(anteriores) + len(FILAS_ANADIDAS)
        # La añadida va justo detrás de la cambiada: se salta al emparejar.
        posicion = next(i for i, f in enumerate(anteriores) if _figura(f) in FILAS_CAMBIADAS)
        sin_anadidas = nuevas[: posicion + 1] + nuevas[posicion + 1 + len(FILAS_ANADIDAS):]
        cambiadas = set()
        for vieja, nueva in zip(anteriores, sin_anadidas):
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

    def test_la_fila_nueva_va_justo_detras_de_cuarentena(self):
        nuevas = self._nuevas()
        figuras = [_figura(f) for f in nuevas]
        i = figuras.index(("contratos", "cuarentena"))
        anadidas = nuevas[i + 1 : i + 1 + len(FILAS_ANADIDAS)]
        assert [_normalizado(f) for f in anadidas] == [_normalizado(f) for f in FILAS_ANADIDAS]
        assert figuras.count(("contratos", "cuarentena con contrato vigente")) == 1

    def test_el_conjunto_de_figuras_es_el_de_0029_mas_la_nueva(self):
        antes = [_figura(f) for f in self._anteriores()]
        despues = [_figura(f) for f in self._nuevas()]
        assert sorted(despues) == sorted(antes + [("contratos", "cuarentena con contrato vigente")])

    def test_la_cuarentena_ya_no_suma_dos_cuentas(self):
        # El defecto de `0029` era `A + B` con `B` también dentro de `A`; el
        # grano `(ventana, documento_id)` tampoco queda en ninguna fila.
        cuerpo = _normalizado(cuerpo_de_vista(_crudo(MIGRACION), "v_cobertura"))
        assert "count(DISTINCT (ventana, documento_id))" not in cuerpo
        fila = _normalizado(next(
            f for f in self._nuevas() if _figura(f) == ("contratos", "cuarentena")
        ))
        assert re.search(r"\bUNION\b(?!\s+ALL)", fila)
        assert ") + (" not in fila
