"""`despliegue/rol_tuberia.sql` (unidad T2a, diseño de T2 §2.2 y §11.11): el rol
con el que corre la tubería lee, inserta y actualiza, y no crea, altera, borra
ni escribe `migracion`.

Las dos mitades se prueban corriendo los caminos de escritura de la tubería
con una conexión del propio rol, no mirando `information_schema`: el cerrojo, la
lectura del esquema, una pasada de la cola, la proyección de su día, los cuatro
recómputos y el registro de una corrida, y después cada cosa que el rol no debe
poder hacer. El fichero que se ejecuta es el del dueño, sin tocar: la clave la
pone la fixture aparte, como `\\password` en 5433.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import httpx
import pytest
from psycopg import errors, sql

from boe_agent.comandos import cola
from boe_agent.comandos.convocantes import proyectar_convocantes
from boe_agent.comandos import proyeccion_boe
from boe_agent.comandos.proyeccion import proyectar
from boe_agent.db import cerrojo, corridas, migraciones, volcados
from boe_agent.db import cola as db_cola
from boe_agent.db.conexion import conectar
from boe_agent.db.entidades import proyectar_entidades
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO
from boe_agent.db.organos import proyectar_organos
from boe_agent.db.rutas import clasificar_rutas
from boe_agent.fuentes.bdns import es_persona_fisica
from boe_agent.red.cliente import Cliente
from tests.apoyo.base_demo import CLAVE, dsn_de_rol
from tests.apoyo.herramientas_pg import herramientas_del_contenedor
from tests.apoyo import servidor_concesiones
from tests.comandos.test_barrido import ENERO_30, FuenteFalsa
from tests.comandos.test_proyeccion import _cargar_taxonomia_instrumentos
from tests.db.test_corridas import _corrida, _fuente
from tests.comandos.test_proyeccion_boe import VENTANA as VENTANA_BOE
from tests.db.test_organos import COMPRADORES_MEDIDOS, _sembrar_contratos
from tests.db.test_volcados import _listar

pytestmark = pytest.mark.db

ROL = "boe_tuberia"
FIXTURES = Path(__file__).parents[1] / "fixtures" / "boe"
SCRIPT = Path(__file__).parents[2] / "despliegue" / "rol_tuberia.sql"


@pytest.fixture
def base(conexion_migrada, dsn_contenedor):
    """La conexión de `boe_tuberia` a una base migrada donde el dueño (el
    superusuario de la prueba) ya corrió `rol_tuberia.sql`, puso la clave,
    cargó la taxonomía de instrumentos y sembró un contrato vigente.

    Devuelve `(dueno, rol)`: las dos conexiones a la misma base."""
    dueno = conexion_migrada
    # Desde la 15 PUBLIC ya no crea en `public`: con una imagen anterior el
    # rechazo de `CREATE TABLE` no probaría nada.
    assert dueno.info.server_version >= 150000, dueno.info.server_version
    # Como en las copias de la demo (`roles_demo.sql`): PUBLIC no ejecuta ni los
    # dos cerrojos ni las funciones de `public`, así que sólo los `GRANT EXECUTE`
    # del script se los dan al rol.
    dueno.execute(
        "REVOKE EXECUTE ON FUNCTION pg_catalog.pg_try_advisory_lock(bigint),"
        " pg_catalog.pg_advisory_xact_lock(bigint) FROM PUBLIC"
    )
    dueno.execute("REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA public FROM PUBLIC")
    dueno.execute(SCRIPT.read_text(encoding="utf-8"))
    dueno.execute(sql.SQL("ALTER ROLE {} PASSWORD {}").format(sql.Identifier(ROL), sql.Literal(CLAVE)))
    _cargar_taxonomia_instrumentos(dueno)
    _sembrar_contratos(dueno, COMPRADORES_MEDIDOS)
    dueno.commit()
    rol = conectar(dsn_de_rol(dsn_contenedor, dueno.info.dbname, ROL))
    try:
        yield dueno, rol
    finally:
        rol.close()


def _fuente_con_cinco_registros(dia) -> FuenteFalsa:
    """Una fuente que sirve cinco registros de organización del fixture real,
    fechados en `dia`: los de `tests/comandos/test_barrido.registros` no traen
    lo que la proyección exige y acaban todos en cuarentena."""
    registros = [
        {**r, "fechaConcesion": dia.isoformat()}
        for r in servidor_concesiones.registros_del_dia()
        if not es_persona_fisica(r)
    ][:5]
    return FuenteFalsa({dia.isoformat(): registros})


class _BoeDeUnDia:
    """El BOE de mentira de `VENTANA_BOE`: el sumario medido de ese día y, de
    cada anuncio, el XML de `tests/fixtures/boe/anuncios/`."""

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/sumario/" in url:
            cuerpo = (FIXTURES / "sumario-20250312.json").read_bytes()
        else:
            identificador = url.rsplit("id=", 1)[-1]
            cuerpo = (FIXTURES / "anuncios" / f"{identificador}.xml").read_bytes()
        return httpx.Response(200, content=cuerpo)


def _cliente(fuente) -> Cliente:
    return Cliente(transport=httpx.MockTransport(fuente.handler), reintentos=1)


def _una_pasada_con_su_proyeccion(rol) -> None:
    dia = ENERO_30
    db_cola.encolar(rol, fuente="bdns", ventanas=[dia.isoformat()])
    rol.commit()
    with _cliente(_fuente_con_cinco_registros(dia)) as cliente:
        cola.procesar(rol, cliente, fuente="bdns", maximo=None)
    proyectar(rol, dia, dia)


def _una_pasada_del_boe_con_su_proyeccion(rol) -> None:
    db_cola.encolar(rol, fuente="boe", ventanas=[VENTANA_BOE])
    rol.commit()
    with _cliente(_BoeDeUnDia()) as cliente:
        cola.procesar(rol, cliente, fuente="boe", maximo=None)
    dia = date.fromisoformat(VENTANA_BOE)
    proyeccion_boe.proyectar(rol, dia, dia)


def test_toma_el_cerrojo_y_lee_el_estado_del_esquema(base):
    _, rol = base
    cerrojo.tomar(rol)
    assert migraciones.estado(rol, DIRECTORIO_POR_DEFECTO) == ((), (), ())


def test_una_pasada_de_la_cola_y_la_proyeccion_de_su_dia(base):
    dueno, rol = base
    _una_pasada_con_su_proyeccion(rol)

    estado = dueno.execute(
        "SELECT estado FROM cola_de_trabajo WHERE fuente = 'bdns' AND ventana = %s",
        (ENERO_30.isoformat(),),
    ).fetchall()
    vigentes = dueno.execute("SELECT count(*) FROM concesion WHERE valid_to IS NULL").fetchone()
    assert estado == [("hecho",)]
    assert vigentes == (5,)


def test_una_pasada_del_boe_y_la_proyeccion_de_su_dia(base):
    dueno, rol = base
    _una_pasada_del_boe_con_su_proyeccion(rol)

    estado = dueno.execute(
        "SELECT estado FROM cola_de_trabajo WHERE fuente = 'boe' AND ventana = %s",
        (VENTANA_BOE,),
    ).fetchall()
    documentos = dueno.execute("SELECT count(*) FROM l0_documentos").fetchone()[0]
    contratos = dueno.execute(
        "SELECT count(*) FROM contrato WHERE valid_to IS NULL"
        " AND documento_id IN (SELECT documento_id FROM l0_documentos)"
    ).fetchone()[0]
    assert estado == [("hecho",)]
    assert documentos >= 46  # los 46 anuncios del sumario medido, como mínimo
    assert contratos > 0


def test_los_cuatro_recomputos(base):
    dueno, rol = base
    _una_pasada_con_su_proyeccion(rol)

    entidades = proyectar_entidades(rol)
    rol.commit()
    convocantes = proyectar_convocantes(rol)
    rol.commit()
    rutas = clasificar_rutas(rol)
    rol.commit()
    organos = proyectar_organos(rol)
    rol.commit()

    # Cada recómputo escribió de verdad: la tabla que tiene que haber llenado
    # tiene filas, vistas desde la conexión del dueño.
    assert entidades.entidades_nuevas > 0
    assert convocantes.convocantes_nuevos > 0
    assert rutas.nuevas > 0
    assert organos.organos_nuevos > 0
    for tabla, esperadas in (
        ("entidad", entidades.entidades_nuevas),
        ("convocante", convocantes.convocantes_nuevos),
        ("ruta_convocatoria", rutas.nuevas),
        ("organo", organos.organos_nuevos),
    ):
        assert dueno.execute(f"SELECT count(*) FROM {tabla}").fetchone() == (esperadas,), tabla


def test_vuelca_la_base_entera_con_sus_privilegios(base, dsn_contenedor, id_contenedor, tmp_path):
    """La corrida hace la copia de seguridad de 5433 con este rol (diseño T2
    §2.6, paso 3): `pg_dump` lee cada tabla y cada secuencia, y el volcado
    lleva los privilegios (sus entradas `ACL`)."""
    dueno, _ = base
    _una_pasada_del_boe_con_su_proyeccion(dueno)
    dsn = dsn_de_rol(dsn_contenedor, dueno.info.dbname, ROL)
    herramientas = herramientas_del_contenedor(id_contenedor)
    destino = tmp_path / "boe-5433-20261113T030000Z.dump"

    volcado = volcados.volcar(dsn, destino, herramientas=herramientas)

    assert volcado.octetos == destino.stat().st_size > 0
    assert " ACL " in _listar(destino, dsn, herramientas)


def test_registra_una_corrida(base):
    dueno, rol = base
    nuevo = corridas.registrar(rol, _corrida(), (_fuente("bdns"), _fuente("boe")))
    assert dueno.execute("SELECT id FROM corrida").fetchall() == [(nuevo,)]


@pytest.mark.parametrize(
    "sentencia",
    [
        "CREATE TABLE x (a int)",
        "ALTER TABLE cola_de_trabajo ADD COLUMN x int",
        "DELETE FROM cola_de_trabajo",
        "TRUNCATE cola_de_trabajo",
        "INSERT INTO migracion (version, checksum) VALUES ('9999_x', 'x')",
        "UPDATE migracion SET checksum = 'x'",
    ],
)
def test_no_crea_ni_altera_ni_borra(base, sentencia):
    _, rol = base
    with pytest.raises(errors.InsufficientPrivilege):
        rol.execute(sentencia)
    rol.rollback()


def test_una_tabla_creada_despues_por_el_dueno_le_llega(base):
    dueno, rol = base
    dueno.execute("CREATE TABLE tabla_posterior (id serial, a int)")
    dueno.commit()

    rol.execute("INSERT INTO tabla_posterior (a) VALUES (7)")
    rol.commit()

    assert rol.execute("SELECT id, a FROM tabla_posterior").fetchall() == [(1, 7)]
    for sentencia in ("DELETE FROM tabla_posterior", "TRUNCATE tabla_posterior"):
        with pytest.raises(errors.InsufficientPrivilege):
            rol.execute(sentencia)
        rol.rollback()


def test_una_funcion_creada_despues_por_el_dueno_le_llega(base):
    dueno, rol = base
    # Sin esto PUBLIC ejecuta toda función nueva y el rol la vería sin el derecho
    # por defecto del script.
    dueno.execute("ALTER DEFAULT PRIVILEGES REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC")
    dueno.execute("CREATE FUNCTION funcion_posterior() RETURNS int LANGUAGE sql AS 'SELECT 7'")
    dueno.commit()

    assert rol.execute("SELECT funcion_posterior()").fetchone() == (7,)


@pytest.mark.parametrize(
    "derecho_de_mas",
    [
        "GRANT CREATE ON SCHEMA public TO PUBLIC",
        "GRANT INSERT ON migracion TO PUBLIC",
        "GRANT UPDATE ON migracion TO PUBLIC",
        "GRANT DELETE ON cola_de_trabajo TO PUBLIC",
        "GRANT TRUNCATE ON cola_de_trabajo TO PUBLIC",
    ],
)
def test_el_fichero_falla_si_el_rol_conserva_un_derecho_que_no_debe(base, derecho_de_mas):
    """La guarda final ve lo que llega por PUBLIC, que el `REVOKE` del rol no quita."""
    dueno, _ = base
    dueno.execute(derecho_de_mas)
    with pytest.raises(errors.RaiseException):
        dueno.execute(SCRIPT.read_text(encoding="utf-8"))
    dueno.rollback()


def test_el_fichero_se_puede_correr_dos_veces(base):
    dueno, _ = base
    dueno.execute(SCRIPT.read_text(encoding="utf-8"))
    dueno.commit()
