"""El punto de entrada de la unidad 5b: `python -m boe_agent.comandos.convocantes`.

Mismo criterio que `tests/comandos/test_ingesta_de_un_dia.py`: lo que fija
`db/convocantes.py` es el reparto que produce la proyección; lo que este
fichero fija es el cableado -- quién abre la conexión, quién aplica las
migraciones, en qué orden se confirma y qué se imprime -- que es lo único
que un punto de entrada aporta y lo único que un test de `db/` no ve.

La base llega migrada hasta `0011` (fixture `conn`, mismo patrón que
`tests/db/test_convocantes.py`) y se siembra `concesion` con un INSERT
directo: la proyección lee esa tabla y nada más, así que pasar por
`concesiones_versionadas.guardar_concesiones` mediría la unidad 4, no ésta.
"""

from decimal import Decimal

import pytest

from tests.apoyo.conexiones import abrir_sin_cerrojo

from boe_agent.comandos import convocantes, recomputo

pytestmark = pytest.mark.db

SOURCE_URL = "https://fixture/comandos-convocantes"
PARSER_VERSION = "test-comandos-convocantes"

#: Dos triples con un `codigo_invente` cada uno y uno sin él, para que las
#: cuatro cuotas tengan denominador y numerador distintos de cero y de su
#: denominador -- una cuota en 0/0 o en n/n no distingue un `_informar` que
#: imprime bien de uno que imprime cualquier cosa.
TRIPLES = [
    ("ESTADO", "MINISTERIO DE X", "DIRECCION GENERAL DE Y", "E00123456"),
    ("ESTADO", "MINISTERIO DE X", "DIRECCION GENERAL DE Z", None),
    ("AUTONOMICA", None, "CONSEJERIA DE W", None),
]


@pytest.fixture
def cli(conexion_bd, monkeypatch):
    """Conexión virgen (sin migraciones aplicadas) con `abrir` sustituido por
    su doble: `_main` tiene que aplicar `0001`..`0012` al abrir."""
    monkeypatch.setattr(recomputo, "abrir", abrir_sin_cerrojo(conexion_bd))
    return conexion_bd


def _sembrar_concesiones(conn, triples) -> None:
    filas = []
    for orden, (nivel1, nivel2, nivel3, codigo) in enumerate(triples):
        identificador = orden + 1
        filas.append(
            {
                "id": identificador,
                "cod_concesion": f"C{identificador}",
                "fecha_concesion": "2025-01-15",
                "fecha_alta": "2025-01-16",
                "nif_beneficiario": "Q2866001G",
                "beneficiario_raw": "ENTIDAD BENEFICIARIA",
                "id_persona": 5_543_201,
                "importe": Decimal("100.00"),
                "ayuda_equivalente": Decimal("100.00"),
                "ayuda_supera_importe": False,
                "instrumento": 1,
                "instrumento_raw": "SUBVENCION",
                "id_convocatoria": 1,
                "numero_convocatoria": "NC1",
                "convocatoria": "CONVOCATORIA",
                "descripcion_cooficial": None,
                "nivel1": nivel1,
                "nivel2": nivel2,
                "nivel3": nivel3,
                "codigo_invente": codigo,
                "url_br": None,
                "tiene_proyecto": False,
                "content_hash": f"{identificador:064x}",
                "fila_hash": f"{identificador:064x}",
                "source_url": SOURCE_URL,
                "parser_version": PARSER_VERSION,
            }
        )
    columnas = list(filas[0].keys())
    marcadores = ", ".join(f"%({c})s" for c in columnas)
    with conn.cursor() as cur:
        cur.executemany(
            f"INSERT INTO concesion ({', '.join(columnas)}) "
            f"VALUES ({marcadores})",
            filas,
        )


def _tabla_existe(conn, nombre: str) -> bool:
    with conn.cursor() as cur:
        cur.execute("SELECT to_regclass(%s)", (nombre,))
        return cur.fetchone()[0] is not None


class TestElOrdenDeLasTransacciones:
    def test_aplica_migraciones_antes_de_proyectar(self, cli):
        """Sobre una base virgen: sin el `aplicar` de `_main` no hay tabla
        `convocante` contra la que proyectar nada."""
        assert not _tabla_existe(cli, "convocante")

        convocantes._main()

        assert _tabla_existe(cli, "convocante")
        with cli.cursor() as cur:
            cur.execute("SELECT count(*) FROM convocante")
            assert cur.fetchone()[0] == 0

    def test_una_proyeccion_fallida_deja_el_esquema_puesto_y_la_dimension_intacta(
        self, cli, monkeypatch
    ):
        """Migrar y luego fallar la proyección no debe deshacer la
        migración: el esquema es del `aplicar`, que ya commiteó por su
        cuenta."""

        def _rota(conn):
            raise RuntimeError("proyección rota adrede")

        monkeypatch.setattr(convocantes, "proyectar_convocantes", _rota)

        with pytest.raises(RuntimeError):
            convocantes._main()

        assert _tabla_existe(cli, "convocante")

    @pytest.mark.usefixtures("conexion_migrada")
    def test_confirma_la_proyeccion_tras_escribirla(self, cli):
        """Las filas que escribe `proyectar_convocantes` tienen que quedar
        confirmadas, no sólo visibles en la propia sesión: un `rollback`
        posterior a `_main` no debe poder deshacerlas. Coloca el `commit`
        antes de la proyección -- en vez de después -- y esta cifra
        sobrevive igual en la misma conexión, porque una sesión ve su
        propia escritura sin confirmar; sólo un `rollback` explícito
        distingue "commiteado" de "sólo visible para mí"."""
        _sembrar_concesiones(cli, TRIPLES)
        cli.commit()

        convocantes._main()
        cli.rollback()

        with cli.cursor() as cur:
            cur.execute("SELECT count(*) FROM convocante")
            assert cur.fetchone()[0] == 3, (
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
        monkeypatch.setattr(convocantes, "proyectar_convocantes", _rota)

        with pytest.raises(RuntimeError, match="proyección rota adrede"):
            convocantes._main()

        assert cerrada["valor"]
        assert conexion_bd.closed


@pytest.mark.usefixtures("cli")
class TestLaFraseQueLeeElOperador:
    @pytest.mark.usefixtures("conexion_migrada")
    def test_cada_cuota_nombra_su_poblacion(self, cli, capsys):
        """66/421 [convocantes vigentes] y 66/41170 [concesiones vigentes]
        son dos afirmaciones distintas y se leen igual sin el corchete."""
        _sembrar_concesiones(cli, TRIPLES)
        cli.commit()

        convocantes._main()

        salida = capsys.readouterr().out
        assert "con código INVENTE: 1/3 = 33.333%  [convocantes vigentes" in salida, salida
        assert "cobertura: 3/3 = 100.000%  [concesiones vigentes" in salida, salida

    @pytest.mark.usefixtures("conexion_migrada")
    def test_publica_cuantos_primeros_niveles_distintos_ha_visto(self, cli, capsys):
        """No hay CHECK sobre `nivel1` (diseño DS5-4): lo que hay es esta
        cifra, para que un quinto valor se vea el día que llegue."""
        _sembrar_concesiones(cli, TRIPLES)
        cli.commit()

        convocantes._main()

        salida = capsys.readouterr().out
        assert "primeros niveles distintos" in salida, salida
        assert "2 primeros niveles distintos" in salida, salida

    @pytest.mark.usefixtures("conexion_migrada")
    def test_nombra_cada_convocante_escrito_sin_codigo_por_traer_dos(
        self, cli, capsys
    ):
        """Un convocante con dos `codigo_invente` se escribe sin código y no
        para la pasada: la salida trae su cuota y una línea con sus niveles y
        sus dos códigos."""
        _sembrar_concesiones(
            cli,
            [
                ("ESTADO", "MINISTERIO DE X", "DIRECCION GENERAL DE Y", "E00123456"),
                ("ESTADO", "MINISTERIO DE X", "DIRECCION GENERAL DE Y", "E00999999"),
                ("AUTONOMICA", None, "CONSEJERIA DE W", None),
            ],
        )
        cli.commit()

        convocantes._main()

        salida = capsys.readouterr().out
        assert (
            "con dos códigos INVENTE, escritos sin código: 1/2 = 50.000%  "
            "[convocantes vigentes" in salida
        ), salida
        assert (
            "    estado / ministerio de x / direccion general de y: "
            "E00123456, E00999999 -> escrito sin código INVENTE" in salida
        ), salida
        assert "con código INVENTE: 0/2 = 0.000%" in salida, salida
