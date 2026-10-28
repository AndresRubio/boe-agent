"""El punto de entrada de sólo lectura de P3: `python -m boe_agent.comandos.buscar <texto>`.

Criterio P3-C6 del diseño
(`docs/superpowers/specs/2026-09-23-unidad-p3-busqueda-design.md` §2.4, §4).
Dos frentes, uno por clase. `TestSoloLee` fija la disciplina de sólo
lectura -- ninguna migración, nada creado sobre una base sin `0018`, salida
2 nombrando la función que falta, salida 2 sin argumento, ninguna red.
`TestElInforme` fija el formato: la línea de resumen con las cinco
cuentas, como mucho 20 filas por corpus, `(ninguna)` para el vacío, cada
fila con su forma y ni un solo porcentaje.

## De dónde sale cada población

- **Cruz Roja**: `concesiones_nif_Q2866001G.json` más el señuelo, sembrados
  y proyectados con los ayudantes de `tests/db/test_busqueda.py` (que a su
  vez son los de `tests/db/test_entidades.py`), para que la población sea
  la misma y no una copia. Lo que se afirma de ella se CALCULA con un
  `SELECT` propio en el test, nunca se copia de la salida.
- **Veinticinco entidades sintéticas** que comparten una palabra que no
  existe en ningún otro sitio (`ZORZALERA`), por INSERT directo en
  `entidad` y `entidad_nombre`: la forma más corta de pasar de 20.
- **Un convocante, un órgano y una convocatoria** con los ayudantes de
  `tests/db/test_vistas.py`, para las formas de fila de los otros tres
  corpus.
- **Adjudicatarios del BOE**: filas de `contrato` con `_sembrar_contratos`,
  por INSERT directo; ninguna se proyecta, porque `buscar_adjudicatarios`
  lee `contrato` tal cual.

Toda siembra se CONFIRMA antes de llamar a `_main`: la lectura va en su
propia transacción (`leer_varias`, una instantánea para los cinco corpus,
RV-7) y se deshace al salir, así que una siembra sin confirmar no la vería.
"""

import re
import shutil
from pathlib import Path

import pytest

from boe_agent.comandos import buscar
from boe_agent.db import entidades, migraciones
from boe_agent.db.convocantes import proyectar_convocantes
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.db.organos import proyectar_organos
from tests.apoyo.escaner_red import nombres_de_red_importados
from tests.db.test_busqueda import DEPENDEN_DE_0018, NIF_CRUZ_ROJA, _sembrar_senuelo
from tests.db.test_entidades import F_CRUZ_ROJA, _concesiones, _sembrar
from tests.db.test_vistas import _sembrar_concesiones, _sembrar_contratos

pytestmark = pytest.mark.db

CORPUS = ("entidades", "convocantes", "órganos", "convocatorias", "adjudicatarios")
#: El tope de filas por corpus del diseño §2.4, escrito aquí y no leído de
#: `buscar.MAXIMO_FILAS`: si la constante cambiara, el test lo diría.
MAXIMO_FILAS_ESPERADO = 20

FUNCION = {
    "entidades": "buscar_entidades",
    "convocantes": "buscar_convocantes",
    "órganos": "buscar_organos",
    "convocatorias": "buscar_convocatorias",
    "adjudicatarios": "buscar_adjudicatarios",
}


class ConexionQueNoSeCierra:
    """`_main` cierra en su `finally` la conexión que abre, y el test
    necesita seguir leyendo la base después. Misma forma que
    `tests/comandos/test_retrasos.py`."""

    def __init__(self, conn):
        self._conn = conn

    def __getattr__(self, nombre):
        return getattr(self._conn, nombre)

    def close(self):
        pass


def _uno(conn, consulta: str, parametros=()):
    with conn.cursor() as cur:
        cur.execute(consulta, parametros)
        return cur.fetchone()


def _cuenta(conn, corpus: str, texto: str) -> int:
    """La cuenta que el resumen debe decir, leída de la función con un
    `SELECT` propio, no de la salida."""
    return _uno(conn, f"SELECT count(*) FROM {FUNCION[corpus]}(%s)", (texto,))[0]


def _ejecutar(monkeypatch, capsys, *argumentos: str) -> list[str]:
    monkeypatch.setattr("sys.argv", ["buscar", *argumentos])
    buscar._main()
    return capsys.readouterr().out.splitlines()


def _seccion(lineas: list[str], corpus: str) -> list[str]:
    """La cabecera de `corpus` y sus filas, hasta la cabecera siguiente."""
    inicio = next(i for i, l in enumerate(lineas) if l.startswith(f"{corpus}:"))
    fin = inicio + 1
    while fin < len(lineas) and lineas[fin].startswith("  "):
        fin += 1
    return lineas[inicio:fin]


@pytest.fixture
def conn(conexion_migrada, monkeypatch):
    """Conexión migrada entera, con `conectar` de `buscar` sustituido."""
    monkeypatch.setattr(buscar, "conectar", lambda: ConexionQueNoSeCierra(conexion_migrada))
    return conexion_migrada


@pytest.fixture
def cruz_roja(conn):
    """La fixtura de Cruz Roja más el señuelo, proyectados y confirmados."""
    _sembrar(conn, _concesiones(F_CRUZ_ROJA))
    _sembrar_senuelo(conn)
    entidades.proyectar_entidades(conn)
    conn.commit()
    return conn


def _sembrar_zorzaleras(conn, cuantas: int) -> None:
    """`cuantas` entidades sin NIF (clave `idp:`), cada una con una grafía
    que es su nombre preferido y que contiene `ZORZALERA`."""
    with conn.cursor() as cur:
        for n in range(1, cuantas + 1):
            id_persona = 7_700_000 + n
            nombre = f"ASOCIACION ZORZALERA NUMERO {n}"
            cur.execute(
                "INSERT INTO entidad (id_persona, nombre_preferido, nombre_preferido_fuente)"
                " VALUES (%s, %s, 'bdns')",
                (id_persona, nombre),
            )
            cur.execute(
                "INSERT INTO entidad_nombre (entidad_clave, nombre_raw, fuente, veces)"
                " VALUES (%s, %s, 'bdns', %s)",
                (f"idp:{id_persona}", nombre, n),
            )
    conn.commit()


class TestElInforme:
    def test_el_resumen_de_creu_roja(self, cruz_roja, monkeypatch, capsys):
        lineas = _ejecutar(monkeypatch, capsys, "CREU", "ROJA")

        # Las convocatorias se cuentan con un SELECT propio sobre `concesion`,
        # no con `buscar_convocatorias`: pares distintos vigentes cuyo título
        # o descripción cooficial dice `CREU ROJA`. No es cero -- la fixtura
        # trae convocatorias catalanas a nombre de asambleas locales
        # (`SUBVENCIÓ ASSOCIACIÓ CREU ROJA ALGEMESÍ`) --, y por eso no se
        # escribe a mano.
        (convocatorias,) = _uno(
            cruz_roja,
            "SELECT count(*) FROM (SELECT DISTINCT id_convocatoria, convocatoria"
            " FROM concesion WHERE valid_to IS NULL"
            "   AND to_tsvector('spanish', normalizar_busqueda("
            "         convocatoria || ' ' || coalesce(descripcion_cooficial, '')))"
            "       @@ plainto_tsquery('spanish', normalizar_busqueda('CREU ROJA'))) AS d",
        )
        assert convocatorias > MAXIMO_FILAS_ESPERADO
        # La fixtura no siembra convocantes ni órganos (no se proyectan).
        assert _cuenta(cruz_roja, "convocantes", "CREU ROJA") == 0
        assert _cuenta(cruz_roja, "órganos", "CREU ROJA") == 0
        assert _cuenta(cruz_roja, "adjudicatarios", "CREU ROJA") == 0
        assert lineas[0] == (
            f'"CREU ROJA": 1 entidades · 0 convocantes · 0 órganos'
            f" · {convocatorias} convocatorias · 0 adjudicatarios"
        )
        # Y la cuenta del resumen es la verdadera aunque se impriman veinte.
        assert len(_seccion(lineas, "convocatorias")) == 1 + MAXIMO_FILAS_ESPERADO

    def test_la_fila_de_la_entidad_lleva_clave_nombre_y_grafias_veces(
        self, cruz_roja, monkeypatch, capsys
    ):
        lineas = _ejecutar(monkeypatch, capsys, "CREU ROJA")

        # Un SELECT propio sobre `entidad_nombre`, no sobre `buscar_entidades`.
        nombre, grafias, veces = _uno(
            cruz_roja,
            "SELECT e.nombre_preferido, count(n.*), sum(n.veces)"
            " FROM entidad e JOIN entidad_nombre n ON n.entidad_clave = e.clave"
            " WHERE e.clave = %s"
            "   AND to_tsvector('spanish', normalizar_busqueda(n.nombre_raw))"
            "       @@ plainto_tsquery('spanish', normalizar_busqueda('CREU ROJA'))"
            " GROUP BY e.nombre_preferido",
            (f"nif:{NIF_CRUZ_ROJA}",),
        )
        assert grafias > 1
        assert _seccion(lineas, "entidades") == [
            "entidades:",
            f"  nif:{NIF_CRUZ_ROJA}  {nombre}  ({grafias}/{veces})",
        ]

    def test_como_mucho_veinte_filas_y_la_cuenta_verdadera_en_el_resumen(
        self, conn, monkeypatch, capsys
    ):
        _sembrar_zorzaleras(conn, 25)

        lineas = _ejecutar(monkeypatch, capsys, "zorzalera")

        assert _cuenta(conn, "entidades", "zorzalera") == 25
        assert lineas[0].startswith('"zorzalera": 25 entidades · ')
        filas = _seccion(lineas, "entidades")[1:]
        assert len(filas) == MAXIMO_FILAS_ESPERADO
        # Las veinte primeras en el orden de la función: más veces primero.
        assert filas[0] == "  idp:7700025  ASOCIACION ZORZALERA NUMERO 25  (1/25)"
        assert filas[-1] == "  idp:7700006  ASOCIACION ZORZALERA NUMERO 6  (1/6)"

    def test_un_corpus_vacio_dice_ninguna_y_nada_mas(self, cruz_roja, monkeypatch, capsys):
        lineas = _ejecutar(monkeypatch, capsys, "CREU ROJA")

        for corpus in ("convocantes", "órganos"):
            assert _cuenta(cruz_roja, corpus, "CREU ROJA") == 0
            assert _seccion(lineas, corpus) == [f"{corpus}: (ninguna)"]
        assert [l for l in lineas if not l.startswith("  ")] == [
            lineas[0], "entidades:", "convocantes: (ninguna)",
            "órganos: (ninguna)", "convocatorias:", "adjudicatarios: (ninguna)",
        ]

    def test_las_filas_de_convocantes_organos_y_convocatorias(
        self, conn, monkeypatch, capsys
    ):
        # Sintético: un convocante sin tercer nivel (sale `-`), un órgano y
        # una convocatoria con dos concesiones vigentes; todos dicen
        # `ALCORNOQUE`.
        _sembrar_concesiones(
            conn,
            [
                {"convocatoria": "AYUDAS AL ALCORNOQUE", "id_convocatoria": 77,
                 "nivel2": "CONSEJERIA DEL ALCORNOQUE", "nivel3": None},
                {"convocatoria": "AYUDAS AL ALCORNOQUE", "id_convocatoria": 77,
                 "nivel2": "CONSEJERIA DEL ALCORNOQUE", "nivel3": None},
            ],
        )
        _sembrar_contratos(
            conn, [{"nif_organo": "P1503000J", "organo_raw": "PATRONATO DEL ALCORNOQUE"}]
        )
        proyectar_convocantes(conn)
        proyectar_organos(conn)
        conn.commit()

        lineas = _ejecutar(monkeypatch, capsys, "alcornoque")

        id_convocante, nivel1, nivel2 = _uno(
            conn, "SELECT id, nivel1, nivel2 FROM convocante WHERE nivel3 IS NULL"
        )
        assert _seccion(lineas, "convocantes") == [
            "convocantes:", f"  {id_convocante}  {nivel1} / {nivel2} / -  (1)"
        ]
        assert _seccion(lineas, "órganos") == ["órganos:", "  P1503000J  (1)"]
        assert _seccion(lineas, "convocatorias") == [
            "convocatorias:", "  77  AYUDAS AL ALCORNOQUE  (2)"
        ]
        assert lineas[0] == (
            '"alcornoque": 0 entidades · 1 convocantes · 1 órganos'
            ' · 1 convocatorias · 0 adjudicatarios'
        )

    def test_ningun_porcentaje_en_la_salida(self, cruz_roja, monkeypatch, capsys):
        lineas = _ejecutar(monkeypatch, capsys, "CRUZ ROJA")

        salida = "\n".join(lineas)
        assert re.search(r"\d+ entidades", salida)
        assert "%" not in salida

    def test_las_tres_formas_de_fila_de_adjudicatarios(self, conn, monkeypatch, capsys):
        # P3b-C7. Sintético: un NIF completo con dos grafías, un enmascarado
        # con lote y uno sin NIF; los tres dicen `ALCORNOCAL`.
        _sembrar_contratos(conn, [
            {"documento_id": "BOE-B-2025-94000", "fila_hash": f"{94_000:064x}",
             "adjudicatario_raw": "ALCORNOCAL, S.L.", "nif_adjudicatario": "B84840685"},
            {"documento_id": "BOE-B-2025-94001", "fila_hash": f"{94_001:064x}",
             "adjudicatario_raw": "Alcornocal SL", "nif_adjudicatario": "b84840685"},
            {"documento_id": "BOE-B-2025-94002", "fila_hash": f"{94_002:064x}",
             "adjudicatario_raw": "Alcornocal Garcia", "nif_adjudicatario": "****0891*",
             "lote": "2"},
            {"documento_id": "BOE-B-2025-94003", "fila_hash": f"{94_003:064x}",
             "adjudicatario_raw": "Alcornocal Perez", "nif_adjudicatario": None},
        ])
        conn.commit()

        lineas = _ejecutar(monkeypatch, capsys, "alcornocal")

        assert lineas[0].endswith(" · 3 adjudicatarios")
        assert _seccion(lineas, "adjudicatarios") == [
            "adjudicatarios:",
            "  nif:B84840685  ALCORNOCAL, S.L.  (2/2)",
            "  —  Alcornocal Garcia  ****0891*  BOE-B-2025-94002 lote 2  sin ficha: NIF enmascarado",
            "  —  Alcornocal Perez  BOE-B-2025-94003  sin ficha: sin NIF",
        ]

    def test_veinticinco_enmascarados_imprimen_veinte_y_cuentan_veinticinco(
        self, conn, monkeypatch, capsys
    ):
        # P3b-C7, el tope. Mutación: contar después de cortar -> "20 adjudicatarios".
        _sembrar_contratos(conn, [
            {"documento_id": f"BOE-B-2025-{95_000 + i}", "fila_hash": f"{95_000 + i:064x}",
             "adjudicatario_raw": "Alcornocal Garcia", "nif_adjudicatario": "****0891*"}
            for i in range(25)
        ])
        conn.commit()

        lineas = _ejecutar(monkeypatch, capsys, "alcornocal")

        assert lineas[0].endswith(" · 25 adjudicatarios")
        assert len(_seccion(lineas, "adjudicatarios")) == 1 + MAXIMO_FILAS_ESPERADO


class TestSoloLee:
    def test_sin_argumento_sale_con_2_y_dice_el_uso(self, monkeypatch, capsys):
        # Sin conexión: si `_main` llegara a conectar, `conectar` real
        # intentaría abrir la base configurada y el test no lo sabría; se
        # sustituye por una que revienta.
        def _no_conectes():
            raise AssertionError("sin argumento no se conecta a nada")

        monkeypatch.setattr(buscar, "conectar", _no_conectes)
        monkeypatch.setattr("sys.argv", ["buscar"])

        with pytest.raises(SystemExit) as info:
            buscar._main()

        assert info.value.code == 2
        salida = capsys.readouterr()
        assert "uso:" in salida.err
        assert "boe_agent.comandos.buscar" in salida.err
        assert salida.out == ""

    def test_sobre_una_base_sin_0018_sale_con_2_nombra_la_funcion_y_no_crea_nada(
        self, conexion_bd, monkeypatch, tmp_path, capsys
    ):
        hasta_0017 = tmp_path / "migraciones"
        hasta_0017.mkdir()
        for fichero in Path(DIRECTORIO_POR_DEFECTO).glob("*.sql"):
            if not fichero.name.startswith(DEPENDEN_DE_0018):
                shutil.copy(fichero, hasta_0017 / fichero.name)
        aplicar(conexion_bd, hasta_0017)
        conexion_bd.commit()
        # Las tablas SÍ están: lo que falta son las funciones, y es la
        # comprobación de funciones del comando la que tiene que decirlo.
        assert _uno(conexion_bd, "SELECT to_regclass('entidad_nombre') IS NOT NULL")[0]
        monkeypatch.setattr(buscar, "conectar", lambda: ConexionQueNoSeCierra(conexion_bd))
        monkeypatch.setattr("sys.argv", ["buscar", "CREU ROJA"])

        with pytest.raises(SystemExit) as info:
            buscar._main()

        assert info.value.code == 2
        error = capsys.readouterr().err
        # S9f: el mismo texto que `ficha` y `metricas` (`exigir_funciones`),
        # tras el prefijo propio de `buscar`.
        assert error.startswith("no se puede buscar: faltan funciones en la base: ")
        assert "buscar_entidades" in error
        assert _uno(
            conexion_bd,
            "SELECT to_regprocedure('buscar_entidades(text)') IS NULL"
            "   AND to_regprocedure('normalizar_busqueda(text)') IS NULL",
        )[0] is True

    def test_sobre_una_base_sin_0024_sale_con_2_y_nombra_0024(
        self, conexion_bd, monkeypatch, tmp_path, capsys
    ):
        # P3b-C8, la mitad de `buscar`. Mutación: dejar la función fuera de
        # `FUNCIONES_EXIGIDAS` -> `UndefinedFunction` en vez de salida 2.
        hasta_0023 = tmp_path / "migraciones"
        hasta_0023.mkdir()
        for fichero in Path(DIRECTORIO_POR_DEFECTO).glob("*.sql"):
            if fichero.name[:4] < "0024":
                shutil.copy(fichero, hasta_0023 / fichero.name)
        aplicar(conexion_bd, hasta_0023)
        conexion_bd.commit()
        monkeypatch.setattr(buscar, "conectar", lambda: ConexionQueNoSeCierra(conexion_bd))
        monkeypatch.setattr("sys.argv", ["buscar", "CREU ROJA"])

        with pytest.raises(SystemExit) as info:
            buscar._main()

        assert info.value.code == 2
        error = capsys.readouterr().err
        assert error.startswith("no se puede buscar: faltan funciones en la base: ")
        assert "buscar_adjudicatarios(text) (migración 0024)" in error
        assert "buscar_entidades" not in error
        assert _uno(
            conexion_bd, "SELECT to_regprocedure('buscar_adjudicatarios(text)') IS NULL"
        )[0] is True

    def test_no_aplica_migraciones_y_sale_con_cero(self, conn, monkeypatch, capsys):
        def _rota(*args, **kwargs):
            raise AssertionError("buscar._main no debe aplicar migraciones")

        monkeypatch.setattr(migraciones, "aplicar", _rota)
        monkeypatch.setattr(buscar, "aplicar", _rota, raising=False)

        _ejecutar(monkeypatch, capsys, "cruz roja")  # retorno normal: salida 0

    def test_no_importa_nada_de_red(self):
        codigo = Path(buscar.__file__).read_text(encoding="utf-8")
        assert nombres_de_red_importados(codigo) == []
        assert "boe_agent.red" not in codigo
        assert "import red" not in codigo


class TestUnaInstantanea:
    """RV-7 (DR-5): los cinco corpus en UNA transacción `REPEATABLE READ,
    READ ONLY`, como la ficha y las métricas (pendientes D5): una proyección
    que confirme entre dos corpus ya no puede partir el resultado."""

    def test_los_cinco_corpus_se_leen_en_una_transaccion(self, conn):
        from tests.comandos.test_metricas import ConexionQueAnota
        anotada = ConexionQueAnota(conn)
        buscar.leer_busqueda(anotada, "zorzalera")
        con_corpus = [
            t for t in anotada.transacciones
            if any(consulta in t for _, consulta in buscar.CORPUS)
        ]
        (lectura,) = con_corpus
        assert lectura[0] == "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"
        for corpus, consulta in buscar.CORPUS:
            assert consulta in lectura, corpus
