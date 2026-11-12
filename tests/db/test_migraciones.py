"""El ejecutor de migraciones: aplica migraciones/*.sql y lleva la cuenta.

Ver docs/superpowers/specs/storage/IMPLEMENTATION-ORDER.md.
"""

import shutil
from pathlib import Path

import psycopg
import pytest

from boe_agent.db.migraciones import (
    DIRECTORIO_POR_DEFECTO,
    EsquemaIncompleto,
    EstadoDelEsquema,
    MigracionAlterada,
    aplicar,
    estado,
    exigir_tablas,
)


def _versiones_en(conn) -> list[str]:
    with conn.cursor() as cur:
        cur.execute("SELECT version FROM migracion ORDER BY version")
        return [fila[0] for fila in cur.fetchall()]


@pytest.fixture
def directorio_con_0001(tmp_path) -> Path:
    """Directorio nuevo con una copia de la 0001_migracion.sql real dentro.

    Punto de partida común para los tests que arman su propio directorio de
    migraciones ad hoc (en vez de usar el migraciones/ real del repo).
    """
    directorio = tmp_path / "migraciones"
    directorio.mkdir()
    (directorio / "0001_migracion.sql").write_text(
        (DIRECTORIO_POR_DEFECTO / "0001_migracion.sql").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    return directorio


@pytest.mark.db
class TestAplicar:
    def test_sobre_base_virgen_crea_la_tabla_y_registra_0001(self, conexion_bd):
        # No se congela el contenido de migraciones/: otras tareas de este
        # mismo plan añaden ficheros ahí. Lo que importa es que se aplique
        # exactamente lo que hay en disco, y que 0001 esté entre ello.
        esperadas = sorted(f.stem for f in DIRECTORIO_POR_DEFECTO.glob("*.sql"))

        aplicadas = aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)

        assert aplicadas == esperadas
        assert "0001_migracion" in aplicadas
        assert _versiones_en(conexion_bd) == esperadas

    def test_segunda_llamada_no_reaplica_nada(self, conexion_bd):
        aplicadas = aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
        # Camino de éxito con trabajo que hacer: cada migración acaba en
        # commit, así que la conexión queda limpia.
        assert conexion_bd.info.transaction_status == psycopg.pq.TransactionStatus.IDLE

        aplicadas_de_nuevo = aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)

        assert aplicadas_de_nuevo == []
        # Este es el camino normal de producción: en cada re-ejecución no
        # hay nada pendiente. _aplicadas() abre una transacción de solo
        # lectura implícita y, si el bucle no aplica nada, no se llega a
        # ningún commit ni rollback. INTRANS sigue aceptando consultas, así
        # que solo IDLE prueba que aplicar() no deja la conexión
        # idle-in-transaction fijando xmin y bloqueando el vacuum.
        assert conexion_bd.info.transaction_status == psycopg.pq.TransactionStatus.IDLE
        assert _versiones_en(conexion_bd) == aplicadas

    def test_editar_una_migracion_ya_aplicada_lanza_y_no_sigue(
        self, conexion_bd, directorio_con_0001
    ):
        directorio = directorio_con_0001
        aplicar(conexion_bd, directorio)

        # Se manipula la migración ya aplicada.
        fichero_0001 = directorio / "0001_migracion.sql"
        fichero_0001.write_text(
            fichero_0001.read_text(encoding="utf-8") + "\n-- manipulado\n",
            encoding="utf-8",
        )

        # Se añade una migración nueva y legítima: tampoco debe aplicarse.
        (directorio / "0002_segunda.sql").write_text(
            "CREATE TABLE cosa_nueva (id integer PRIMARY KEY);"
        )

        with pytest.raises(MigracionAlterada, match="ya se aplicó y su fichero ha cambiado"):
            aplicar(conexion_bd, directorio)

        # No basta con que una consulta posterior funcione: idle-in-transaction
        # (INTRANS) sigue aceptando consultas, así que solo IDLE prueba que
        # aplicar() no dejó una transacción de verificación a medias.
        assert conexion_bd.info.transaction_status == psycopg.pq.TransactionStatus.IDLE
        assert _versiones_en(conexion_bd) == ["0001_migracion"]
        (existe,) = conexion_bd.execute(
            "SELECT to_regclass('cosa_nueva') IS NOT NULL"
        ).fetchone()
        assert existe is False

    def test_editar_la_0013_real_ya_aplicada_lanza(self, conexion_bd, tmp_path):
        # Lo mismo que el test anterior, pero sobre una copia del
        # `migraciones/` real y tocando la `0013`: el candado de checksum
        # también abraza a las migraciones que aún no han corrido en
        # ninguna base persistente, y es la primera aplicación la que las
        # congela. Copia y no el directorio real: el repo no se toca.
        directorio = tmp_path / "migraciones"
        shutil.copytree(DIRECTORIO_POR_DEFECTO, directorio)
        aplicadas = aplicar(conexion_bd, directorio)
        assert "0013_organos" in aplicadas

        fichero_0013 = directorio / "0013_organos.sql"
        fichero_0013.write_text(
            fichero_0013.read_text(encoding="utf-8") + "\n-- manipulado\n",
            encoding="utf-8",
        )

        with pytest.raises(MigracionAlterada, match="0013_organos"):
            aplicar(conexion_bd, directorio)
        assert conexion_bd.info.transaction_status == psycopg.pq.TransactionStatus.IDLE
        assert _versiones_en(conexion_bd) == aplicadas

    def test_migracion_rota_no_deja_ni_esquema_ni_fila(
        self, conexion_bd, directorio_con_0001
    ):
        directorio = directorio_con_0001
        (directorio / "0002_rota.sql").write_text(
            "CREATE TABLE cosa_rota (id integer PRIMARY KEY);\n"
            "SELECT 1/0;\n"  # división por cero: la transacción debe deshacerse entera
        )

        with pytest.raises(psycopg.Error):
            aplicar(conexion_bd, directorio)

        # La conexión debe seguir siendo utilizable: aplicar() debe haber
        # hecho rollback, no dejarla con la transacción abortada.
        assert _versiones_en(conexion_bd) == ["0001_migracion"]
        (existe,) = conexion_bd.execute(
            "SELECT to_regclass('cosa_rota') IS NOT NULL"
        ).fetchone()
        assert existe is False

    def test_se_aplican_en_orden_de_fichero_no_de_directorio(
        self, conexion_bd, directorio_con_0001
    ):
        directorio = directorio_con_0001
        # 0003 depende de lo que crea 0002: si no se aplican en orden de
        # nombre, esto falla con "relation ... does not exist". Se escriben
        # a disco en orden inverso a propósito (0003 antes que 0002), para no
        # depender de que el sistema de ficheros devuelva las entradas en
        # orden de creación.
        (directorio / "0003_usa_marcador.sql").write_text(
            "INSERT INTO orden_marcador (n) VALUES (3);"
        )
        (directorio / "0002_marcador.sql").write_text(
            "CREATE TABLE orden_marcador (n integer);"
        )

        aplicadas = aplicar(conexion_bd, directorio)

        assert aplicadas == ["0001_migracion", "0002_marcador", "0003_usa_marcador"]
        # _versiones_en no sirve aquí: ordena con ORDER BY, así que no prueba
        # nada sobre el orden real de aplicación. La prueba real de que 0002
        # corrió antes que 0003 es que la fila que 0003 inserta existe.
        valores = conexion_bd.execute("SELECT n FROM orden_marcador").fetchall()
        assert [n for (n,) in valores] == [3]

    def test_conexion_en_autocommit_lanza(self, conexion_bd):
        conexion_bd.autocommit = True

        with pytest.raises(ValueError):
            aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)

    def test_directorio_inexistente_lanza_en_vez_de_reportar_vacio(self, conexion_bd, tmp_path):
        directorio = tmp_path / "no_existe"

        with pytest.raises(FileNotFoundError):
            aplicar(conexion_bd, directorio)

    def test_fichero_de_una_migracion_aplicada_que_desaparece_lanza(
        self, conexion_bd, directorio_con_0001
    ):
        """No es uno de los 5 comportamientos pedidos, pero sí forma parte del
        contrato descrito para migraciones.py: un fichero desaparecido es
        tan grave como uno alterado.
        """
        directorio = directorio_con_0001
        aplicar(conexion_bd, directorio)

        (directorio / "0001_migracion.sql").unlink()

        with pytest.raises(MigracionAlterada, match="está aplicada pero su fichero ha desaparecido"):
            aplicar(conexion_bd, directorio)



INTRANS = psycopg.pq.TransactionStatus.INTRANS
IDLE = psycopg.pq.TransactionStatus.IDLE


@pytest.mark.db
class TestEstado:
    """`estado` lee la diferencia entre `migraciones/` y la tabla `migracion`
    sin aplicar nada (diseño T1 §2.7). T2 lo llama para negarse a arrancar
    sobre una base que no coincide con su código."""

    def test_nombra_el_fichero_sin_fila_y_no_escribe_nada(self, conexion_bd, directorio_con_0001):
        aplicar(conexion_bd, directorio_con_0001)
        (directorio_con_0001 / "0002_segunda.sql").write_text(
            "CREATE TABLE cosa_nueva (id integer PRIMARY KEY);", encoding="utf-8"
        )

        esquema = estado(conexion_bd, directorio_con_0001)

        # Ociosa: deshizo la lectura que abrió, y no dejó nada a medias.
        assert conexion_bd.info.transaction_status == IDLE
        assert esquema == EstadoDelEsquema(pendientes=("0002_segunda",), sobrantes=(), alteradas=())
        assert _versiones_en(conexion_bd) == ["0001_migracion"]
        (existe,) = conexion_bd.execute(
            "SELECT to_regclass('cosa_nueva') IS NOT NULL"
        ).fetchone()
        assert existe is False

    def test_una_fila_sin_fichero_sobra_y_un_fichero_editado_esta_alterado(
        self, conexion_bd, directorio_con_0001
    ):
        (directorio_con_0001 / "0002_segunda.sql").write_text(
            "CREATE TABLE cosa_nueva (id integer PRIMARY KEY);", encoding="utf-8"
        )
        aplicar(conexion_bd, directorio_con_0001)
        (directorio_con_0001 / "0002_segunda.sql").unlink()
        fichero_0001 = directorio_con_0001 / "0001_migracion.sql"
        fichero_0001.write_text(
            fichero_0001.read_text(encoding="utf-8") + "\n-- editado\n", encoding="utf-8"
        )

        esquema = estado(conexion_bd, directorio_con_0001)

        assert esquema.pendientes == ()
        assert esquema.sobrantes == ("0002_segunda",)
        assert esquema.alteradas == ("0001_migracion",)

    def test_sobre_una_base_virgen_todo_esta_pendiente(self, conexion_bd):
        esperadas = tuple(sorted(f.stem for f in DIRECTORIO_POR_DEFECTO.glob("*.sql")))

        assert estado(conexion_bd, DIRECTORIO_POR_DEFECTO) == EstadoDelEsquema(esperadas, (), ())

    def test_no_deshace_una_transaccion_que_el_llamante_ya_tenia_abierta(
        self, conexion_bd, directorio_con_0001
    ):
        aplicar(conexion_bd, directorio_con_0001)
        conexion_bd.execute("CREATE TEMP TABLE marca (x integer)")

        estado(conexion_bd, directorio_con_0001)

        assert conexion_bd.info.transaction_status == INTRANS
        conexion_bd.execute("SELECT 1 FROM marca")  # sigue ahí: nadie la deshizo


def _tablas_de(conn) -> set[str]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname = current_schema()"
        )
        return {fila[0] for fila in cur.fetchall()}


@pytest.mark.db
class TestExigirTablas:
    """La contrapartida de `aplicar` para los caminos de sólo lectura:
    comprobar que está lo que hace falta leer, **sin fabricarlo**.

    Nace del candidato #44: `barrido._main` aplicaba todas las migraciones
    pendientes antes de mirar si le habían pedido el modo `--completitud`,
    que no escribe nada y se anuncia como tal."""

    def test_nombra_las_que_faltan_y_no_crea_ninguna(self, conexion_bd):
        with pytest.raises(EsquemaIncompleto) as excinfo:
            exigir_tablas(conexion_bd, ["conteos_dia", "l0_paginas"])

        assert "conteos_dia" in str(excinfo.value)
        assert "l0_paginas" in str(excinfo.value)
        conexion_bd.rollback()
        assert _tablas_de(conexion_bd) == set()

    def test_pasa_cuando_estan_todas(self, conexion_bd):
        """Control positivo: sin esto, una función que lanzara siempre
        pasaría el test de arriba."""
        aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)

        exigir_tablas(conexion_bd, ["conteos_dia", "l0_paginas"])

    def test_una_sola_ausente_basta_para_negarse(self, conexion_bd):
        """La rama que un `all()` mal escrito se comería: la mayoría
        están, y eso no es "están"."""
        aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)

        with pytest.raises(EsquemaIncompleto) as excinfo:
            exigir_tablas(conexion_bd, ["conteos_dia", "tabla_que_no_existe"])

        assert "tabla_que_no_existe" in str(excinfo.value)
        # Y no nombra de más: la que sí está no se declara ausente.
        assert "conteos_dia" not in str(excinfo.value)

    def test_lista_vacia_lanza_en_vez_de_declarar_que_no_falta_nada(
        self, conexion_bd
    ):
        """Mismo motivo que `reparto_del_rango` con `ventanas` vacío y que
        `dias_del_rango` con un rango invertido: no mirar nada y salir en
        verde es el defecto de la casa en su forma más barata."""
        with pytest.raises(ValueError):
            exigir_tablas(conexion_bd, [])
