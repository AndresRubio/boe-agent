"""Ataduras de texto de la vista de `migraciones/0031_desempate_dinero_retirado.sql`
(unidad S9f, diseño
`docs/superpowers/specs/2026-10-02-unidad-s9f-limpieza-design.md`, §2 y §3).

`0031` re-crea una sola vista, `v_cobertura`, para que las dos filas de
`dinero retirado` desempaten la "última versión" de cada clave por
`version_id`. Su cuerpo es el de `0030` (se busca, no se nombra) con
**exactamente** esto y nada más:

- **dos filas cambiadas** (`FILAS_CAMBIADAS`): `concesiones / dinero retirado`
  y `contratos / dinero retirado`. En cada una, el `ORDER BY` del
  `DISTINCT ON` gana `version_id DESC` detrás de `valid_from DESC`;
- **ninguna fila añadida**, y ninguna movida de sitio.

Modelo: `tests/db/test_cuarentena_parcial_texto.py`. Las comparaciones
normalizan los blancos: lo que se ata es el SQL, no su sangría. Sin base de
datos: no lleva `db`. El comportamiento (que gane la versión de mayor
`version_id`) lo ata `tests/db/test_vistas.py`.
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

MIGRACION = RAIZ / "migraciones" / "0031_desempate_dinero_retirado.sql"

#: Las dos filas de `v_cobertura` que `0031` cambia, enteras.
FILAS_CAMBIADAS = {
    ("concesiones", "dinero retirado"): """
SELECT 'concesiones', 'dinero retirado', NULL,
       coalesce(sum(ayuda_equivalente) FILTER (WHERE NOT vigente), 0),
       coalesce(sum(ayuda_equivalente), 0),
       'euros de ayuda_equivalente de la ultima version de cada registro visto'
  FROM (SELECT DISTINCT ON (cod_concesion) ayuda_equivalente,
               bool_or(valid_to IS NULL) OVER (PARTITION BY cod_concesion) AS vigente
          FROM concesion ORDER BY cod_concesion, valid_from DESC, version_id DESC) AS u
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
                          valid_from DESC, version_id DESC) AS u
         GROUP BY documento_id, lote) AS l
""",
}


def _crudo(camino: Path) -> str:
    return camino.read_text(encoding="utf-8")


def _sql() -> str:
    return sin_comentarios(_crudo(MIGRACION))


def _normalizado(sql: str) -> str:
    """Blancos colapsados, y ninguno junto a un paréntesis por dentro."""
    plano = " ".join(sql.split())
    return re.sub(r"\s+\)", ")", re.sub(r"\(\s+", "(", plano)).strip()


def _anterior_que_define(vista: str) -> Path:
    """La migración de mayor número ANTERIOR a `0031` que define `vista`."""
    marca = re.compile(rf"CREATE\s+(?:OR\s+REPLACE\s+)?VIEW\s+{vista}\b", re.IGNORECASE)
    previas = [
        p for p in sorted((RAIZ / "migraciones").glob("*.sql"))
        if p.name < MIGRACION.name and marca.search(sin_comentarios(_crudo(p)))
    ]
    assert previas, f"ninguna migración anterior a 0031 define {vista}"
    return previas[-1]


def _filas(cuerpo: str) -> list[str]:
    """Las ramas del `UNION ALL` de `v_cobertura`, sin comentarios y sin los
    blancos de los bordes. El `UNION` (a secas) de `cuarentena` no parte:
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

    def test_las_columnas_son_las_de_0030(self):
        # `CREATE OR REPLACE VIEW` no admite cambiar las columnas: la lista
        # de nombres de `0030` se repite tal cual.
        cabecera = r"CREATE\s+OR\s+REPLACE\s+VIEW\s+v_cobertura\s*(\([^)]*\))\s*AS"
        nueva = re.search(cabecera, _sql(), re.IGNORECASE)
        vieja = re.search(
            cabecera, sin_comentarios(_crudo(_anterior_que_define("v_cobertura"))), re.IGNORECASE
        )
        assert nueva and vieja
        assert _normalizado(nueva.group(1)) == _normalizado(vieja.group(1))

    def test_0030_es_la_anterior_y_0031_la_ultima_que_define_v_cobertura(self):
        assert _anterior_que_define("v_cobertura").name == "0030_cuarentena_parcial.sql"
        assert ultima_que_define_vista("v_cobertura") == MIGRACION


class TestVCobertura:
    def _anteriores(self) -> list[str]:
        return _filas(cuerpo_de_vista(_crudo(_anterior_que_define("v_cobertura")), "v_cobertura"))

    def _nuevas(self) -> list[str]:
        return _filas(cuerpo_de_vista(_crudo(MIGRACION), "v_cobertura"))

    def test_las_filas_anteriores_no_cambian_salvo_las_dos_de_dinero_retirado(self):
        anteriores, nuevas = self._anteriores(), self._nuevas()
        assert len(nuevas) == len(anteriores)      # ninguna fila añadida ni quitada
        cambiadas = set()
        for vieja, nueva in zip(anteriores, nuevas):
            assert _figura(nueva) == _figura(vieja)          # ni movida de sitio
            if _figura(vieja) in FILAS_CAMBIADAS:
                assert _normalizado(nueva) == _normalizado(FILAS_CAMBIADAS[_figura(vieja)]), (
                    _figura(vieja)
                )
                assert nueva != vieja
                cambiadas.add(_figura(vieja))
            else:
                assert nueva == vieja, _figura(vieja)
        assert cambiadas == set(FILAS_CAMBIADAS)

    def test_el_conjunto_de_figuras_es_el_de_0030(self):
        antes = [_figura(f) for f in self._anteriores()]
        despues = [_figura(f) for f in self._nuevas()]
        assert despues == antes

    def test_lo_unico_que_cambia_es_version_id_desc_detras_de_valid_from_desc(self):
        # Atadura independiente de la lista de arriba: quitar el desempate
        # de una sola fila, o ponerlo en otra parte del `ORDER BY`, la rompe.
        anteriores = {_figura(f): _normalizado(f) for f in self._anteriores()}
        nuevas = {_figura(f): _normalizado(f) for f in self._nuevas()}
        for figura in FILAS_CAMBIADAS:
            # `0030` cierra el ORDER BY con `valid_from DESC) AS u`.
            esperada = anteriores[figura].replace(
                "valid_from DESC) AS u", "valid_from DESC, version_id DESC) AS u"
            )
            assert nuevas[figura] == esperada, figura
            assert nuevas[figura].count("version_id DESC") == 1, figura
