"""`comandos/tuberia.configuracion`: los plazos de sesión que lleva cada DSN de la corrida
(diseño T2 §13.2 punto 3, DT2d-9), y la profundidad del re-barrido diario (O-2).

Sin base: sólo lee DSN y los devuelve.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from psycopg.conninfo import conninfo_to_dict

from boe_agent.comandos import tuberia
from boe_agent.db import volcados

DSN_5433 = "postgresql://x:clave-de-5433@127.0.0.1:1/x"
DSN_COPIA = "postgresql://y:clave-de-5434@127.0.0.1:2/postgres"


NUESTRAS = "-c lock_timeout=5min -c client_connection_check_interval=10s"


def _entorno(datos: Path, **cambios: str) -> dict[str, str]:
    return {
        "BOE_AGENT_DSN": DSN_5433,
        tuberia.VARIABLE_IMAGEN: "abc1234",
        tuberia.VARIABLE_DATOS: str(datos),
        tuberia.VARIABLE_COPIA: DSN_COPIA,
        **cambios,
    }


def test_las_constantes_de_los_plazos():
    assert tuberia.PLAZO_DE_CONEXION == 10
    assert tuberia.PLAZO_DE_BLOQUEO == "5min"
    assert tuberia.INTERVALO_DE_COMPROBACION == "10s"


def test_el_rebarrido_diario_de_bdns_cubre_180_dias():
    # O-2: la profundidad la eligió el dueño el 2026-12-21 (PROGRESS §126).
    assert tuberia.DIAS_DEL_REBARRIDO == 180


def test_los_dos_dsn_llevan_los_tres_plazos_de_sesion(tmp_path: Path):
    leida = tuberia.configuracion(_entorno(tmp_path))

    for dsn, original in ((leida.dsn, DSN_5433), (leida.dsn_copia, DSN_COPIA)):
        partes = conninfo_to_dict(dsn)
        assert str(partes["connect_timeout"]) == "10"
        assert partes["options"] == NUESTRAS
        # Lo demás del DSN queda como estaba.
        original_partes = conninfo_to_dict(original)
        for clave, valor in original_partes.items():
            assert partes[clave] == valor


def test_las_options_del_dsn_se_conservan_y_las_nuestras_van_detras(tmp_path: Path):
    propio = DSN_5433 + "?options=-c%20search_path%3Dpublic"

    leida = tuberia.configuracion(_entorno(tmp_path, BOE_AGENT_DSN=propio))

    assert conninfo_to_dict(leida.dsn)["options"] == f"-c search_path=public {NUESTRAS}"


def test_pgoptions_del_entorno_no_se_pierde_al_poner_options_en_el_dsn(tmp_path: Path):
    leida = tuberia.configuracion(_entorno(tmp_path, PGOPTIONS="-c work_mem=8MB"))

    assert conninfo_to_dict(leida.dsn)["options"] == f"-c work_mem=8MB {NUESTRAS}"


def test_un_connect_timeout_del_dsn_gana_al_nuestro(tmp_path: Path):
    propio = DSN_5433 + "?connect_timeout=3"

    leida = tuberia.configuracion(_entorno(tmp_path, BOE_AGENT_DSN=propio))

    assert str(conninfo_to_dict(leida.dsn)["connect_timeout"]) == "3"
    assert str(conninfo_to_dict(leida.dsn_copia)["connect_timeout"]) == "10"


def test_los_plazos_no_salen_en_el_repr_de_la_configuracion(tmp_path: Path):
    leida = tuberia.configuracion(_entorno(tmp_path))

    texto = repr(leida)
    assert "connect_timeout" not in texto and "lock_timeout" not in texto
    assert "client_connection_check_interval" not in texto
    assert "clave-de-5433" not in texto and "clave-de-5434" not in texto


def test_una_variable_vacia_se_sigue_rechazando(tmp_path: Path):
    with pytest.raises(tuberia.ConfiguracionIncompleta, match="BOE_AGENT_DSN"):
        tuberia.configuracion(_entorno(tmp_path, BOE_AGENT_DSN="  "))


def test_un_dsn_que_no_se_lee_se_rechaza_sin_repetir_su_texto(tmp_path: Path):
    with pytest.raises(tuberia.ConfiguracionIncompleta) as fallo:
        tuberia.configuracion(_entorno(tmp_path, BOE_AGENT_DSN="esto-no-es=un=dsn clave-torcida"))

    assert "BOE_AGENT_DSN" in str(fallo.value)
    assert "clave-torcida" not in str(fallo.value)


def test_las_bases_de_la_copia_heredan_los_plazos(tmp_path: Path):
    """`volcados` abre `postgres`, `<base>` y `<base>_nueva` desde el DSN de la copia: cada una
    lleva los tres plazos, y el entorno de las herramientas no lleva ninguno."""
    leida = tuberia.configuracion(_entorno(tmp_path))

    copia = leida.dsn_copia
    for dsn in (volcados._en(copia, "postgres"), volcados._en(copia, volcados.BASE_SERVIDA),
                volcados.dsn_de_la_nueva(copia)):
        partes = conninfo_to_dict(dsn)
        assert partes["options"] == NUESTRAS
        assert str(partes["connect_timeout"]) == "10"
    hijo = volcados.entorno(copia)
    assert hijo.get("PGOPTIONS") == os.environ.get("PGOPTIONS")
    assert hijo.get("PGCONNECT_TIMEOUT") == os.environ.get("PGCONNECT_TIMEOUT")
