"""Ataduras de texto entre `v_cobertura` y el Python vivo que espeja (`0032`,
diseño `docs/superpowers/specs/2026-10-15-revision-correcciones-design.md`,
§3 y §4). El SQL no puede importar Python, así que lleva copias, y esto las
ata: se ponen rojas cuando se mueve el lado de Python.

- **`formalizaciones de L0 sin contrato ni cuarentena` decide qué es una
  formalización con la prueba del parser**: el mismo patrón que
  `anuncios.parsear` (`PATRON_MODALIDAD`), la misma modalidad
  (`MODALIDAD_ADJUDICA`) y el endpoint en el que `documentos_integros` guarda
  los anuncios (`ENDPOINT_ANUNCIO`). Si el parser cambiase de modalidad, un
  test de comportamiento sembrado con la constante seguiría verde mientras la
  fila dejaría de contar ninguna formalización real.
- **Un registro de `cuarentena` es la misma clave en la vista y en la
  retención de la conciliación** (`concesiones_versionadas`): las dos cuentan
  cada registro una vez, y dos copias de "quién es un registro" divergen el día
  en que una cambia.
- **La marca del periodo y los dos ajustes son los de `v_periodo`** (`0036`,
  A8b): `cobertura.MARCA_DEL_PERIODO` es lo que `v_periodo.marca` vale con un
  periodo puesto, y los lectores parten las compañeras por ella; los nombres
  de los ajustes de `dominio.periodo` son los que `v_periodo` lee.

Lee la ÚLTIMA definición de `v_cobertura` (`ultima_que_define_vista`), no
`0032`: la migración que la redefina pasa por aquí. Sin comentarios
(`tests/apoyo/migracion_texto.py`). Sin base de datos: no lleva `db`.
"""

from __future__ import annotations

import re

from boe_agent.comandos import cobertura
from boe_agent.db import concesiones_versionadas
from boe_agent.db.documentos_integros import ENDPOINT_ANUNCIO
from boe_agent.dominio.periodo import AJUSTE_DESDE, AJUSTE_HASTA
from boe_agent.parseo import anuncios
from tests.apoyo.migracion_texto import cuerpo_de_vista, ultima_que_define_vista

FIGURA_FORMALIZACIONES = "formalizaciones de L0 sin contrato ni cuarentena"


def _cuerpo() -> str:
    camino = ultima_que_define_vista("v_cobertura")
    return cuerpo_de_vista(camino.read_text(encoding="utf-8"), "v_cobertura")


def _rama(figura: str) -> str:
    """La rama del `UNION ALL` de nivel superior que sirve `figura`."""
    ramas = [
        r for r in re.split(r"\bUNION\s+ALL\b", _cuerpo())
        if re.search(rf"SELECT\s+'(?:concesiones|contratos)',\s*'{re.escape(figura)}'", r)
    ]
    assert len(ramas) == 1, f"{len(ramas)} ramas de v_cobertura sirven {figura!r}"
    return ramas[0]


class TestLaFormalizacionEsLaDelParser:
    def test_el_patron_es_el_de_parsear(self):
        """`*` se escribe `{0,}` en la migración, que es el mismo cuantificador:
        la red de `tests/dominio/test_mascara.py` exige que un `*` dentro de un
        literal de migración sea una guarda de máscara declarada, y éste no lo es."""
        patrones = re.findall(r"\bsubstring\s*\([^']*FROM\s+'([^']*)'", _rama(FIGURA_FORMALIZACIONES))
        assert patrones == [anuncios.PATRON_MODALIDAD.replace("*", "{0,}")], patrones

    def test_la_modalidad_es_la_que_adjudica(self):
        comparada = re.findall(r"\)\s*=\s*'([^']*)'", _rama(FIGURA_FORMALIZACIONES))
        assert comparada == [anuncios.MODALIDAD_ADJUDICA], comparada

    def test_los_blancos_que_quita_son_blancos_para_python(self):
        """La prueba del parser es `.strip()`; la de la vista quita los cuatro
        blancos de XML. Lo que la vista quita, Python también lo quita. Al revés
        no: un blanco Unicode que XML admite (`\\xa0`, `\\u2009`…) alrededor de la
        modalidad lo quita `.strip()` y no la vista -- hueco declarado en la
        cabecera de `0032`, (c)."""
        (quitados,) = re.findall(r"btrim\s*\(.*,\s*E'([^']*)'\s*\)", _rama(FIGURA_FORMALIZACIONES))
        caracteres = quitados.encode("ascii").decode("unicode_escape")
        assert caracteres and all(c.isspace() for c in caracteres), repr(caracteres)

    def test_lee_los_anuncios_y_no_los_sumarios(self):
        endpoints = re.findall(r"\bendpoint\s*=\s*'([^']*)'", _rama(FIGURA_FORMALIZACIONES))
        assert endpoints == [ENDPOINT_ANUNCIO], endpoints


class TestUnRegistroEsLaMismaClaveEnLaVistaYEnLaRetencion:
    def test_cada_clave_de_la_vista_es_la_de_la_retencion(self):
        # La de la retención lleva el alias `q.`; la de la vista, columnas
        # sueltas. Se comparan sin alias y sin blancos.
        def _plana(expresion: str) -> str:
            return re.sub(r"\s+", "", expresion.replace("q.", ""))

        retencion = _plana(concesiones_versionadas._CLAVE_DE_REGISTRO_EN_CUARENTENA)
        claves = re.findall(r"coalesce\s*\(\s*'id:'.*?\bposicion\s*\)", _cuerpo(), flags=re.DOTALL)
        assert claves, "v_cobertura no lleva ninguna clave de registro de cuarentena"
        assert {_plana(c) for c in claves} == {retencion}, claves


class TestLaMarcaDelPeriodoEsLaDeVPeriodo:
    """`v_periodo` (su última definición, `0036`) vale `''` sin periodo y la
    marca con él; las filas periodizadas de `v_cobertura` la pegan a su
    `poblacion`, y Python la busca con `cobertura.MARCA_DEL_PERIODO`."""

    def _cuerpo(self) -> str:
        camino = ultima_que_define_vista("v_periodo")
        return cuerpo_de_vista(camino.read_text(encoding="utf-8"), "v_periodo")

    def test_la_marca_de_python_es_la_de_la_vista(self):
        cuerpo = self._cuerpo()
        assert re.findall(r"\bELSE\s+'([^']*)'\s+END\s+AS\s+marca\b", cuerpo) == [
            cobertura.MARCA_DEL_PERIODO]
        assert re.findall(r"\bTHEN\s+'([^']*)'", cuerpo) == [""]

    def test_los_ajustes_de_python_son_los_que_lee_la_vista(self):
        leidos = re.findall(r"\bcurrent_setting\s*\(\s*'([^']*)'", self._cuerpo())
        assert set(leidos) == {AJUSTE_DESDE, AJUSTE_HASTA}, leidos
