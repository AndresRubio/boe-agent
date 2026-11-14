"""`db/mermas.py`: el ancla de la merma de un día, `recorte_proyectado` de `0044`
(diseño B6 §2.2, DB6-11), y lo que una persona acepta, `merma_aceptada` (§2.3,
DB6-12). Todas necesitan Docker salvo la guarda de texto del final, que lee el
módulo."""

import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from psycopg import errors

from boe_agent.db import conteos, mermas, paginas_redactadas
from boe_agent.db.mermas import MermaAceptada, RecorteProyectado
from boe_agent.fuentes import bdns

VENTANA = "2026-09-04"
T1 = datetime(2026, 9, 4, 8, tzinfo=timezone.utc)
T2 = datetime(2026, 9, 5, 8, tzinfo=timezone.utc)


@pytest.fixture
def conn(conexion_migrada):
    return conexion_migrada


def _filas(conn) -> int:
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM recorte_proyectado")
        (cuantas,) = cur.fetchone()
    return cuantas


@pytest.mark.db
def test_una_ventana_sin_filas_no_tiene_recorte(conn):
    assert mermas.ultimo_recorte_proyectado(conn, ventana=VENTANA) is None


@pytest.mark.db
def test_devuelve_la_fila_mas_nueva_de_su_ventana(conn):
    mermas.anotar_recorte_proyectado(conn, ventana=VENTANA, recorte=RecorteProyectado(10, T1))
    mermas.anotar_recorte_proyectado(conn, ventana=VENTANA, recorte=RecorteProyectado(1, T2))
    mermas.anotar_recorte_proyectado(
        conn, ventana="2026-09-05", recorte=RecorteProyectado(7, T2)
    )
    conn.commit()

    assert mermas.ultimo_recorte_proyectado(conn, ventana=VENTANA) == RecorteProyectado(1, T2)


@pytest.mark.db
def test_el_mismo_recorte_no_se_anota_dos_veces(conn):
    assert mermas.anotar_recorte_proyectado(
        conn, ventana=VENTANA, recorte=RecorteProyectado(10, T1)
    )
    assert not mermas.anotar_recorte_proyectado(
        conn, ventana=VENTANA, recorte=RecorteProyectado(10, T1)
    )
    conn.commit()

    assert _filas(conn) == 1


@pytest.mark.db
def test_el_mismo_total_en_otro_instante_si_se_anota(conn):
    """Un recorrido nuevo con el mismo total es otra observación: el ancla dice
    cuál leyó L1."""
    mermas.anotar_recorte_proyectado(conn, ventana=VENTANA, recorte=RecorteProyectado(10, T1))
    assert mermas.anotar_recorte_proyectado(
        conn, ventana=VENTANA, recorte=RecorteProyectado(10, T2)
    )
    conn.commit()

    assert _filas(conn) == 2


@pytest.mark.db
def test_compara_solo_con_la_fila_mas_nueva(conn):
    """10, 1 y otra vez 10 en el mismo instante que la primera: la fila más
    nueva es la de 1, así que la tercera se anota."""
    mermas.anotar_recorte_proyectado(conn, ventana=VENTANA, recorte=RecorteProyectado(10, T1))
    mermas.anotar_recorte_proyectado(conn, ventana=VENTANA, recorte=RecorteProyectado(1, T2))
    assert mermas.anotar_recorte_proyectado(
        conn, ventana=VENTANA, recorte=RecorteProyectado(10, T1)
    )
    conn.commit()

    assert _filas(conn) == 3


@pytest.mark.db
def test_con_autocommit_se_rechaza(conn):
    conn.commit()
    conn.autocommit = True
    try:
        with pytest.raises(ValueError, match="autocommit"):
            mermas.anotar_recorte_proyectado(
                conn, ventana=VENTANA, recorte=RecorteProyectado(10, T1)
            )
    finally:
        conn.autocommit = False
    assert _filas(conn) == 0


@pytest.mark.db
@pytest.mark.parametrize(
    "columna, valor",
    (("ventana", "04/09/2026"), ("total_elements", -1), ("fuente", ""), ("endpoint", "")),
)
def test_los_check_rechazan_una_fila_imposible(conn, columna, valor):
    filas = {"fuente": "bdns", "endpoint": "x", "ventana": VENTANA, "total_elements": 1}
    filas[columna] = valor
    with pytest.raises(errors.CheckViolation):
        conn.execute(
            "INSERT INTO recorte_proyectado (fuente, endpoint, ventana, total_elements,"
            " observada_en) VALUES (%(fuente)s, %(endpoint)s, %(ventana)s,"
            " %(total_elements)s, now())",
            filas,
        )


@pytest.mark.db
def test_toda_restriccion_e_indice_de_las_tablas_esta_clasificado(conn):
    """El catálogo de Postgres frente a las dos listas del módulo, como hacen
    `concesiones_versionadas` y `conteos`: quien añada una restricción decide de
    qué lado cae. Las dos tablas de `0044` a la vez."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT conname FROM pg_constraint WHERE conrelid IN "
            "(to_regclass('recorte_proyectado'), to_regclass('merma_aceptada'))"
        )
        restricciones = {fila[0] for fila in cur.fetchall()}
        cur.execute(
            "SELECT c.relname FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid"
            " WHERE i.indrelid IN (to_regclass('recorte_proyectado'),"
            " to_regclass('merma_aceptada'))"
        )
        indices = {fila[0] for fila in cur.fetchall()}

    clasificadas = mermas.RESTRICCIONES_DE_ESTE_CODIGO | mermas.INDICES_QUE_NO_RESTRINGEN
    assert restricciones | indices == clasificadas
    assert not (mermas.RESTRICCIONES_DE_ESTE_CODIGO & mermas.INDICES_QUE_NO_RESTRINGEN)


def _aceptaciones(conn) -> int:
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM merma_aceptada")
        (cuantas,) = cur.fetchone()
    return cuantas


def _una_pagina_de_l0(conn, *, ventana: str = VENTANA, page_size: int = 10) -> None:
    paginas_redactadas.guardar_pagina(
        conn,
        fuente=paginas_redactadas.FUENTE_BDNS,
        endpoint=bdns.ENDPOINT_CONCESIONES,
        ventana=ventana,
        page_size=page_size,
        pagina=0,
        total_elements=2,
        registros=[],
        descartados=2,
        source_url="https://fixture/pagina",
    )


@pytest.mark.db
def test_una_ventana_sin_aceptaciones_no_tiene_ninguna(conn):
    assert mermas.ultima_merma_aceptada(conn, ventana=VENTANA) is None
    assert mermas.aceptacion_vigente(conn, ventana=VENTANA) is None


@pytest.mark.db
def test_aceptar_una_merma_deja_una_fila_con_su_total_su_instante_y_su_motivo(conn):
    mermas.aceptar_merma(conn, ventana=VENTANA, total_elements=0, motivo="lo vi en la web")
    mermas.aceptar_merma(conn, ventana="2026-09-05", total_elements=7, motivo="otro día")
    conn.commit()

    aceptada = mermas.ultima_merma_aceptada(conn, ventana=VENTANA)

    assert isinstance(aceptada, MermaAceptada)
    assert (aceptada.total_elements, aceptada.motivo) == (0, "lo vi en la web")
    assert aceptada.aceptada_en.tzinfo is not None
    assert _aceptaciones(conn) == 2


@pytest.mark.db
def test_la_aceptacion_que_manda_es_la_mas_nueva_de_su_ventana(conn):
    mermas.aceptar_merma(conn, ventana=VENTANA, total_elements=5, motivo="primera")
    conn.commit()
    mermas.aceptar_merma(conn, ventana=VENTANA, total_elements=0, motivo="segunda")
    mermas.aceptar_merma(conn, ventana="2026-09-05", total_elements=9, motivo="de otro día")
    conn.commit()

    aceptada = mermas.ultima_merma_aceptada(conn, ventana=VENTANA)

    assert (aceptada.total_elements, aceptada.motivo) == (0, "segunda")


@pytest.mark.db
def test_una_aceptacion_sobre_una_ventana_sin_l0_vale(conn):
    mermas.aceptar_merma(conn, ventana=VENTANA, total_elements=0, motivo="vacío")
    conn.commit()

    assert mermas.aceptacion_vigente(conn, ventana=VENTANA) is not None


@pytest.mark.db
def test_una_aceptacion_mas_nueva_que_la_ultima_pagina_vale(conn):
    _una_pagina_de_l0(conn)
    mermas.aceptar_merma(conn, ventana=VENTANA, total_elements=2, motivo="visto")
    conn.commit()

    vigente = mermas.aceptacion_vigente(conn, ventana=VENTANA)

    assert vigente is not None and vigente.total_elements == 2


@pytest.mark.db
def test_una_aceptacion_mas_vieja_que_la_ultima_pagina_ya_no_vale(conn):
    mermas.aceptar_merma(conn, ventana=VENTANA, total_elements=0, motivo="visto")
    conn.commit()
    _una_pagina_de_l0(conn)

    assert mermas.ultima_merma_aceptada(conn, ventana=VENTANA) is not None
    assert mermas.aceptacion_vigente(conn, ventana=VENTANA) is None


@pytest.mark.db
def test_la_pagina_de_otro_page_size_tambien_desmiente_la_aceptacion(conn):
    """La última página cuenta sea cual sea su `page_size`: no es la del recorte,
    es lo último que L0 recibió del día."""
    _una_pagina_de_l0(conn, page_size=10)
    mermas.aceptar_merma(conn, ventana=VENTANA, total_elements=2, motivo="visto")
    conn.commit()
    _una_pagina_de_l0(conn, page_size=20)

    assert mermas.aceptacion_vigente(conn, ventana=VENTANA) is None


@pytest.mark.db
def test_la_pagina_de_otra_ventana_no_desmiente_la_aceptacion(conn):
    mermas.aceptar_merma(conn, ventana=VENTANA, total_elements=0, motivo="visto")
    conn.commit()
    _una_pagina_de_l0(conn, ventana="2026-09-05")

    assert mermas.aceptacion_vigente(conn, ventana=VENTANA) is not None


def _el_libro_dice(conn, *, accion: str, total: int | None = None, error: str | None = None,
                   error_accion: str | None = None, horas: int = 1) -> None:
    """Una fila del libro de conteos de VENTANA observada `horas` horas respecto de
    ahora (positivas: después de una aceptación que acaba de escribirse)."""
    conteos.registrar_observacion(
        conn,
        ventana=VENTANA,
        accion=accion,
        total_elements=total,
        error=error,
        error_accion=error_accion,
        observado_en=datetime.now(timezone.utc) + timedelta(hours=horas),
    )
    conn.commit()


@pytest.mark.db
@pytest.mark.parametrize(
    "accion", sorted(conteos.ACCIONES_COMPLETAS), ids=sorted(conteos.ACCIONES_COMPLETAS)
)
def test_un_cero_aceptado_caduca_cuando_la_fuente_vuelve_a_dar_registros(conn, accion):
    """Diseño B6 §2.3: la persona vio un 0 en la fuente. Si después el libro trae una
    observación completa con total positivo (la sonda coincidió con el recorte, o un
    recorrido lo dejó cuadrado), la fuente ya no está vacía y el 0 no vale, aunque
    L0 no se haya movido (la sonda que coincide no escribe ninguna página)."""
    mermas.aceptar_merma(conn, ventana=VENTANA, total_elements=0, motivo="la web lo da vacío")
    conn.commit()
    assert mermas.aceptacion_vigente(conn, ventana=VENTANA) is not None

    _el_libro_dice(conn, accion=accion, total=10)

    assert mermas.ultima_merma_aceptada(conn, ventana=VENTANA) is not None
    assert mermas.aceptacion_vigente(conn, ventana=VENTANA) is None


@pytest.mark.db
def test_un_cero_aceptado_sigue_valiendo_con_lo_que_no_trae_registros(conn):
    """Una sonda `vacia`, un `fallo` sin total y un `fallo` con total (el recorrido
    que siguió a la sonda no terminó) no son una observación completa del día: no
    dicen que la fuente haya vuelto a tener registros (diseño B6 §2.3)."""
    mermas.aceptar_merma(conn, ventana=VENTANA, total_elements=0, motivo="vacío")
    conn.commit()

    _el_libro_dice(conn, accion=conteos.ACCION_VACIA, error="VentanaVacia: 0", horas=1)
    _el_libro_dice(conn, accion=conteos.ACCION_FALLO, error="VentanaVacia: 0", horas=2)
    _el_libro_dice(
        conn, accion=conteos.ACCION_FALLO, total=10, error_accion="Timeout: x", horas=3
    )

    assert mermas.aceptacion_vigente(conn, ventana=VENTANA) is not None


@pytest.mark.db
def test_una_observacion_completa_anterior_a_la_aceptacion_no_la_caduca(conn):
    _el_libro_dice(conn, accion=conteos.ACCION_SIN_CAMBIOS, total=10, horas=-1)
    mermas.aceptar_merma(conn, ventana=VENTANA, total_elements=0, motivo="vacío")
    conn.commit()

    assert mermas.aceptacion_vigente(conn, ventana=VENTANA) is not None


@pytest.mark.db
def test_una_observacion_completa_de_otra_ventana_no_caduca_la_aceptacion(conn):
    mermas.aceptar_merma(conn, ventana=VENTANA, total_elements=0, motivo="vacío")
    conn.commit()
    conteos.registrar_observacion(
        conn,
        ventana="2026-09-05",
        accion=conteos.ACCION_SIN_CAMBIOS,
        total_elements=10,
        observado_en=datetime.now(timezone.utc) + timedelta(hours=1),
    )
    conn.commit()

    assert mermas.aceptacion_vigente(conn, ventana=VENTANA) is not None


@pytest.mark.db
def test_una_aceptacion_de_un_total_positivo_no_caduca_por_el_libro(conn):
    """Sólo el 0 caduca así: la aceptación del total del recorte se gasta en la
    proyección que la aplica, y una observación posterior del mismo total es
    justo lo que la persona vio."""
    mermas.aceptar_merma(conn, ventana=VENTANA, total_elements=4, motivo="visto")
    conn.commit()

    _el_libro_dice(conn, accion=conteos.ACCION_SIN_CAMBIOS, total=4)

    assert mermas.aceptacion_vigente(conn, ventana=VENTANA) is not None


@pytest.mark.db
def test_aceptar_con_autocommit_se_rechaza(conn):
    conn.commit()
    conn.autocommit = True
    try:
        with pytest.raises(ValueError, match="autocommit"):
            mermas.aceptar_merma(conn, ventana=VENTANA, total_elements=0, motivo="visto")
    finally:
        conn.autocommit = False
    assert _aceptaciones(conn) == 0


@pytest.mark.db
@pytest.mark.parametrize(
    "columna, valor",
    (
        ("ventana", "04/09/2026"),
        ("total_elements", -1),
        ("fuente", ""),
        ("endpoint", ""),
        ("motivo", "   "),
    ),
)
def test_los_check_de_la_aceptacion_rechazan_una_fila_imposible(conn, columna, valor):
    filas = {
        "fuente": "bdns", "endpoint": "x", "ventana": VENTANA, "total_elements": 1,
        "motivo": "visto",
    }
    filas[columna] = valor
    with pytest.raises(errors.CheckViolation):
        conn.execute(
            "INSERT INTO merma_aceptada (fuente, endpoint, ventana, total_elements,"
            " motivo) VALUES (%(fuente)s, %(endpoint)s, %(ventana)s,"
            " %(total_elements)s, %(motivo)s)",
            filas,
        )


def test_el_modulo_solo_inserta_y_lee():
    """`recorte_proyectado` y `merma_aceptada` son de sólo inserciones: el ancla y
    la aceptación son la fila más nueva, y una vieja no se corrige ni se borra. Busca las dos palabras en todo el
    fichero, comentarios incluidos, como `tests/guardas/test_corridas_solo_insertan.py`."""
    texto = Path(mermas.__file__).read_text(encoding="utf-8")
    assert re.findall(r"\b(UPDATE|DELETE)\b", texto, re.IGNORECASE) == []
