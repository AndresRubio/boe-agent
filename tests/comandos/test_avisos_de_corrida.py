"""Los avisos de una corrida (`comandos/avisos_de_corrida.py`, diseño
`2026-11-12-unidad-t2-tuberia-mac-design.md` §2.6 y §11): sus claves, cuáles
son nuevos y el texto de `aviso.txt`. Sin base ni red: las filas se construyen
aquí con los tipos que devuelven los lectores de `db/`."""

import re
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from boe_agent.comandos import avisos_de_corrida as avisos
from boe_agent.comandos.avisos_de_corrida import Aviso
from boe_agent.db import concesiones_versionadas, contratos
from boe_agent.db.cola import FilaAbierta
from boe_agent.db.entidades import OrganismoSinTipo
from boe_agent.dominio.tipo_entidad import organismos_fuera

INSTANTE = datetime(2026, 11, 13, 7, 0, tzinfo=timezone.utc)


def _fila(ventana: str, estado: str, ultimo_error: str | None = None) -> FilaAbierta:
    return FilaAbierta(ventana, estado, 1, ultimo_error, INSTANTE, False)


def _organismo(nif: str) -> OrganismoSinTipo:
    return OrganismoSinTipo(nif, "ORGANISMO DE PRUEBA (SINTETICO)", "2025-03", Decimal("2000000"))


# --- Las claves ------------------------------------------------------------


def test_las_cuarentenas_llevan_su_nueva_y_el_boe_no_lleva_detalle():
    bdns = avisos.cuarentenas_bdns([
        concesiones_versionadas.CausaAbierta("sin_instrumento", "instrumento", 3, INSTANTE, True),
        concesiones_versionadas.CausaAbierta("importe_negativo", "importe", 1, INSTANTE, False),
    ])
    boe = avisos.cuarentenas_boe([contratos.CausaAbierta("sin_adjudicatarios", 2, INSTANTE, True)])

    assert bdns == {
        "cuarentena:bdns:sin_instrumento:instrumento": True,
        "cuarentena:bdns:importe_negativo:importe": False,
    }
    assert boe == {"cuarentena:boe:sin_adjudicatarios": True}


def test_un_detalle_que_no_es_un_campo_va_como_huella():
    """Revisión de Task 7, 1: el rechazo del almacén pone el mensaje de
    PostgreSQL en `detalle`. La clave lleva su huella, estable, y no el
    texto."""
    detalle = 'duplicate key value violates unique constraint "concesion_pkey" marca-777'
    causa = concesiones_versionadas.CausaAbierta("rechazo_del_almacen", detalle, 1, INSTANTE, True)

    [clave] = avisos.cuarentenas_bdns([causa])
    [otra] = avisos.cuarentenas_bdns([causa._replace(abiertas=4)])

    assert "marca-777" not in clave and " " not in clave
    assert clave == otra
    assert clave.startswith("cuarentena:bdns:rechazo_del_almacen:")
    assert len(clave.rsplit(":", 1)[1]) == avisos.LARGO_DE_LA_HUELLA
    assert avisos.detalle_de_la_clave("fechaConcesion") == "fechaConcesion"
    assert avisos.detalle_de_la_clave("id_persona vale 5") != "id_persona vale 5"


@pytest.mark.parametrize("detalle", [
    "_interno",                 # empieza por un guion bajo
    "beneficiario.nif",         # lleva un punto
    "c" * 60,                   # sesenta caracteres, el máximo
    "anualidad2024",            # cuatro cifras seguidas no son un identificador
])
def test_un_campo_va_tal_cual(detalle):
    """Revisión final, 1: cada rama de la regla de un campo, del lado que
    deja pasar."""
    assert avisos.detalle_de_la_clave(detalle) == detalle


@pytest.mark.parametrize("detalle", [
    "2024anualidad",            # empieza por una cifra
    "c" * 61,                   # uno más que el máximo
    "X1234567L",                # un NIE
    "campo12345",               # cinco cifras seguidas
])
def test_lo_que_no_es_un_campo_va_como_huella(detalle):
    """Revisión final, 1: cada rama de la regla de un campo, del lado que
    pide huella. Un NIE tiene forma de campo y no puede ir en una clave."""
    huella = avisos.detalle_de_la_clave(detalle)
    assert huella != detalle
    assert len(huella) == avisos.LARGO_DE_LA_HUELLA


def test_incoherentes_por_nif_y_por_niveles():
    assert avisos.organos_incoherentes([("S2800001A", ("E1", "L2"))]) == {
        "organo_incoherente:S2800001A"
    }
    assert avisos.convocantes_incoherentes([("ESTADO / MINISTERIO / (ausente)", ("E1", "E2"))]) == {
        "convocante_incoherente:ESTADO / MINISTERIO / (ausente)"
    }


def test_los_incoherentes_de_la_corrida_anterior_por_fuente():
    anteriores = frozenset({
        "organo_incoherente:S2800001A", "convocante_incoherente:A / B / C",
        "dead_letter:boe:2026-11-01",
    })
    assert avisos.incoherentes_anteriores("boe", anteriores) == {"organo_incoherente:S2800001A"}
    assert avisos.incoherentes_anteriores("bdns", anteriores) == {
        "convocante_incoherente:A / B / C"
    }


def test_un_q_de_la_lista_de_fuera_no_es_aviso():
    fuera = organismos_fuera()
    apartado = sorted(fuera)[0]

    claves = avisos.q_sin_clasificar([_organismo(apartado), _organismo("Q2826004J")], fuera)

    assert claves == {"q_sin_clasificar:Q2826004J"}


def test_dead_letter_solo_de_las_filas_muertas():
    filas = [
        _fila("2026-11-01", "dead_letter", "KeyError: x"),
        _fila("2026-11-02", "fallido", "ConnectError: "),
        _fila("2026-11-03", "pendiente"),
    ]
    assert avisos.dead_letter("bdns", filas) == {"dead_letter:bdns:2026-11-01"}


def test_parada_repetida_pide_esta_y_las_dos_anteriores_en_el_mismo_dia():
    dia = "2026-11-10"
    assert avisos.parada_repetida("bdns", dia, [dia, dia]) == {f"parada_repetida:bdns:{dia}"}
    assert avisos.parada_repetida("bdns", dia, [dia, dia, "2026-11-01"]) == {
        f"parada_repetida:bdns:{dia}"
    }
    assert avisos.parada_repetida("bdns", dia, [dia]) == set()
    assert avisos.parada_repetida("bdns", dia, [dia, None]) == set()
    assert avisos.parada_repetida("bdns", dia, ["2026-11-09", dia]) == set()
    assert avisos.parada_repetida("bdns", None, [None, None]) == set()


def test_fallos_en_serie_desde_dos_dias_de_la_misma_clase():
    errores = ["ConnectError: ", "ConnectError: otro", "KeyError: 'x'", None]

    assert avisos.fallos_en_serie("bdns", errores) == {"fallos_en_serie:bdns:ConnectError"}
    assert avisos.fallos_en_serie("boe", ["ReadTimeout: a"]) == set()
    assert avisos.fallos_en_serie("boe", [None, None]) == set()


def test_fallos_en_serie_de_psycopg_por_la_clase_sin_el_sqlstate():
    errores = ["CheckViolation (sqlstate 23514)", "CheckViolation (sqlstate 23514)"]
    assert avisos.fallos_en_serie("bdns", errores) == {"fallos_en_serie:bdns:CheckViolation"}


def test_las_claves_de_un_paso():
    assert avisos.sin_proyectar("boe", ["2026-11-12"]) == {"sin_proyectar:boe:2026-11-12"}
    assert avisos.parada_dura("bdns", "PersonaFisicaEnL1") == "parada_dura:bdns:PersonaFisicaEnL1"
    assert avisos.paso_fallido("bdns", "entidades", "KeyError") == (
        "paso_fallido:bdns:entidades:KeyError"
    )
    assert avisos.menguada("concesiones") == "menguada:concesiones"
    assert avisos.taxonomias("BloqueoWAF") == "taxonomias:BloqueoWAF"
    assert avisos.copia("VolcadoIlegible") == "copia:VolcadoIlegible"
    assert avisos.reparacion("OperationalError") == "reparacion:OperationalError"
    assert avisos.publicacion("copia_local", "CopiaDistinta") == (
        "publicacion:copia_local:CopiaDistinta"
    )


# --- Cuáles son nuevos -----------------------------------------------------


def test_con_nuevos_marca_nuevas_sus_claves_aunque_ya_estuvieran():
    """Los fallos de la demo son nuevos cada día que se repiten (diseño T2
    §11, punto 27, y la reparación por la misma regla); los demás avisos se
    quedan como venían."""
    previos = (Aviso("reparacion:OperationalError", False), Aviso("dead_letter:bdns:2026-10-03", False))

    juntos = avisos.con_nuevos(previos, ["reparacion:OperationalError", "publicacion:volcado:X"])

    assert juntos == (
        Aviso("dead_letter:bdns:2026-10-03", False),
        Aviso("publicacion:volcado:X", True),
        Aviso("reparacion:OperationalError", True),
    )


def test_una_cuarentena_es_nueva_por_su_nueva_y_las_demas_por_la_corrida_anterior():
    """Una causa de cuarentena que estaba en los avisos de ayer sigue nueva si
    `nueva` lo dice, y una que no estaba no lo es si `nueva` es falsa: su regla
    es la de T1, no la lista de ayer."""
    compuestos = avisos.componer(
        {"cuarentena:bdns:a:b": True, "cuarentena:boe:c": False},
        ["sin_proyectar:bdns:2026-11-12", "dead_letter:boe:2026-11-01"],
        frozenset({"cuarentena:bdns:a:b", "dead_letter:boe:2026-11-01"}),
    )

    assert compuestos == (
        Aviso("cuarentena:bdns:a:b", True),
        Aviso("cuarentena:boe:c", False),
        Aviso("dead_letter:boe:2026-11-01", False),
        Aviso("sin_proyectar:bdns:2026-11-12", True),
    )


# --- El texto de aviso.txt -------------------------------------------------


def test_al_dia_sin_nada_nuevo_deja_el_aviso_vacio():
    assert avisos.texto(7, "al_dia", (Aviso("dead_letter:bdns:2026-11-01", False),)) == ""


def test_al_dia_con_algo_nuevo_avisa():
    texto = avisos.texto(7, "al_dia", (Aviso("q_sin_clasificar:Q2826004J", True),))
    assert texto == "boe-agent: corrida 7 al_dia; 1 aviso nuevo: q_sin_clasificar:Q2826004J."


def test_una_corrida_que_no_quedo_al_dia_avisa_aunque_nada_sea_nuevo():
    assert avisos.texto(8, "incompleta", (Aviso("x", False),)) == (
        "boe-agent: corrida 8 incompleta; 0 avisos nuevos."
    )
    assert avisos.texto(None, "rechazada", ()) == (
        "boe-agent: corrida sin fila rechazada; 0 avisos nuevos."
    )


def test_el_aviso_no_pasa_de_400_caracteres_y_dice_cuantos_quedan():
    nuevos = tuple(Aviso(f"sin_proyectar:bdns:2026-{m:02d}-{d:02d}", True)
                   for m in range(1, 4) for d in range(1, 29))

    texto = avisos.texto(9, "incompleta", nuevos)

    assert len(texto) <= avisos.LARGO_DEL_AVISO
    assert texto.startswith("boe-agent: corrida 9 incompleta; 84 avisos nuevos: ")
    mostradas = texto.split("nuevos: ", 1)[1].split(" y ")[0].split(", ")
    assert texto.endswith(f" y {84 - len(mostradas)} más.")
    assert mostradas == [a.clave for a in nuevos[: len(mostradas)]]


def test_el_aviso_de_una_corrida_sin_terminar_no_dice_si_tiene_fila():
    """No sabe si `registrar` llegó a confirmar: no da número de corrida ni
    dice "sin fila", y remite a la tabla."""
    texto = avisos.texto_sin_terminar("CheckViolation (sqlstate 23514)")
    assert texto.startswith("boe-agent: una corrida no terminó, acabó por CheckViolation")
    assert "sin fila" not in texto
    assert re.search(r"corrida \d", texto) is None
    assert "la tabla corrida dice si llegó a escribir su fila" in texto
    assert len(texto) <= avisos.LARGO_DEL_AVISO


def test_una_clave_que_no_cabe_remite_al_informe():
    larga = Aviso("convocante_incoherente:" + "N" * 500, True)

    texto = avisos.texto(9, "fallida", (larga,))

    assert texto == "boe-agent: corrida 9 fallida; 1 aviso nuevo; la lista está en el informe de la corrida."
