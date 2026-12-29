"""El punto de entrada de la unidad S7: `python -m boe_agent.comandos.organos`.

Mismo criterio que `tests/comandos/test_convocantes.py`: lo que fija
`db/organos.py` es el reparto que produce la proyección; lo que este
fichero fija es el cableado -- quién abre la conexión, quién aplica las
migraciones, en qué orden se confirma y qué se imprime -- que es lo único
que un punto de entrada aporta y lo único que un test de `db/` no ve.

La base llega migrada hasta `0013` (fixture `conexion_bd`, mismo patrón que
`tests/db/test_organos.py`) y se siembra `contrato` con un INSERT directo:
la proyección lee esa tabla y nada más, así que pasar por la conducción de
la ingesta BOE mediría otra unidad, no ésta.
"""

from decimal import Decimal

import pytest

from tests.apoyo.conexiones import abrir_sin_cerrojo

from boe_agent.comandos import organos, recomputo

pytestmark = pytest.mark.db

SOURCE_URL = "https://fixture/comandos-organos"
PARSER_VERSION = "test-comandos-organos"

#: Dos cuádruples de comprador con NIFs distintos y `departamento_codigo`
#: distinto -- uno mapeado, uno no -- para que las siete cuotas tengan
#: numerador y denominador distintos de cero y de su denominador.
FILAS = [
    ("Q2801660H", "ADIF - Presidencia", None, "4335", "SANIDAD"),
    ("Q2826000H", "AYUNTAMIENTO DE X", "ES300", None, None),
]


@pytest.fixture
def cli(conexion_bd, monkeypatch):
    """Conexión virgen (sin migraciones aplicadas) con `abrir` sustituido por
    su doble: `_main` tiene que aplicar las migraciones al abrir."""
    monkeypatch.setattr(recomputo, "abrir", abrir_sin_cerrojo(conexion_bd))
    return conexion_bd


def _sembrar_contratos(conn, filas) -> None:
    columnas = []
    for orden, (nif, nombre, nuts, dep_codigo, dep_raw) in enumerate(filas):
        identificador = orden + 1
        columnas.append(
            {
                "documento_id": f"BOE-B-2025-{identificador}",
                "lote": None,
                "adjudicatario_raw": "EMPRESA ADJUDICATARIA SL",
                "nif_adjudicatario": "B12345678",
                "importe_adjudicacion": Decimal("1000.00"),
                "nif_organo": nif,
                "organo_raw": nombre,
                "nuts_organo": nuts,
                "departamento_codigo": dep_codigo,
                "departamento_raw": dep_raw,
                "fila_hash": f"{identificador:064x}",
                "source_url": SOURCE_URL,
                "parser_version": PARSER_VERSION,
            }
        )
    nombres = list(columnas[0].keys())
    marcadores = ", ".join(f"%({c})s" for c in nombres)
    with conn.cursor() as cur:
        cur.executemany(
            f"INSERT INTO contrato ({', '.join(nombres)}) "
            f"VALUES ({marcadores})",
            columnas,
        )


def _tabla_existe(conn, nombre: str) -> bool:
    with conn.cursor() as cur:
        cur.execute("SELECT to_regclass(%s)", (nombre,))
        return cur.fetchone()[0] is not None


class TestElOrdenDeLasTransacciones:
    def test_aplica_migraciones_antes_de_proyectar(self, cli):
        """Sobre una base virgen: sin el `aplicar` de `_main` no hay tabla
        `organo` contra la que proyectar nada."""
        assert not _tabla_existe(cli, "organo")

        organos._main()

        assert _tabla_existe(cli, "organo")

    def test_una_proyeccion_fallida_deja_el_esquema_puesto_y_la_dimension_intacta(
        self, cli, monkeypatch
    ):
        """Migrar y luego fallar la proyección no debe deshacer la
        migración: el esquema es del `aplicar`, que ya commiteó por su
        cuenta."""

        def _rota(conn):
            raise RuntimeError("proyección rota adrede")

        monkeypatch.setattr(organos, "proyectar_organos", _rota)

        with pytest.raises(RuntimeError):
            organos._main()

        assert _tabla_existe(cli, "organo")

    @pytest.mark.usefixtures("conexion_migrada")
    def test_confirma_la_proyeccion_tras_escribirla(self, cli):
        """Las filas que escribe `proyectar_organos` tienen que quedar
        confirmadas, no sólo visibles en la propia sesión: un `rollback`
        posterior a `_main` no debe poder deshacerlas."""
        _sembrar_contratos(cli, FILAS)
        cli.commit()

        organos._main()
        cli.rollback()

        with cli.cursor() as cur:
            cur.execute("SELECT count(*) FROM organo")
            assert cur.fetchone()[0] == 2, (
                "la proyección no quedó confirmada: un rollback posterior "
                "la deshizo"
            )

    def test_cierra_siempre_la_conexion(self, conexion_bd, monkeypatch):
        """`_main` cierra la conexión de verdad que abre, incluso cuando la
        proyección falla: la excepción sube y la conexión queda cerrada. Por
        eso la proyección se rompe adrede; un `close()` sacado del `finally`
        seguiría cerrando en el camino feliz. Aquí no se envuelve con
        `ConexionQueNoSeCierra` porque lo que se comprueba es justo el
        `close()`."""
        cerrada = {"valor": False}
        original_close = conexion_bd.close

        def _close():
            cerrada["valor"] = True
            original_close()

        def _rota(conn):
            raise RuntimeError("proyección rota adrede")

        monkeypatch.setattr(conexion_bd, "close", _close)
        monkeypatch.setattr(recomputo, "abrir", lambda: conexion_bd)
        monkeypatch.setattr(organos, "proyectar_organos", _rota)

        with pytest.raises(RuntimeError, match="proyección rota adrede"):
            organos._main()

        assert cerrada["valor"]
        assert conexion_bd.closed


@pytest.mark.usefixtures("cli")
class TestLaFraseQueLeeElOperador:
    @pytest.mark.usefixtures("conexion_migrada")
    def test_cada_cuota_nombra_su_poblacion(self, cli, capsys):
        """1/12 [órganos vigentes] y 1/30 [contratos vigentes] son dos
        afirmaciones distintas y se leen igual sin el corchete."""
        _sembrar_contratos(cli, FILAS)
        cli.commit()

        organos._main()

        salida = capsys.readouterr().out
        assert "con dominio: 1/2 = 50.000%  [órganos vigentes" in salida, salida
        assert "con dominio: 1/2 = 50.000%  [contratos vigentes" not in salida, salida
        assert (
            "cobertura: 2/2 = 100.000%  [contratos vigentes con órgano" in salida
        ), salida

    @pytest.mark.usefixtures("conexion_migrada")
    def test_las_dos_coberturas_salen_en_dos_lineas(self, cli, capsys):
        """`nif_organo` es nullable: cobertura y contratos-con-órgano son
        dos cuotas y no una, con dos denominadores distintos."""
        _sembrar_contratos(cli, FILAS)
        cli.commit()

        organos._main()

        salida = capsys.readouterr().out
        lineas_cobertura = [l for l in salida.splitlines() if "cobertura:" in l]
        lineas_con_organo = [
            l for l in salida.splitlines() if "contratos con órgano:" in l
        ]
        assert len(lineas_cobertura) == 1, salida
        assert len(lineas_con_organo) == 1, salida
        assert "contratos con órgano: 2/2 = " in salida, salida

    @pytest.mark.usefixtures("conexion_migrada")
    def test_publica_cuantos_dominios_distintos_ha_visto(self, cli, capsys):
        """No hay CHECK sobre `dominio_politica` (design DS7-4): lo que hay
        es esta cifra, para que un tercer valor se vea el día que llegue."""
        _sembrar_contratos(cli, FILAS)
        cli.commit()

        organos._main()

        salida = capsys.readouterr().out
        assert "dominios distintos" in salida, salida
        assert "2 dominios distintos: 2/2 = " not in salida, salida
        assert "dominios distintos: 2/2 = " in salida, salida

    @pytest.mark.usefixtures("conexion_migrada")
    def test_nombra_cada_organo_con_varios_departamentos(self, cli, capsys):
        """Un órgano con dos códigos del mismo dominio se escribe con el
        departamento vacío, y la salida dice cuál es y qué códigos lleva:
        la cifra sola no deja ir a mirarlo."""
        _sembrar_contratos(
            cli,
            [
                ("Q2801660H", "ADIF - Presidencia", None, "9575", "UNO"),
                ("Q2801660H", "ADIF - Presidencia", None, "9586", "OTRO"),
                ("Q2826000H", "AYUNTAMIENTO DE X", "ES300", None, None),
            ],
        )
        cli.commit()

        organos._main()

        salida = capsys.readouterr().out
        assert (
            "con varios departamentos del mismo dominio: 1/2 = 50.000%  "
            "[órganos vigentes" in salida
        ), salida
        assert (
            "    Q2801660H: 9575, 9586 -> departamento vacío, dominio 16" in salida
        ), salida

    @pytest.mark.usefixtures("conexion_migrada")
    def test_nombra_cada_organo_escrito_sin_mapear_por_dominios_distintos(
        self, cli, capsys
    ):
        """Un órgano con códigos de dos dominios (`9586` Transportes, `4335`
        Sanidad) se escribe sin mapear y no para la pasada: la salida trae su
        cuota y una línea con su NIF y sus códigos."""
        _sembrar_contratos(
            cli,
            [
                ("Q2801660H", "ADIF - Presidencia", None, "9586", "UNO"),
                ("Q2801660H", "ADIF - Presidencia", None, "4335", "OTRO"),
                ("Q2826000H", "AYUNTAMIENTO DE X", "ES300", None, None),
            ],
        )
        cli.commit()

        organos._main()

        salida = capsys.readouterr().out
        assert (
            "con códigos de dominios distintos, escritos sin mapear: 1/2 = "
            "50.000%  [órganos vigentes" in salida
        ), salida
        assert (
            "    Q2801660H: 4335, 9586 -> dominios distintos, escrito sin mapear"
            in salida
        ), salida
        # No es un órgano de varios códigos de un mismo dominio.
        assert "departamento vacío" not in salida, salida
