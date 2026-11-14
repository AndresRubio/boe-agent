"""`db/volcados.py`: el plazo de cada `pg_dump` y de cada `pg_restore` (diseño T2 §13.2, DT2d-8).

Sin base ni Docker: el programa de las herramientas es un proceso de Python que se
pone en `Herramientas.prefijo`. Detrás del prefijo llegan `pg_dump -Fc ...` o
`pg_restore ...`, que `python -c` toma por argumentos que no lee, y el proceso corre su
guion tal cual.
"""

from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

import pytest

from boe_agent.db import volcados
from boe_agent.db.volcados import Herramientas, VolcadoIlegible

#: Un programa que no contesta en un minuto: el plazo de las pruebas lo corta mucho antes.
COLGADO = (sys.executable, "-c", "import time; time.sleep(60)")

#: Un programa que acaba enseguida y bien, y escribe algo por su salida.
RAPIDO = (sys.executable, "-c", "import sys; sys.stdout.write('PGDMP')")

#: El plazo de las pruebas, y cuánto puede tardar la prueba en atraparlo: el plazo, el
#: arranque de Python y un margen de sobra.
PLAZO = 1.0
TOPE_EN_LA_PRUEBA = 20.0

DSN = "postgresql://u:clave-secreta@127.0.0.1:1/x"


def _colgadas() -> Herramientas:
    return Herramientas(prefijo=COLGADO, plazo=PLAZO)


def _temporizadores() -> set[threading.Thread]:
    return {hilo for hilo in threading.enumerate() if isinstance(hilo, threading.Timer)}


def test_el_plazo_por_omision_es_de_media_hora():
    assert volcados.PLAZO_DE_UNA_HERRAMIENTA == 1800
    assert Herramientas().plazo == volcados.PLAZO_DE_UNA_HERRAMIENTA
    assert volcados.EN_LA_IMAGEN.plazo == volcados.PLAZO_DE_UNA_HERRAMIENTA


def test_un_pg_dump_que_no_acaba_se_mata_y_no_deja_el_parcial(tmp_path: Path):
    destino = tmp_path / "boe.dump"
    desde = time.monotonic()

    with pytest.raises(VolcadoIlegible) as fallo:
        volcados.volcar(DSN, destino, herramientas=_colgadas())

    assert time.monotonic() - desde < TOPE_EN_LA_PRUEBA
    assert str(fallo.value) == "pg_dump superó su plazo de 1 s"
    assert not destino.exists()
    assert list(tmp_path.iterdir()) == []


def test_el_mensaje_del_plazo_no_cita_el_dsn_ni_la_clave(tmp_path: Path):
    with pytest.raises(VolcadoIlegible) as fallo:
        volcados.volcar(DSN, tmp_path / "boe.dump", herramientas=_colgadas())

    assert "clave-secreta" not in str(fallo.value)
    assert DSN not in str(fallo.value)


def test_un_pg_dump_que_acaba_a_tiempo_no_lo_mata_el_temporizador(tmp_path: Path):
    destino = tmp_path / "boe.dump"

    volcado = volcados.volcar(DSN, destino, herramientas=Herramientas(prefijo=RAPIDO, plazo=30))

    assert volcado.octetos == len(b"PGDMP")
    assert destino.read_bytes() == b"PGDMP"


def test_el_temporizador_se_cancela_al_acabar_el_volcado(tmp_path: Path):
    antes = _temporizadores()

    volcados.volcar(DSN, tmp_path / "boe.dump", herramientas=Herramientas(prefijo=RAPIDO, plazo=30))

    assert _temporizadores() - antes == set()


def test_el_temporizador_se_cancela_aunque_el_volcado_falle(tmp_path: Path):
    antes = _temporizadores()
    fallido = Herramientas(prefijo=(sys.executable, "-c", "import sys; sys.exit(3)"), plazo=30)

    with pytest.raises(VolcadoIlegible, match="código 3"):
        volcados.volcar(DSN, tmp_path / "boe.dump", herramientas=fallido)

    assert _temporizadores() - antes == set()


def test_comprobar_mata_un_pg_restore_que_no_acaba(tmp_path: Path):
    fichero = tmp_path / "boe.dump"
    fichero.write_bytes(b"PGDMP")
    desde = time.monotonic()

    with pytest.raises(VolcadoIlegible) as fallo:
        volcados.comprobar(fichero, herramientas=_colgadas())

    assert time.monotonic() - desde < TOPE_EN_LA_PRUEBA
    assert str(fallo.value) == "pg_restore superó su plazo de 1 s"


def test_un_pg_restore_que_acaba_a_tiempo_pasa(tmp_path: Path):
    fichero = tmp_path / "boe.dump"
    fichero.write_bytes(b"PGDMP")

    volcados.comprobar(fichero, herramientas=Herramientas(prefijo=RAPIDO, plazo=30))


def test_el_pg_restore_de_la_restauracion_tambien_tiene_plazo(tmp_path: Path):
    fichero = tmp_path / "boe.dump"
    fichero.write_bytes(b"PGDMP")

    with pytest.raises(VolcadoIlegible, match="pg_restore superó su plazo de 1 s"):
        volcados._pg_restore(["--exit-on-error", "-d", "x_nueva"], fichero, {}, (DSN,), _colgadas())
