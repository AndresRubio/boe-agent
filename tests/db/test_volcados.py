"""`db/volcados.py`: volcar con `pg_dump`, leerlo entero y rotar las copias.

Diseño T2 §2.5, §1.4 y §1.5. Las herramientas corren dentro del contenedor de la
sesión (`tests/apoyo/herramientas_pg.py`), las de la versión 16 de la imagen.
"""

import hashlib
import subprocess
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from boe_agent.db import volcados
from boe_agent.db.conexion import conectar
from boe_agent.db.volcados import Herramientas, VolcadoIlegible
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
