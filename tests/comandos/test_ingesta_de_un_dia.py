"""El punto de entrada de la unidad 2: `python -m boe_agent.comandos.ingesta_de_un_dia`.

**Por qué este fichero existe.** Hasta la reordenación del árbol este `_main`
vivía dentro de `boe_agent/db/paginas_redactadas.py`, y en todo el proyecto no
había **ni un test que lo ejercitara** -- medido al revisar la mudanza: los otros
cinco puntos de entrada los tocan entre dos y cinco ficheros de test, y éste
cero. Lo que `ingerir_dia` hace con un día ya lo fija
`tests/db/test_paginas_redactadas.py` de extremo a extremo; lo que no fijaba
nadie es **el cableado**, que es justo lo que un punto de entrada aporta y lo
único que se pierde al moverlo de fichero: quién abre la conexión, quién aplica
las migraciones, quién construye el `Cliente` y quién informa página a página.

La base llega **virgen** a propósito (`conexion_bd`, no la fixture `conn` que ya
aplica migraciones). Sobre una base ya migrada, quitar el `aplicar` de `_main`
dejaría estos tests en verde y la propiedad incumplida -- el defecto de la casa:
una guarda satisfecha mientras la propiedad que protege se incumple. Sobre una
base virgen no hay ninguna tabla que escribir, así que el `aplicar` es
load-bearing y su ausencia se ve.
"""

import json
import sys

import httpx
import pytest

from tests.apoyo import servidor_concesiones

from boe_agent.comandos import ingesta_de_un_dia
from boe_agent.red.cliente import Cliente


class ConexionQueNoSeCierra:
    """`_main` cierra en su `finally` la conexión que abre, y el test necesita
    seguir leyendo la base después. Mismo motivo y misma forma que en
    `tests/db/test_entidades.py` y `tests/comandos/test_proyeccion.py`."""

    def __init__(self, conn):
        self._conn = conn

    def __getattr__(self, nombre):
        return getattr(self._conn, nombre)

    def close(self):
        pass


@pytest.fixture
def cli(conexion_bd, monkeypatch):
    """El enganche entero contra una base virgen y un BDNS de mentira.

    El `Cliente` se sustituye por su fábrica y no por una instancia: `_main`
    hace `with Cliente() as cliente`, así que lo que hay que interceptar es la
    construcción. Con `transport` inyectado no sale ni un socket."""
    monkeypatch.setattr(
        ingesta_de_un_dia, "conectar", lambda: ConexionQueNoSeCierra(conexion_bd)
    )
    monkeypatch.setattr(
        ingesta_de_un_dia,
        "Cliente",
        lambda: Cliente(
            transport=httpx.MockTransport(servidor_concesiones.servidor()),
            reintentos=1,
        ),
    )
    monkeypatch.setattr(
        sys, "argv", ["ingesta_de_un_dia", servidor_concesiones.DIA.isoformat()]
    )
    return conexion_bd


def _paginas(conn):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT pagina, contenido, registros_descartados "
            "FROM l0_paginas ORDER BY pagina"
        )
        return cur.fetchall()


@pytest.mark.db
class TestElEngancheDeUnDia:
    def test_migra_una_base_virgen_e_ingiere_el_dia(self, cli, capsys):
        """El cableado completo sobre una base sin una sola tabla.

        Se afirma contra la TABLA, no contra lo que el propio script imprime
        de sí mismo: un `_main` que imprimiera el resumen sin escribir nada
        pasaría cualquier comprobación hecha sobre su salida."""
        ingesta_de_un_dia._main()

        paginas = _paginas(cli)
        assert paginas, "el enganche no dejó nada en L0"

        almacenados = [r for _, contenido, _ in paginas for r in json.loads(contenido)]
        assert len(almacenados) == servidor_concesiones.ORGANIZACIONES
        assert sum(d for _, _, d in paginas) == servidor_concesiones.PERSONAS_FISICAS
        # La restricción vinculante, comprobada donde de verdad importa: en
        # lo que quedó escrito, no en lo que el filtro dice haber hecho.
        assert not [
            r for r in almacenados if r["beneficiario"].strip().startswith("*")
        ]

    def test_informa_de_cada_pagina_segun_se_confirma_y_del_resumen(self, cli, capsys):
        """El `al_completar` no es decoración: si la descarga se rompe a
        mitad, lo ya escrito es estado real y el operador tiene que poder
        verlo sin consultar la base. Un `_main` que sólo imprimiera el
        resumen final dejaría el test de arriba en verde."""
        ingesta_de_un_dia._main()

        lineas = capsys.readouterr().out.splitlines()
        por_pagina = [l for l in lineas if l.startswith("página ")]
        assert len(por_pagina) == len(_paginas(cli)), lineas
        assert lineas[-1].startswith("{"), lineas[-1]
        assert f"'recibidos': {servidor_concesiones.TOTAL}" in lineas[-1]

    def test_sin_argumento_no_toca_la_base_y_dice_como_se_usa(
        self, cli, monkeypatch, capsys
    ):
        """Un script, no un CLI -- pero «sin argparse» no es «sin contrato».
        Y lo que no puede pasar es que se caiga DESPUÉS de haber migrado."""
        monkeypatch.setattr(sys, "argv", ["ingesta_de_un_dia"])

        with pytest.raises(SystemExit) as exc:
            ingesta_de_un_dia._main()

        assert "uso: python -m boe_agent.comandos.ingesta_de_un_dia" in str(exc.value)
        with cli.cursor() as cur:
            cur.execute("SELECT to_regclass('l0_paginas')")
            assert cur.fetchone()[0] is None, (
                "el uso incorrecto aplicó migraciones antes de comprobar sus "
                "argumentos: la acción más irreversible del proyecto, hecha de "
                "camino (mismo defecto que el candidato #44)"
            )

    def test_una_fecha_que_no_es_iso_no_migra_nada(self, cli, monkeypatch):
        """`date.fromisoformat` valida antes de `conectar()`, y tiene que
        seguir siendo así por el mismo motivo que el test de arriba."""
        monkeypatch.setattr(sys, "argv", ["ingesta_de_un_dia", "32/13/2025"])

        with pytest.raises(ValueError):
            ingesta_de_un_dia._main()

        with cli.cursor() as cur:
            cur.execute("SELECT to_regclass('l0_paginas')")
            assert cur.fetchone()[0] is None
