"""`db/volcados.py`: volcar con `pg_dump`, leerlo entero y rotar las copias; restaurar al
lado, comparar la copia, cambiar de base y reparar un cambio a medias.

Diseño T2 §2.5, §1.4, §1.5 y §11 punto 31. Las herramientas corren dentro del contenedor de la
sesión (`tests/apoyo/herramientas_pg.py`), las de la versión 16 de la imagen.
"""

import hashlib
import subprocess
import uuid
from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from boe_agent.db import cerrojo, cifras_guardadas, volcados
from boe_agent.db.conexion import conectar
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO
from boe_agent.db.volcados import Herramientas, VolcadoIlegible
from boe_agent.dominio.errores import CorridaEnCurso
from boe_agent.pregunta import esquema
from tests.apoyo.base_demo import ROLES_SQL
from tests.apoyo.conexiones import dsn_de_la_base
from tests.apoyo.herramientas_pg import herramientas_del_contenedor

pytestmark = pytest.mark.db

#: Filas de la tabla de prueba: las bastantes para que los datos pesen más que el índice del volcado.
FILAS = 20_000


@pytest.fixture
def herramientas(id_contenedor: str) -> Herramientas:
    return herramientas_del_contenedor(id_contenedor)


@pytest.fixture
def dsn_base(conexion_migrada, dsn_contenedor: str) -> str:
    """El DSN de la base de la prueba, migrada y con una tabla de `FILAS` filas y otra, aparte."""
    conexion_migrada.execute("CREATE TABLE prueba_volcado (id int PRIMARY KEY, texto text)")
    conexion_migrada.execute(
        "INSERT INTO prueba_volcado SELECT n, md5(n::text) FROM generate_series(1, %s) AS n",
        (FILAS,),
    )
    conexion_migrada.execute("CREATE TABLE prueba_excluida (id int PRIMARY KEY)")
    conexion_migrada.execute("INSERT INTO prueba_excluida VALUES (1), (2)")
    conexion_migrada.commit()
    return dsn_de_la_base(dsn_contenedor, conexion_migrada.info.dbname)


def _con_clave(dsn: str, clave: str) -> str:
    partes = conninfo_to_dict(dsn)
    partes["password"] = clave
    return make_conninfo("", **partes)


def _correr_en_el_contenedor(
    programa: list[str], fichero: Path | None, dsn: str, herramientas: Herramientas
) -> subprocess.CompletedProcess[bytes]:
    """Corre `programa` con las herramientas del contenedor, `fichero` por la entrada."""
    entorno = volcados.entorno(dsn, herramientas)
    if fichero is None:
        return subprocess.run([*herramientas.prefijo, *programa], env=entorno, capture_output=True)
    with fichero.open("rb") as entrada:
        return subprocess.run(
            [*herramientas.prefijo, *programa], env=entorno, stdin=entrada, capture_output=True
        )


def _restaurar(
    fichero: Path, dsn: str, herramientas: Herramientas
) -> subprocess.CompletedProcess[bytes]:
    """`pg_restore --exit-on-error` de `fichero` en la base de `dsn`, como lo hacen las copias."""
    base = conninfo_to_dict(dsn)["dbname"]
    return _correr_en_el_contenedor(
        ["pg_restore", "--exit-on-error", "-d", str(base)], fichero, dsn, herramientas
    )


def _listar(fichero: Path, dsn: str, herramientas: Herramientas) -> str:
    hecho = _correr_en_el_contenedor(["pg_restore", "--list"], fichero, dsn, herramientas)
    assert hecho.returncode == 0, hecho.stderr
    return hecho.stdout.decode()


def _direccion_en_su_red(id_contenedor: str) -> str:
    """La dirección del contenedor en su red, la que no es `127.0.0.1`."""
    hecho = subprocess.run(
        ["docker", "exec", id_contenedor, "hostname", "-i"], capture_output=True, text=True, check=True
    )
    return hecho.stdout.split()[0]


def _base_nueva(dsn_contenedor: str) -> Iterator[str]:
    """Crea una base vacía y devuelve su nombre; la borra al acabar."""
    nombre = f"restaurada_{uuid.uuid4().hex}"
    admin = conectar(dsn_contenedor)
    admin.autocommit = True
    try:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(nombre)))
        yield nombre
    finally:
        admin.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(nombre)))
        admin.close()


@pytest.fixture
def base_destino(dsn_contenedor: str) -> Iterator[str]:
    yield from _base_nueva(dsn_contenedor)


@pytest.fixture
def otra_base_destino(dsn_contenedor: str) -> Iterator[str]:
    yield from _base_nueva(dsn_contenedor)


def test_volcar_deja_un_volcado_que_se_lee_entero(dsn_base, herramientas, tmp_path):
    destino = tmp_path / "boe-5433-20261113T030000Z.dump"

    volcado = volcados.volcar(dsn_base, destino, herramientas=herramientas)

    contenido = destino.read_bytes()
    assert volcado.ruta == destino
    assert volcado.octetos == len(contenido) > 0
    assert volcado.sha256 == hashlib.sha256(contenido).hexdigest()
    assert list(tmp_path.iterdir()) == [destino]  # ningún .parcial
    volcados.comprobar(destino, herramientas=herramientas)


def test_un_volcado_cortado_no_pasa_la_lectura_entera(dsn_base, herramientas, tmp_path):
    entero = tmp_path / "entero.dump"
    volcados.volcar(dsn_base, entero, herramientas=herramientas)
    contenido = entero.read_bytes()
    cortado = tmp_path / "cortado.dump"
    cortado.write_bytes(contenido[: len(contenido) * 9 // 10])

    with pytest.raises(VolcadoIlegible) as error:
        volcados.comprobar(cortado, herramientas=herramientas)

    assert "pg_restore" in str(error.value)


def test_sin_privilegios_restaura_donde_falta_el_rol(
    dsn_base, dsn_contenedor, herramientas, tmp_path, conexion_migrada, base_destino, otra_base_destino
):
    rol = f"rol_volcado_{uuid.uuid4().hex[:8]}"
    conexion_migrada.autocommit = True
    conexion_migrada.execute(sql.SQL("CREATE ROLE {}").format(sql.Identifier(rol)))
    try:
        conexion_migrada.execute(
            sql.SQL("GRANT SELECT ON prueba_volcado TO {}").format(sql.Identifier(rol))
        )
        sin = tmp_path / "sin.dump"
        con = tmp_path / "con.dump"
        volcados.volcar(dsn_base, sin, sin_privilegios=True, herramientas=herramientas)
        volcados.volcar(dsn_base, con, herramientas=herramientas)
    finally:
        conexion_migrada.execute(
            sql.SQL("REVOKE ALL ON prueba_volcado FROM {}").format(sql.Identifier(rol))
        )
        conexion_migrada.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(rol)))

    sin_rol = _restaurar(sin, dsn_de_la_base(dsn_contenedor, base_destino), herramientas)
    con_rol = _restaurar(con, dsn_de_la_base(dsn_contenedor, otra_base_destino), herramientas)

    assert sin_rol.returncode == 0, sin_rol.stderr
    assert con_rol.returncode != 0
    assert rol in con_rol.stderr.decode()


def test_excluir_deja_fuera_la_tabla(dsn_base, herramientas, tmp_path):
    destino = tmp_path / "boe-5433-20261113T030000Z.dump"

    volcados.volcar(dsn_base, destino, excluir=("prueba_excluida",), herramientas=herramientas)

    indice = _listar(destino, dsn_base, herramientas)
    assert "prueba_volcado" in indice
    assert "prueba_excluida" not in indice


def _copias(directorio: Path, instantes: list[str]) -> list[Path]:
    rutas = [directorio / f"boe-5433-{instante}.dump" for instante in instantes]
    for ruta in rutas:
        ruta.write_bytes(b"x")
    return rutas


INSTANTES = [f"202611{dia:02d}T030000Z" for dia in range(1, 10)]


def test_direccion_tcp_lee_el_host_y_el_puerto():
    assert volcados.direccion_tcp("postgresql://nadie@127.0.0.1:5434/postgres") == ("127.0.0.1", 5434)
    assert volcados.direccion_tcp("host=copia.local dbname=postgres") == ("copia.local", 5432)


def test_direccion_tcp_sin_host_o_con_un_socket_no_da_direccion():
    """Sin host TCP no hay sonda: quien llama trata cualquier fallo al conectar como un fallo."""
    assert volcados.direccion_tcp("dbname=boe") is None
    assert volcados.direccion_tcp("host=/var/run/postgresql dbname=boe") is None


def test_rotar_conserva_siete_y_no_cuenta_los_parciales(tmp_path):
    copias = _copias(tmp_path, INSTANTES)
    parcial = tmp_path / "boe-5433-20261110T030000Z.dump.parcial"
    parcial.write_bytes(b"x")

    borradas = volcados.rotar(tmp_path)

    assert borradas == tuple(copias[:2])
    assert sorted(tmp_path.iterdir()) == sorted([*copias[2:], parcial])


def test_rotar_no_toca_una_copia_con_nombre_a_mano(tmp_path):
    copias = _copias(tmp_path, INSTANTES)
    a_mano = tmp_path / "boe-5433-antes-de-x.dump"
    a_mano.write_bytes(b"x")

    borradas = volcados.rotar(tmp_path)

    assert borradas == tuple(copias[:2])
    assert a_mano.exists()
    assert len(list(tmp_path.glob("*.dump"))) == 8  # las siete últimas y la de a mano


def test_rotar_con_menos_copias_de_las_que_conserva_no_borra_nada(tmp_path):
    copias = _copias(tmp_path, INSTANTES)

    assert volcados.rotar(tmp_path, conservar=12) == ()
    assert sorted(tmp_path.iterdir()) == copias


def test_rotar_rechaza_conservar_menos_de_una(tmp_path):
    copias = _copias(tmp_path, INSTANTES)

    with pytest.raises(ValueError):
        volcados.rotar(tmp_path, conservar=0)

    assert sorted(tmp_path.iterdir()) == copias


def test_rotar_con_nueva_no_la_borra_aunque_su_nombre_ordene_primero(tmp_path):
    """El nombre lleva el reloj de 5433: si va atrasado, la copia recién escrita ordena la
    primera. `nueva` cuenta entre las que se conservan y nunca se borra."""
    nueva = tmp_path / "boe-5433-20200101T000000Z.dump"
    nueva.write_bytes(b"x")
    otras = _copias(tmp_path, INSTANTES[:8])

    borradas = volcados.rotar(tmp_path, conservar=7, nueva=nueva)

    assert borradas == tuple(otras[:2])
    assert sorted(tmp_path.iterdir()) == sorted([nueva, *otras[2:]])
    assert len(list(tmp_path.glob("*.dump"))) == 7


def test_borrar_parciales_quita_los_de_las_copias_y_nada_mas(tmp_path):
    copias = _copias(tmp_path, INSTANTES[:2])
    parciales = [
        tmp_path / f"boe-5433-{INSTANTES[3]}.dump.parcial",
        tmp_path / f"boe-5433-{INSTANTES[4]}.dump.parcial",
    ]
    a_mano = tmp_path / "boe-5433-antes-de-x.dump.parcial"
    ajeno = tmp_path / "notas.txt"
    for ruta in [*parciales, a_mano, ajeno]:
        ruta.write_bytes(b"x")

    borrados = volcados.borrar_parciales(tmp_path)

    assert sorted(borrados) == sorted(parciales)
    assert sorted(tmp_path.iterdir()) == sorted([*copias, a_mano, ajeno])


def test_un_volcado_que_falla_borra_su_parcial_y_no_rota(
    dsn_base, herramientas, id_contenedor, tmp_path
):
    antigua = tmp_path / "boe-5433-20261101T030000Z.dump"
    antigua.write_bytes(b"copia anterior")
    ajena = tmp_path / "notas.txt"
    ajena.write_bytes(b"ajena")
    clave = "clave-equivocada-8472"
    dsn_malo = _con_clave(dsn_base, clave)
    # Desde 127.0.0.1 el servidor de la imagen da por buena cualquier clave (`trust`): la
    # prueba entra por la dirección del contenedor en su red, que sí la pide.
    host = _direccion_en_su_red(id_contenedor)
    del_contenedor = herramientas
    por_su_red = Herramientas(
        prefijo=herramientas.prefijo,
        traducir_dsn=lambda dsn: make_conninfo(del_contenedor.traducir_dsn(dsn), host=host),
    )

    with pytest.raises(VolcadoIlegible) as error:
        volcados.volcar(dsn_malo, tmp_path / "boe-5433-20261113T030000Z.dump", herramientas=por_su_red)

    assert str(error.value).startswith("pg_dump terminó con el código 1")
    assert "password authentication failed" in str(error.value)
    assert clave not in str(error.value)
    assert dsn_malo not in str(error.value)
    assert sorted(tmp_path.iterdir()) == [antigua, ajena]
    assert antigua.read_bytes() == b"copia anterior"
    assert ajena.read_bytes() == b"ajena"


def test_un_parcial_viejo_no_cuenta_ni_estorba(dsn_base, herramientas, tmp_path):
    parcial = tmp_path / "boe-5433-20261113T030000Z.dump.parcial"
    parcial.write_bytes(b"resto de una corrida muerta" * 1000)
    copias = _copias(tmp_path, INSTANTES[:7])

    assert volcados.rotar(tmp_path) == ()  # siete copias y el parcial: no sobra ninguna

    destino = tmp_path / "boe-5433-20261113T030000Z.dump"
    volcado = volcados.volcar(dsn_base, destino, herramientas=herramientas)

    assert not parcial.exists()
    assert volcado.octetos == destino.stat().st_size
    volcados.comprobar(destino, herramientas=herramientas)
    assert all(copia.exists() for copia in copias)


def test_la_clave_no_va_en_los_argumentos(dsn_base, herramientas, tmp_path, monkeypatch):
    clave = conninfo_to_dict(dsn_base)["password"]
    lanzados: list[list[str]] = []
    real = subprocess.Popen

    def espia(orden, *args, **kwargs):
        lanzados.append(list(orden))
        return real(orden, *args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", espia)

    volcados.volcar(dsn_base, tmp_path / "boe-5433-20261113T030000Z.dump", herramientas=herramientas)

    assert {orden[len(herramientas.prefijo)] for orden in lanzados} == {"pg_dump", "pg_restore"}
    assert all(clave not in elemento and dsn_base not in elemento for orden in lanzados for elemento in orden)


def _herramientas_que_escriben(linea: str, codigo: int) -> Herramientas:
    """Unas herramientas de mentira: un `sh` que escribe `linea` por su salida de error y sale con `codigo`."""
    return Herramientas(prefijo=("sh", "-c", f'echo "{linea}" >&2; exit {codigo}', "sh"))


def test_un_mensaje_de_fallo_lleva_programa_codigo_y_la_ultima_linea(tmp_path):
    herramientas = _herramientas_que_escriben("la base no existe", 3)

    with pytest.raises(VolcadoIlegible) as error:
        volcados.volcar(
            "postgresql://u:secreto-1234@h:1/d", tmp_path / "x.dump", herramientas=herramientas
        )

    assert str(error.value) == "pg_dump terminó con el código 3: la base no existe"


def test_un_mensaje_de_fallo_calla_la_linea_que_trae_la_clave_o_el_dsn(tmp_path):
    dsn = "postgresql://u:secreto-1234@h:1/d"
    for linea in ("fallo con secreto-1234 dentro", f"no conecta {dsn}"):
        herramientas = _herramientas_que_escriben(linea, 3)

        with pytest.raises(VolcadoIlegible) as error:
            volcados.volcar(dsn, tmp_path / "x.dump", herramientas=herramientas)

        assert str(error.value) == "pg_dump terminó con el código 3"


def test_un_fallo_del_disco_tras_escribir_borra_el_parcial_y_avisa_sin_el_camino(
    dsn_base, herramientas, tmp_path
):
    """El `os.replace` final falla porque `destino` es un directorio: el `.parcial` ya está escrito."""
    destino = tmp_path / "boe-5433-20261113T030000Z.dump"
    destino.mkdir()

    with pytest.raises(VolcadoIlegible) as error:
        volcados.volcar(dsn_base, destino, herramientas=herramientas)

    assert "IsADirectoryError" in str(error.value)
    assert str(tmp_path) not in str(error.value)
    assert list(tmp_path.iterdir()) == [destino]


def test_un_directorio_que_falta_avisa_sin_el_camino(dsn_base, herramientas, tmp_path):
    destino = tmp_path / "no-existe" / "boe-5433-20261113T030000Z.dump"

    with pytest.raises(VolcadoIlegible) as error:
        volcados.volcar(dsn_base, destino, herramientas=herramientas)

    assert "FileNotFoundError" in str(error.value)
    assert str(tmp_path) not in str(error.value)


def test_un_volcado_que_no_pasa_la_lectura_no_sustituye_al_publicado(tmp_path):
    """`pg_dump` de mentira escribe basura y el `pg_restore` de mentira la rechaza."""
    guion = 'if [ "$1" = pg_dump ]; then echo basura; else cat > /dev/null; exit 1; fi'
    herramientas = Herramientas(prefijo=("sh", "-c", guion, "sh"))
    destino = tmp_path / "boe-5433-20261113T030000Z.dump"
    destino.write_bytes(b"publicado antes")

    with pytest.raises(VolcadoIlegible) as error:
        volcados.volcar("postgresql://u:p@h:1/d", destino, herramientas=herramientas)

    assert str(error.value).startswith("pg_restore terminó con el código 1")
    assert destino.read_bytes() == b"publicado antes"
    assert list(tmp_path.iterdir()) == [destino]


def test_el_entorno_del_hijo_lleva_la_conexion_y_no_hereda_una_clave_ajena(monkeypatch):
    monkeypatch.setenv("PGPASSWORD", "heredada")
    monkeypatch.setenv("PGUSER", "heredado")

    con_clave = volcados.entorno("postgresql://yo:mi-clave@servidor:6543/mi_base")
    sin_clave = volcados.entorno("host=servidor port=6543 dbname=mi_base")

    assert {k: con_clave[k] for k in ("PGHOST", "PGPORT", "PGUSER", "PGPASSWORD", "PGDATABASE")} == {
        "PGHOST": "servidor",
        "PGPORT": "6543",
        "PGUSER": "yo",
        "PGPASSWORD": "mi-clave",
        "PGDATABASE": "mi_base",
    }
    assert "PGPASSWORD" not in sin_clave
    assert "PGUSER" not in sin_clave


# ---------------------------------------------------------------------------
# Un fallo al lanzar: el programa que no llegó a correr, sin el camino.


def test_comprobar_un_fichero_que_falta_nombra_el_programa_sin_el_camino(herramientas, tmp_path):
    falta = tmp_path / "no-existe.dump"

    with pytest.raises(VolcadoIlegible) as error:
        volcados.comprobar(falta, herramientas=herramientas)

    assert str(error.value).startswith("pg_restore no llegó a correr")
    assert "FileNotFoundError" in str(error.value)
    assert str(tmp_path) not in str(error.value)


def test_volcar_sin_la_herramienta_nombra_el_programa(tmp_path):
    sin_herramienta = Herramientas(prefijo=(str(tmp_path / "no-hay-docker"),))

    with pytest.raises(VolcadoIlegible) as error:
        volcados.volcar("postgresql://u:secreto-1234@h:1/d", tmp_path / "x.dump", herramientas=sin_herramienta)

    assert str(error.value).startswith("pg_dump no llegó a correr")
    assert "FileNotFoundError" in str(error.value)
    assert str(tmp_path) not in str(error.value)
    assert "secreto-1234" not in str(error.value)
    assert list(tmp_path.iterdir()) == []  # ni el .parcial


# ---------------------------------------------------------------------------
# Restaurar al lado, comparar la copia, cambiar de base y reparar un cambio a medias.
#
# Cada prueba usa un nombre de base propio, `copia_<hex>`, en el clúster de la sesión:
# la base servida es `<base>`, la restaurada `<base>_nueva` y la que se aparta `<base>_vieja`.
# El origen es una copia migrada de la plantilla de la sesión con una fila en cada tabla
# que `CUENTAS_DE_LA_COPIA` cuenta; la base servida tiene otras filas en `cola_de_trabajo`,
# y por esas filas se sabe cuál de las dos sirve `<base>`.

#: Las filas de `cola_de_trabajo` del origen y las de la base que se servía antes.
NUEVAS = [("bdns", "2025-01-01"), ("bdns", "2025-01-02"), ("bdns", "2025-01-03")]
VIEJAS = [("boe", "2024-12-31")]

#: Una fila (o las de `NUEVAS`) en cada tabla que la copia cuenta.
SIEMBRA_DEL_ORIGEN = (
    """INSERT INTO concesion (id, cod_concesion, fecha_concesion, fecha_alta, nif_beneficiario,
           beneficiario_raw, id_persona, importe, ayuda_equivalente, ayuda_supera_importe,
           instrumento, instrumento_raw, id_convocatoria, numero_convocatoria, convocatoria,
           nivel1, nivel2, nivel3, tiene_proyecto, content_hash, fila_hash, source_url,
           parser_version)
       VALUES (900000, 'V900000', '2025-01-15', '2025-01-16', 'Q2866001G', 'ENTIDAD BENEFICIARIA',
           5543201, 100.00, 100.00, false, 1, 'SUBVENCION', 1, 'NC1', 'CONVOCATORIA', 'ESTADO',
           'MINISTERIO DE X', 'DIRECCION GENERAL DE Y', false, repeat('a', 64), repeat('a', 64),
           'https://fixture/volcados', 'test-volcados')""",
    """INSERT INTO contrato (documento_id, adjudicatario_raw, nif_adjudicatario,
           importe_adjudicacion, nif_organo, organo_raw, nuts_organo, departamento_codigo,
           departamento_raw, fila_hash, source_url, parser_version)
       VALUES ('BOE-B-2025-9000', 'Suministros de Prueba, S.A.', 'A08435356', 1000.00,
           'Q2826000H', 'ORGANO DE PRUEBA', 'ES300', 'E05108', 'MINISTERIO DE PRUEBA',
           repeat('b', 64), 'https://fixture/volcados', 'test-volcados')""",
    """INSERT INTO entidad (id_persona, nombre_preferido, nombre_preferido_fuente)
       VALUES (5543201, 'ENTIDAD BENEFICIARIA', 'bdns')""",
    """INSERT INTO entidad_nombre (entidad_clave, nombre_raw, fuente, veces)
       VALUES ('idp:5543201', 'ENTIDAD BENEFICIARIA', 'bdns', 1)""",
    """INSERT INTO organo (nif_organo, departamento_codigo, dominio_politica, contratos_vigentes,
           importe_adjudicacion_vigente, grafias)
       VALUES ('Q2826000H', NULL, 0, 0, 0, 1)""",
    """INSERT INTO convocante (nivel1, nivel2, nivel3, concesiones_vigentes,
           ayuda_equivalente_vigente, grafias)
       VALUES ('estado', 'ministerio de x', NULL, 0, 0, 1)""",
    "INSERT INTO cola_de_trabajo (fuente, ventana) VALUES "
    + ", ".join(f"('{fuente}', '{ventana}')" for fuente, ventana in NUEVAS),
    """INSERT INTO corrida (maquina, imagen, empezada_en, hoy, semanal, resultado, avisos, cuentas)
       VALUES ('mac', 'imagen-de-prueba', now(), current_date, false, 'al_dia', '{}', '{}')""",
)

#: Cómo quitar a la copia una unidad de cada cuenta: una fila menos, o una vigente menos.
UNA_DE_MENOS = {
    "concesiones vigentes": ("UPDATE concesion SET valid_to = now()",),
    "contratos vigentes": ("UPDATE contrato SET valid_to = now()",),
    "entidad": ("DELETE FROM entidad_nombre", "DELETE FROM entidad"),
    "organo": ("DELETE FROM organo",),
    "convocante": ("DELETE FROM convocante",),
    "cola_de_trabajo": ("DELETE FROM cola_de_trabajo WHERE ventana = '2025-01-03'",),
    "corrida": ("DELETE FROM corrida",),
}


def _nueva(base: str) -> str:
    return f"{base}_nueva"


def _vieja(base: str) -> str:
    return f"{base}_vieja"


def _administrar(dsn_contenedor: str, *ordenes: sql.Composed) -> None:
    """Corre `ordenes` fuera de toda transacción, desde la base del contenedor."""
    admin = conectar(dsn_contenedor)
    admin.autocommit = True
    try:
        for orden in ordenes:
            admin.execute(orden)
    finally:
        admin.close()


def _crear(dsn_contenedor: str, nombre: str, plantilla: str) -> None:
    _administrar(
        dsn_contenedor,
        sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(sql.Identifier(nombre), sql.Identifier(plantilla)),
    )


def _borrar(dsn_contenedor: str, *nombres: str) -> None:
    _administrar(
        dsn_contenedor,
        *(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(n)) for n in nombres),
    )


def _renombrar(dsn_contenedor: str, de: str, a: str) -> None:
    _administrar(
        dsn_contenedor,
        sql.SQL("ALTER DATABASE {} RENAME TO {}").format(sql.Identifier(de), sql.Identifier(a)),
    )


def _cerrar_conexiones(dsn_contenedor: str, nombre: str) -> None:
    """Deja `nombre` como la deja un cambio que se paró: sin aceptar conexiones."""
    _administrar(
        dsn_contenedor,
        sql.SQL("ALTER DATABASE {} ALLOW_CONNECTIONS false").format(sql.Identifier(nombre)),
    )


def _en_la_base(dsn_contenedor: str, nombre: str, *ordenes: str) -> None:
    """Corre `ordenes` en la base `nombre` en una transacción y la confirma."""
    conn = conectar(dsn_de_la_base(dsn_contenedor, nombre))
    try:
        for orden in ordenes:
            conn.execute(orden)
        conn.commit()
    finally:
        conn.close()


def _bases(dsn_contenedor: str, base: str) -> dict[str, bool]:
    """Cuáles de `<base>`, `<base>_nueva` y `<base>_vieja` existen, y si aceptan conexiones."""
    admin = conectar(dsn_contenedor)
    try:
        filas = admin.execute(
            "SELECT datname, datallowconn FROM pg_database WHERE datname = ANY(%s)",
            ([base, _nueva(base), _vieja(base)],),
        ).fetchall()
    finally:
        admin.close()
    return dict(filas)


def _filas_aunque_no_acepte(dsn_contenedor: str, nombre: str) -> list[tuple[str, str]]:
    """Las filas de `_filas` de una base que quizá no acepta conexiones: antes se las abre."""
    _administrar(
        dsn_contenedor,
        sql.SQL("ALTER DATABASE {} ALLOW_CONNECTIONS true").format(sql.Identifier(nombre)),
    )
    return _filas(dsn_contenedor, nombre)


def _filas(dsn_contenedor: str, nombre: str) -> list[tuple[str, str]]:
    """Las filas de `cola_de_trabajo` de la base `nombre`: dicen cuál de las dos es."""
    conn = conectar(dsn_de_la_base(dsn_contenedor, nombre))
    try:
        return conn.execute("SELECT fuente, ventana FROM cola_de_trabajo ORDER BY 1, 2").fetchall()
    finally:
        conn.close()


@pytest.fixture
def origen(dsn_contenedor: str, plantilla_migrada: str) -> Iterator[str]:
    """Una base migrada con una fila en cada tabla contada, sin nadie conectado."""
    nombre = f"origen_{uuid.uuid4().hex[:12]}"
    _crear(dsn_contenedor, nombre, plantilla_migrada)
    try:
        _en_la_base(dsn_contenedor, nombre, *SIEMBRA_DEL_ORIGEN)
        yield nombre
    finally:
        _borrar(dsn_contenedor, nombre)


@pytest.fixture
def base(dsn_contenedor: str) -> Iterator[str]:
    """El nombre de la base servida de la prueba; al acabar borra ella, su `_nueva` y su `_vieja`."""
    nombre = f"copia_{uuid.uuid4().hex[:12]}"
    try:
        yield nombre
    finally:
        _borrar(dsn_contenedor, nombre, _nueva(nombre), _vieja(nombre))


def _servir_la_vieja(dsn_contenedor: str, plantilla: str, nombre: str) -> None:
    """Crea `nombre` migrada con las filas `VIEJAS`: la base que se servía."""
    _crear(dsn_contenedor, nombre, plantilla)
    _en_la_base(
        dsn_contenedor, nombre,
        "INSERT INTO cola_de_trabajo (fuente, ventana) VALUES "
        + ", ".join(f"('{fuente}', '{ventana}')" for fuente, ventana in VIEJAS),
    )


@pytest.fixture
def servida(dsn_contenedor: str, plantilla_migrada: str, base: str) -> str:
    """`<base>` servida con las filas `VIEJAS`."""
    _servir_la_vieja(dsn_contenedor, plantilla_migrada, base)
    return base


@pytest.fixture
def lista(dsn_contenedor: str, servida: str, origen: str) -> str:
    """`<base>` servida y `<base>_nueva` lista para el cambio, copia del origen."""
    _crear(dsn_contenedor, _nueva(servida), origen)
    return servida


@pytest.fixture
def volcado_del_origen(dsn_contenedor, origen, herramientas, tmp_path) -> Path:
    """El volcado del origen, como el de la demo: sin `chunk` y sin privilegios."""
    destino = tmp_path / "boe_demo.dump"
    volcados.volcar(
        dsn_de_la_base(dsn_contenedor, origen), destino,
        excluir=("chunk",), sin_privilegios=True, herramientas=herramientas,
    )
    return destino


def _comprobar(dsn_contenedor: str, origen: str, nueva: str) -> None:
    conn_origen = conectar(dsn_de_la_base(dsn_contenedor, origen))
    conn_nueva = conectar(dsn_de_la_base(dsn_contenedor, nueva))
    try:
        volcados.comprobar_copia(conn_origen, conn_nueva, DIRECTORIO_POR_DEFECTO)
    finally:
        conn_origen.close()
        conn_nueva.close()


def _lee_concesion_como_las_paginas(dsn_contenedor: str, nombre: str) -> int:
    conn = conectar(dsn_de_la_base(dsn_contenedor, nombre))
    try:
        conn.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(esquema.ROL_PAGINAS)))
        fila = conn.execute("SELECT count(*) FROM public.concesion").fetchone()
        assert fila is not None
        return int(fila[0])
    finally:
        conn.close()


def test_restaurar_comprobar_y_cambiar_dejan_la_base_nueva_con_sus_roles(
    dsn_contenedor, servida, origen, volcado_del_origen, herramientas
):
    volcados.restaurar_al_lado(
        dsn_contenedor, volcado_del_origen, roles=ROLES_SQL, base=servida, herramientas=herramientas
    )
    _comprobar(dsn_contenedor, origen, _nueva(servida))
    assert volcados.cambiar(dsn_contenedor, base=servida) is True

    assert _filas(dsn_contenedor, servida) == NUEVAS
    assert _lee_concesion_como_las_paginas(dsn_contenedor, servida) == 1
    assert _bases(dsn_contenedor, servida) == {servida: True}
    assert _vaciada_y_analizada(dsn_contenedor, servida, "concesion")


def _vaciada_y_analizada(dsn_contenedor: str, nombre: str, tabla: str) -> bool:
    """Si `tabla` pasó por un `VACUUM` y un `ANALYZE` a mano (`last_vacuum`, `last_analyze`;
    los automáticos son otras columnas)."""
    conn = conectar(dsn_de_la_base(dsn_contenedor, nombre))
    try:
        fila = conn.execute(
            "SELECT last_vacuum IS NOT NULL AND last_analyze IS NOT NULL"
            " FROM pg_stat_user_tables WHERE relname = %s",
            (tabla,),
        ).fetchone()
    finally:
        conn.close()
    assert fila is not None
    return bool(fila[0])


@pytest.mark.parametrize("cuenta", sorted(UNA_DE_MENOS))
def test_una_fila_de_menos_es_copia_distinta_y_la_base_sigue(dsn_contenedor, lista, origen, cuenta):
    _en_la_base(dsn_contenedor, _nueva(lista), *UNA_DE_MENOS[cuenta])

    with pytest.raises(volcados.CopiaDistinta) as error:
        _comprobar(dsn_contenedor, origen, _nueva(lista))

    assert str(error.value).startswith(f"{cuenta}: ")
    assert _filas(dsn_contenedor, lista) == VIEJAS
    assert _bases(dsn_contenedor, lista) == {lista: True, _nueva(lista): True}


def test_las_cuentas_son_las_del_diseno():
    assert [nombre for nombre, _ in volcados.CUENTAS_DE_LA_COPIA] == [
        *UNA_DE_MENOS, "migracion",
    ]


def test_un_origen_con_otras_migraciones_es_copia_distinta(dsn_contenedor, lista, origen):
    """La copia está al día con el código y el origen no: la cuenta de `migracion` lo dice."""
    _en_la_base(
        dsn_contenedor, origen,
        "DELETE FROM migracion WHERE version = (SELECT max(version) FROM migracion)",
    )

    with pytest.raises(volcados.CopiaDistinta) as error:
        _comprobar(dsn_contenedor, origen, _nueva(lista))

    assert str(error.value).startswith("migracion: ")


def test_una_copia_con_una_migracion_pendiente_es_copia_distinta(dsn_contenedor, lista, origen):
    ultima = sorted(p.stem for p in DIRECTORIO_POR_DEFECTO.glob("*.sql"))[-1]
    _en_la_base(dsn_contenedor, _nueva(lista), f"DELETE FROM migracion WHERE version = '{ultima}'")

    with pytest.raises(volcados.CopiaDistinta) as error:
        _comprobar(dsn_contenedor, origen, _nueva(lista))

    assert "pendientes" in str(error.value)
    assert ultima in str(error.value)


def test_comprobar_copia_rechaza_una_vista_materializada_sin_llenar(
    dsn_contenedor, lista, origen
):
    # En este orden, para que el catálogo no las dé ya ordenadas.
    _en_la_base(
        dsn_contenedor, _nueva(lista),
        "REFRESH MATERIALIZED VIEW mv_metrica_solapamiento WITH NO DATA",
        "REFRESH MATERIALIZED VIEW mv_metrica_pyme WITH NO DATA",
    )

    with pytest.raises(volcados.CopiaDistinta) as error:
        _comprobar(dsn_contenedor, origen, _nueva(lista))

    assert str(error.value) == (
        "vistas materializadas sin llenar en la copia:"
        " mv_metrica_pyme, mv_metrica_solapamiento"
    )


def _sin_diferencias(conn: psycopg.Connection, vista: str) -> bool:
    """Si la vista materializada de `vista` tiene las mismas filas que ella."""
    viva = sql.Identifier(vista)
    guardada = sql.Identifier(cifras_guardadas.guardada(vista))
    consulta = sql.SQL(
        "SELECT NOT EXISTS (SELECT * FROM {0} EXCEPT ALL SELECT * FROM {1})"
        " AND NOT EXISTS (SELECT * FROM {1} EXCEPT ALL SELECT * FROM {0})"
    ).format(viva, guardada)
    fila = conn.execute(consulta).fetchone()
    assert fila is not None
    return bool(fila[0])


def test_restaurar_un_volcado_recalcula_las_vistas_materializadas(
    dsn_contenedor, origen, volcado_del_origen, herramientas, base_destino
):
    """El origen se sembró después de migrar, así que allí las `mv_` están atrasadas."""
    destino = dsn_de_la_base(dsn_contenedor, base_destino)

    hecho = _restaurar(volcado_del_origen, destino, herramientas)

    assert hecho.returncode == 0, hecho.stderr
    with conectar(dsn_de_la_base(dsn_contenedor, origen)) as conn:
        assert not _sin_diferencias(conn, "v_cobertura")
    with conectar(destino) as conn:
        for vista in cifras_guardadas.VISTAS_GUARDADAS:
            assert _sin_diferencias(conn, vista), vista


def test_comprobar_copia_no_deja_transacciones_abiertas(dsn_contenedor, lista, origen):
    conn_origen = conectar(dsn_de_la_base(dsn_contenedor, origen))
    conn_nueva = conectar(dsn_de_la_base(dsn_contenedor, _nueva(lista)))
    try:
        volcados.comprobar_copia(conn_origen, conn_nueva, DIRECTORIO_POR_DEFECTO)

        ociosa = psycopg.pq.TransactionStatus.IDLE
        assert conn_origen.info.transaction_status == ociosa
        assert conn_nueva.info.transaction_status == ociosa
    finally:
        conn_origen.close()
        conn_nueva.close()


def test_cambiar_con_el_cerrojo_tomado_no_renombra_nada(dsn_contenedor, lista):
    otra = conectar(dsn_de_la_base(dsn_contenedor, lista))
    try:
        cerrojo.tomar(otra)

        with pytest.raises(CorridaEnCurso):
            volcados.cambiar(dsn_contenedor, base=lista)

        assert _bases(dsn_contenedor, lista) == {lista: True, _nueva(lista): True}
        assert _filas(dsn_contenedor, lista) == VIEJAS
    finally:
        otra.close()


def test_cambiar_termina_las_sesiones_de_la_base(dsn_contenedor, lista):
    visitante = conectar(dsn_de_la_base(dsn_contenedor, lista))
    visitante.autocommit = True
    visitante.execute("SELECT 1")
    try:
        volcados.cambiar(dsn_contenedor, base=lista)

        assert _filas(dsn_contenedor, lista) == NUEVAS
        assert _bases(dsn_contenedor, lista) == {lista: True}
        with pytest.raises(psycopg.OperationalError):
            visitante.execute("SELECT 1")
    finally:
        visitante.close()


def test_una_sesion_abierta_en_la_base_nueva_no_frena_el_cambio(dsn_contenedor, lista):
    abierta = conectar(dsn_de_la_base(dsn_contenedor, _nueva(lista)))
    abierta.autocommit = True
    abierta.execute("SELECT 1")
    try:
        volcados.cambiar(dsn_contenedor, base=lista)

        assert _filas(dsn_contenedor, lista) == NUEVAS
        assert _bases(dsn_contenedor, lista) == {lista: True}
    finally:
        abierta.close()


def test_un_fallo_al_restaurar_deja_la_base_servida(
    dsn_contenedor, servida, volcado_del_origen, herramientas, tmp_path
):
    contenido = volcado_del_origen.read_bytes()
    cortado = tmp_path / "cortado.dump"
    cortado.write_bytes(contenido[: len(contenido) * 9 // 10])

    with pytest.raises(VolcadoIlegible) as error:
        volcados.restaurar_al_lado(
            dsn_contenedor, cortado, roles=ROLES_SQL, base=servida, herramientas=herramientas
        )

    assert str(error.value).startswith("pg_restore terminó con el código 1")
    assert _filas(dsn_contenedor, servida) == VIEJAS
    assert _bases(dsn_contenedor, servida) == {servida: True}


def test_restaurar_borra_una_nueva_que_sobro(
    dsn_contenedor, servida, origen, volcado_del_origen, herramientas, plantilla_migrada
):
    _crear(dsn_contenedor, _nueva(servida), plantilla_migrada)

    volcados.restaurar_al_lado(
        dsn_contenedor, volcado_del_origen, roles=ROLES_SQL, base=servida, herramientas=herramientas
    )

    assert _filas(dsn_contenedor, _nueva(servida)) == NUEVAS


def _segundo_renombre(base: str) -> sql.Composed:
    return sql.SQL("ALTER DATABASE {} RENAME TO {}").format(
        sql.Identifier(_nueva(base)), sql.Identifier(base)
    )


def test_un_cambio_que_falla_entre_los_dos_renombres_devuelve_la_base(
    dsn_contenedor, lista, monkeypatch
):
    real = volcados._ejecutar

    def falla_el_segundo(admin, orden):
        if orden.as_string(admin) == _segundo_renombre(lista).as_string(admin):
            raise psycopg.OperationalError("fallo inyectado en el segundo renombre")
        real(admin, orden)

    monkeypatch.setattr(volcados, "_ejecutar", falla_el_segundo)

    with pytest.raises(psycopg.OperationalError, match="fallo inyectado"):
        volcados.cambiar(dsn_contenedor, base=lista)

    assert _filas(dsn_contenedor, lista) == VIEJAS
    assert _bases(dsn_contenedor, lista) == {lista: True, _nueva(lista): True}


def _no_contesta(dsn: str) -> None:
    raise psycopg.OperationalError("fallo inyectado: la base no contesta")


def test_un_cambio_que_falla_tras_los_dos_renombres_devuelve_la_base(
    dsn_contenedor, lista, monkeypatch
):
    monkeypatch.setattr(volcados, "_contestar", _no_contesta)

    with pytest.raises(psycopg.OperationalError, match="fallo inyectado"):
        volcados.cambiar(dsn_contenedor, base=lista)

    # La que no contestó queda cerrada a las visitas hasta que la borre la próxima restauración.
    assert _bases(dsn_contenedor, lista) == {lista: True, _nueva(lista): False}
    assert _filas(dsn_contenedor, lista) == VIEJAS
    assert _filas_aunque_no_acepte(dsn_contenedor, _nueva(lista)) == NUEVAS


def test_un_fallo_al_borrar_la_vieja_no_deshace_un_cambio_ya_hecho(
    dsn_contenedor, lista, monkeypatch
):
    """El último paso de `cambiar` no vuelve el cambio un fallo: devuelve `False`, la
    nueva sirve, la vieja queda y la borra `reparar` la próxima vez."""
    real = volcados._ejecutar
    borrar_la_vieja = volcados._borrar(_vieja(lista)).as_string()

    def falla_al_borrar_la_vieja(admin, orden):
        if orden.as_string(admin) == borrar_la_vieja:
            raise psycopg.errors.ObjectInUse("fallo inyectado al borrar la vieja")
        real(admin, orden)

    monkeypatch.setattr(volcados, "_ejecutar", falla_al_borrar_la_vieja)

    assert volcados.cambiar(dsn_contenedor, base=lista) is False

    assert _filas(dsn_contenedor, lista) == NUEVAS
    assert _bases(dsn_contenedor, lista) == {lista: True, _vieja(lista): False}  # la vieja sigue cerrada
    monkeypatch.setattr(volcados, "_ejecutar", real)
    assert volcados.reparar(dsn_contenedor, base=lista) == (f"{lista} contesta: {_vieja(lista)} borrada",)
    assert _bases(dsn_contenedor, lista) == {lista: True}


def test_reparar_sobre_una_base_limpia_no_hace_nada(dsn_contenedor, servida):
    assert volcados.reparar(dsn_contenedor, base=servida) == ()
    assert _bases(dsn_contenedor, servida) == {servida: True}


def _parado_entre_los_renombres(dsn_contenedor, plantilla, origen, base):
    """`<base>_vieja` sola, sin aceptar conexiones, y `<base>_nueva` sin renombrar."""
    _servir_la_vieja(dsn_contenedor, plantilla, base)
    _cerrar_conexiones(dsn_contenedor, base)
    _renombrar(dsn_contenedor, base, _vieja(base))
    _crear(dsn_contenedor, _nueva(base), origen)
    return VIEJAS, ("vuelve a llamarse", "vuelve a aceptar conexiones")


def _parado_antes_de_borrar(dsn_contenedor, plantilla, origen, base):
    """`<base>` ya es la nueva y contesta; `<base>_vieja` sigue ahí."""
    _servir_la_vieja(dsn_contenedor, plantilla, _vieja(base))
    _cerrar_conexiones(dsn_contenedor, _vieja(base))
    _crear(dsn_contenedor, base, origen)
    return NUEVAS, ("borrada",)


def _parado_antes_del_primer_renombre(dsn_contenedor, plantilla, origen, base):
    """`<base>` sola, sin aceptar conexiones."""
    _servir_la_vieja(dsn_contenedor, plantilla, base)
    _cerrar_conexiones(dsn_contenedor, base)
    return VIEJAS, ("vuelve a aceptar conexiones",)


@pytest.mark.parametrize(
    "dejar",
    (_parado_entre_los_renombres, _parado_antes_de_borrar, _parado_antes_del_primer_renombre),
    ids=lambda dejar: dejar.__name__.removeprefix("_"),
)
def test_reparar_deshace_un_cambio_a_medias(
    dsn_contenedor, plantilla_migrada, origen, base, volcado_del_origen, herramientas, dejar
):
    filas, que = dejar(dsn_contenedor, plantilla_migrada, origen, base)

    lineas = volcados.reparar(dsn_contenedor, base=base)

    assert _filas(dsn_contenedor, base) == filas
    assert _bases(dsn_contenedor, base).get(base) is True
    assert _vieja(base) not in _bases(dsn_contenedor, base)
    assert len(lineas) == len(que)
    assert all(texto in linea for texto, linea in zip(que, lineas, strict=True))
    assert all(base in linea for linea in lineas)

    volcados.restaurar_al_lado(
        dsn_contenedor, volcado_del_origen, roles=ROLES_SQL, base=base, herramientas=herramientas
    )
    volcados.cambiar(dsn_contenedor, base=base)

    assert _filas(dsn_contenedor, base) == NUEVAS
    assert _bases(dsn_contenedor, base) == {base: True}


def test_reparar_vuelve_a_la_vieja_si_la_nueva_no_contesta(
    dsn_contenedor, plantilla_migrada, origen, base, monkeypatch
):
    _parado_antes_de_borrar(dsn_contenedor, plantilla_migrada, origen, base)
    monkeypatch.setattr(volcados, "_contestar", _no_contesta)
    visitante = conectar(dsn_de_la_base(dsn_contenedor, base))
    visitante.autocommit = True
    visitante.execute("SELECT 1")
    try:
        lineas = volcados.reparar(dsn_contenedor, base=base)

        with pytest.raises(psycopg.OperationalError):
            visitante.execute("SELECT 1")
    finally:
        visitante.close()

    assert _bases(dsn_contenedor, base) == {base: True, _nueva(base): False}
    assert _filas(dsn_contenedor, base) == VIEJAS
    assert _filas_aunque_no_acepte(dsn_contenedor, _nueva(base)) == NUEVAS
    assert len(lineas) == 1
    assert "no contestaba" in lineas[0]


def test_restaurar_repara_antes_un_cambio_a_medias(
    dsn_contenedor, plantilla_migrada, origen, base, volcado_del_origen, herramientas
):
    """Sin un `reparar` a mano: la `<base>_vieja` que sobró no frena el cambio siguiente."""
    _parado_antes_de_borrar(dsn_contenedor, plantilla_migrada, origen, base)

    volcados.restaurar_al_lado(
        dsn_contenedor, volcado_del_origen, roles=ROLES_SQL, base=base, herramientas=herramientas
    )
    volcados.cambiar(dsn_contenedor, base=base)

    assert _filas(dsn_contenedor, base) == NUEVAS
    assert _bases(dsn_contenedor, base) == {base: True}


#: Las órdenes de `cambiar` antes de sus renombres, por cómo empieza su texto.
ANTES_DE_LOS_RENOMBRES = {
    "cerrar": lambda base: f'ALTER DATABASE "{base}" ALLOW_CONNECTIONS false',
    "terminar": lambda base: "SELECT pg_terminate_backend",
    "primer_renombre": lambda base: f'ALTER DATABASE "{base}" RENAME TO "{_vieja(base)}"',
}


@pytest.mark.parametrize("paso", list(ANTES_DE_LOS_RENOMBRES))
def test_un_cambio_que_falla_antes_de_los_renombres_deja_la_base(
    dsn_contenedor, lista, monkeypatch, paso
):
    real = volcados._ejecutar
    inicio = ANTES_DE_LOS_RENOMBRES[paso](lista)

    def falla_en_el_paso(admin, orden):
        if orden.as_string(admin).startswith(inicio):
            raise psycopg.OperationalError("fallo inyectado antes de los renombres")
        real(admin, orden)

    monkeypatch.setattr(volcados, "_ejecutar", falla_en_el_paso)

    with pytest.raises(psycopg.OperationalError, match="fallo inyectado"):
        volcados.cambiar(dsn_contenedor, base=lista)

    assert _bases(dsn_contenedor, lista) == {lista: True}
    assert _filas(dsn_contenedor, lista) == VIEJAS


def test_cambiar_cierra_la_base_antes_de_renombrarla(dsn_contenedor, lista, monkeypatch):
    """Entre terminar las sesiones y el primer renombre no puede entrar ninguna nueva."""
    real = volcados._ejecutar
    primer_renombre = ANTES_DE_LOS_RENOMBRES["primer_renombre"](lista)
    rechazada: list[bool] = []

    def espia(admin, orden):
        if orden.as_string(admin) == primer_renombre:
            try:
                volcados._contestar(dsn_de_la_base(dsn_contenedor, lista))
            except psycopg.OperationalError:
                rechazada.append(True)
            else:
                rechazada.append(False)
        real(admin, orden)

    monkeypatch.setattr(volcados, "_ejecutar", espia)

    volcados.cambiar(dsn_contenedor, base=lista)

    assert rechazada == [True]
    assert _filas(dsn_contenedor, lista) == NUEVAS


def test_cambiar_abre_una_nueva_que_no_aceptaba_conexiones(dsn_contenedor, lista):
    """Una `<base>_nueva` cerrada, como la deja una vuelta a la vieja, sirve abierta tras el cambio."""
    _cerrar_conexiones(dsn_contenedor, _nueva(lista))

    volcados.cambiar(dsn_contenedor, base=lista)

    assert _bases(dsn_contenedor, lista) == {lista: True}
    assert _filas(dsn_contenedor, lista) == NUEVAS
