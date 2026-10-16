"""El punto de entrada de sólo lectura de P7: `python -m boe_agent.comandos.metricas`.

Criterio P7-C5 del diseño
(`docs/superpowers/specs/2026-09-23-unidad-p7-metricas-design.md` §2.1, §3).
`TestElInforme` fija la forma: nueve cabeceras en orden, un bloque de
compañeras tras CADA métrica, las cuotas como pares, el aviso entre la
cabecera de la composición y sus filas, y las dos ausencias nombradas;
y la horquilla de la ruta con su error medido antes de sus compañeras.
`TestSoloLee` fija la disciplina de sólo lectura.

La población es la de `tests/db/test_metricas.py` (un convocante con
{60, 30, 10}, dos de ellos sin NIF), más un contrato con órgano y una
entidad para el NIF que aparece en los dos libros, sembrada con los
ayudantes de `tests/db/test_vistas.py`. Toda siembra se confirma antes de
`_main`: `leer` deshace la transacción tras cada lectura.
"""

import shutil
from decimal import Decimal
from pathlib import Path

import pytest

from boe_agent.comandos import metricas
from boe_agent.db import migraciones
from boe_agent.db.convocantes import proyectar_convocantes
from boe_agent.db.entidades import Cuota
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.db.organos import proyectar_organos
from boe_agent.db.rutas import clasificar_rutas
from tests.apoyo.escaner_red import nombres_de_red_importados
from tests.db.test_metricas import _g
from tests.db.test_vistas import _sembrar_concesiones, _sembrar_contratos, _sembrar_entidad

pytestmark = pytest.mark.db

#: El orden y los libros del diseño §2, escritos aquí y no leídos del módulo.
ESPERADO = (
    ("v_metrica_concentracion_convocante", ("concesiones",)),
    ("v_metrica_dependencia_beneficiario", ("concesiones",)),
    ("v_metrica_pares_repetidos", ("concesiones",)),
    ("v_metrica_composicion", ("concesiones", "contratos")),
    ("v_metrica_fin_de_mes", ("concesiones",)),
    ("v_metrica_concentracion_organo", ("contratos",)),
    ("v_metrica_solapamiento", ("contratos",)),
    ("v_metrica_procedimiento", ("contratos",)),
    ("v_metrica_ruta", ("concesiones",)),
)


#: El tope del coordinador, escrito aquí y no leído de `metricas.MAXIMO_FILAS`.
MAXIMO_FILAS_ESPERADO = 20


class ConexionQueNoSeCierra:
    """`_main` cierra la conexión que abre; el test sigue leyendo."""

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


def _ejecutar(capsys) -> list[str]:
    metricas._main()
    return capsys.readouterr().out.splitlines()


def _bloques(lineas: list[str]) -> list[list[str]]:
    """Cada bloque empieza en una línea `## `; el último acaba donde
    empiezan las líneas `no computable:`."""
    bloques = []
    for linea in lineas:
        if linea.startswith("## "):
            bloques.append([linea])
        elif linea.startswith("no computable:"):
            break
        elif bloques:
            bloques[-1].append(linea)
    return bloques


def _companeras(bloque: list[str], libro: str) -> list[str]:
    inicio = bloque.index(f"compañeras [{libro}]:")
    fin = inicio + 1
    while fin < len(bloque) and bloque[fin].startswith("   ") and not bloque[fin].startswith("compañeras"):
        fin += 1
    return bloque[inicio + 1:fin]


@pytest.fixture
def conn(conexion_bd, monkeypatch):
    aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    conexion_bd.commit()
    monkeypatch.setattr(metricas, "conectar", lambda: ConexionQueNoSeCierra(conexion_bd))
    return conexion_bd


@pytest.fixture
def sembrada(conn):
    _sembrar_concesiones(
        conn,
        [
            _g(0, nif_beneficiario="A08435356", id_persona=1001,
               importe=Decimal("60"), ayuda_equivalente=Decimal("60")),
            _g(1, nif_beneficiario=None, id_persona=2002,
               importe=Decimal("30"), ayuda_equivalente=Decimal("30")),
            _g(2, nif_beneficiario=None, id_persona=3003,
               importe=Decimal("10"), ayuda_equivalente=Decimal("10")),
        ],
    )
    _sembrar_contratos(conn, [{"nif_adjudicatario": "A08435356"}])
    _sembrar_entidad(conn, "A08435356", "EMPRESA DE PRUEBA", "empresa")
    proyectar_convocantes(conn)
    proyectar_organos(conn)
    clasificar_rutas(conn)
    conn.commit()
    return conn


class TestElInforme:
    def test_las_cabeceras_en_orden_con_su_libro(self, sembrada, capsys):
        lineas = _ejecutar(capsys)
        cabeceras = [l.rsplit(" (", 1)[0] for l in lineas if l.startswith("## ")]
        assert cabeceras == [f"## {v} [{', '.join(ls)}]" for v, ls in ESPERADO]

    def test_tras_cada_metrica_sus_companeras_y_despues_de_las_filas(self, sembrada, capsys):
        bloques = _bloques(_ejecutar(capsys))
        assert len(bloques) == len(ESPERADO)
        for bloque, (vista, libros) in zip(bloques, ESPERADO):
            assert bloque[0].startswith(f"## {vista} ")
            primera = min(bloque.index(f"compañeras [{l}]:") for l in libros)
            filas = [i for i, l in enumerate(bloque[:primera]) if l.startswith("   ")]
            # Hay filas de la métrica, y todas van antes de las compañeras.
            assert filas, bloque
            assert all(l.startswith("   ") or l.startswith("compañeras")
                       for l in bloque[primera:]), bloque
            for libro in libros:
                companeras = _companeras(bloque, libro)
                assert companeras, (vista, libro)
                if libro == "concesiones":
                    assert any(c.startswith("   no atribuidos: ") for c in companeras)
                else:
                    assert any(c.startswith("   adjudicatario sin clave: ") for c in companeras)

    def test_las_companeras_en_la_forma_de_cobertura(self, sembrada, capsys):
        bloques = _bloques(_ejecutar(capsys))
        num, den, pob = _uno(
            sembrada,
            "SELECT numerador, denominador, poblacion FROM v_cobertura"
            " WHERE libro = 'concesiones' AND figura = 'no atribuidos' AND ventana IS NULL",
        )
        cuota = Cuota(num, den, pob)
        assert f"   no atribuidos: {num}/{den} = {cuota.porcentaje:.3f}%  [{pob}]" in (
            _companeras(bloques[0], "concesiones")
        )

    def test_la_concentracion_del_convocante_sale_como_pares(self, sembrada, capsys):
        lineas = _ejecutar(capsys)
        convocante, euros, top1, top3, hhi = _uno(
            sembrada,
            "SELECT convocante_id, euros, euros_top1, euros_top3, hhi"
            " FROM v_metrica_concentracion_convocante",
        )
        p1 = Cuota(top1, euros, "").porcentaje
        p3 = Cuota(top3, euros, "").porcentaje
        assert f"top1 = {top1}/{euros} = {p1:.3f}%" == "top1 = 60/100 = 60.000%"
        assert (
            f"   {convocante} · 3 · 3 · {euros} · top1 = {top1}/{euros} = {p1:.3f}%"
            f" · top3 = {top3}/{euros} = {p3:.3f}% · {hhi}"
        ) in lineas
        assert str(hhi) == "4600.00"

    def test_el_aviso_entre_la_cabecera_y_las_filas_de_la_composicion(self, sembrada, capsys):
        lineas = _ejecutar(capsys)
        cabecera = next(i for i, l in enumerate(lineas)
                        if l.startswith("## v_metrica_composicion [concesiones, contratos] ("))
        aviso = metricas.AVISO_PRIORIDADES.splitlines()
        assert 1 <= len(aviso) <= 4
        assert "sanidad" in metricas.AVISO_PRIORIDADES.lower()
        assert "defensa" in metricas.AVISO_PRIORIDADES.lower()
        assert lineas[cabecera + 1:cabecera + 1 + len(aviso)] == aviso
        primera_fila = next(
            i for i in range(cabecera + 1, len(lineas)) if lineas[i].startswith("   tipo_entidad")
            or lineas[i].startswith("   nivel1")
        )
        assert primera_fila > cabecera + len(aviso)

    def test_las_ausencias_nombradas_y_la_ruta_ya_no(self, sembrada, capsys):
        # S6b quitó "mezcla de procedimientos" (ahora es una vista); P5b quita
        # "ruta de concesión" (ahora es `v_metrica_ruta`).
        lineas = _ejecutar(capsys)
        ausencias = [l for l in lineas if l.startswith("no computable: ")]
        assert [a.split(" — ")[0] for a in ausencias] == [
            "no computable: finalidad",
            "no computable: lotes desiertos",
        ]
        assert all(len(a.split(" — ")[1]) > 10 for a in ausencias)
        assert not any("ruta de concesión" in a for a in ausencias)
        assert not any("procedimiento" in l for l in ausencias)

    def test_la_horquilla_con_su_error_y_despues_sus_companeras(self, sembrada, capsys):
        bloques = _bloques(_ejecutar(capsys))
        bloque = next(b for b in bloques if b[0].startswith("## v_metrica_ruta "))
        (euros,) = _uno(sembrada, "SELECT euros FROM v_metrica_ruta")
        assert bloque[0] == "## v_metrica_ruta [concesiones] (1 filas)"
        assert f"   ESTADO: 1 convocatorias · {euros} €" in bloque
        assert f"      concurrencia_competitiva: 1/1 convocatorias · {euros}/{euros} €" in bloque
        assert bloque[1].startswith(
            "   ruta de concesión según el título (regex-v1), por nivel1, sobre las convocatorias"
            " con ruta clasificada (las que no la tienen, en las compañeras): "
        )
        error = next(i for i, l in enumerate(bloque) if l.startswith("   error medido de regex-v1"))
        assert error < bloque.index("compañeras [concesiones]:")
        # Quién etiquetó, leído por `_main` de las filas de prueba empaquetadas.
        assert "etiquetadas por claude-opus-5-5, un modelo, sin revisar por una persona;" in (
            bloque[error]
        )
        assert (
            "   convocatoria sin ruta clasificada: 0/1 = 0.000%"
            "  [convocatorias con concesiones vigentes]"
        ) in _companeras(bloque, "concesiones")

    def test_una_base_vacia_imprime_cabeceras_sin_filas_y_companeras(self, conn, capsys):
        bloques = _bloques(_ejecutar(capsys))
        assert [b[0] for b in bloques] == [
            f"## {v} [{', '.join(ls)}] (0 filas)" for v, ls in ESPERADO
        ]
        for bloque, (_vista, libros) in zip(bloques, ESPERADO):
            assert "(sin filas)" in bloque
            for libro in libros:
                companeras = _companeras(bloque, libro)
                assert companeras
                assert all("0/0 = sin denominador" in c for c in companeras
                           if "no atribuidos" in c)

    def test_la_mezcla_de_procedimientos_sale_con_sus_filas_y_su_companera(
        self, conn, capsys
    ):
        # S6b. Una fila por código y la nula como `-`; y entre las compañeras
        # de `contratos`, la de la fila nula, como par.
        _sembrar_contratos(
            conn,
            [
                {"procedimiento_codigo": "3", "procedimiento_raw": "Negociado sin publicidad",
                 "tipo_contrato_codigo": None, "tipo_contrato_raw": None},
                {"procedimiento_codigo": None, "procedimiento_raw": None,
                 "tipo_contrato_codigo": None, "tipo_contrato_raw": None},
            ],
        )
        conn.commit()
        bloque = next(
            b for b in _bloques(_ejecutar(capsys))
            if b[0].startswith("## v_metrica_procedimiento ")
        )
        assert bloque[0] == "## v_metrica_procedimiento [contratos] (2 filas)"
        assert "   3 · Negociado sin publicidad · 1 · 1 · 1000.00 · 0" in bloque
        assert "   - · - · 1 · 1 · 1000.00 · 0" in bloque
        assert (
            "   lote sin procedimiento: 1/2 = 50.000%  "
            "[lotes vigentes]"
        ) in _companeras(bloque, "contratos")


class TestCuotaSinNumerador:
    """P7 (medido 2026-09-25, base de desarrollo): `v_metrica_concentracion_organo`
    da `euros_top1` NULL cuando el único adjudicatario de un órgano llega
    enmascarado -- `max(euros) FILTER (WHERE NOT sin_clave)` sin ninguna
    fila que pase el filtro (S2830149G: un contrato, `euros_sin_clave =
    euros = 76047.78`, `adjudicatarios = 0`). `Cuota.porcentaje` hace
    `float(numerador)` sin comprobar `None` antes: con un numerador `None`
    y denominador no vacío lanzaba `TypeError`, no "sin denominador". No
    toca la base: `_cuota` y `_fila` son funciones puras, sin fixture `conn`."""

    def test_la_fila_del_organo_enmascarado_no_lanza(self):
        fila = (
            "contratos", "S2830149G", 1, 0, Decimal("76047.78"),
            Decimal("76047.78"), None, None, Decimal("0"),
        )
        assert metricas._fila("v_metrica_concentracion_organo", fila) == (
            "   S2830149G · 1 · 0 · 76047.78 · 76047.78 ·"
            " top1 = -/76047.78 = sin clave · - · 0"
        )


class TestLosLotesCompartidos:
    """S9c (DS9c-2, diseño §2.2). `euros_compartidos`, columna que `0029`
    añade al final de `v_metrica_concentracion_organo` y de
    `v_metrica_solapamiento`, sale impresa en las dos.

    Cifras distintivas: un lote de 9000.00 con dos adjudicatarios con clave
    y otro de 500.00 de uno solo; 9500.00 es el total del órgano."""

    @staticmethod
    def _bloque(lineas, vista):
        return next(b for b in _bloques(lineas) if b[0].startswith(f"## {vista} "))

    def test_las_dos_vistas_imprimen_euros_compartidos(self, conn, capsys):
        _sembrar_contratos(
            conn,
            [
                {"documento_id": "BOE-B-2025-80001", "lote": "1",
                 "nif_adjudicatario": "A08435356", "adjudicatario_raw": "EMPRESA A",
                 "importe_adjudicacion": Decimal("9000.00"), "fila_hash": f"{80_001:064x}"},
                {"documento_id": "BOE-B-2025-80001", "lote": "1",
                 "nif_adjudicatario": "B12345674", "adjudicatario_raw": "EMPRESA B",
                 "importe_adjudicacion": Decimal("9000.00"), "fila_hash": f"{80_002:064x}"},
                {"documento_id": "BOE-B-2025-80002", "lote": None,
                 "nif_adjudicatario": "A08435356", "adjudicatario_raw": "EMPRESA A",
                 "importe_adjudicacion": Decimal("500.00"), "fila_hash": f"{80_003:064x}"},
            ],
        )
        _sembrar_entidad(conn, "A08435356", "EMPRESA A", "empresa")
        _sembrar_entidad(conn, "B12345674", "EMPRESA B", "empresa")
        conn.commit()

        lineas = _ejecutar(capsys)

        organo = self._bloque(lineas, "v_metrica_concentracion_organo")
        assert organo[1].endswith(" · hhi · euros_compartidos")
        assert (
            "   Q2826000H · 3 · 2 · 9500.00 · 0 · top1 = 500.00/9500.00 = 5.263%"
            " · 10000.00 · 9000.00"
        ) in organo
        solapamiento = self._bloque(lineas, "v_metrica_solapamiento")
        assert solapamiento[1].endswith(" · euros_concesiones · euros_compartidos")
        assert "   A08435356 · 2 · 500.00 · 0 · 0 · 9000.00" in solapamiento
        assert "   B12345674 · 1 · 0 · 0 · 0 · 9000.00" in solapamiento

    def test_un_organo_cuyos_adjudicatarios_con_clave_solo_tienen_lotes_compartidos(
        self, conn, capsys
    ):
        # Deuda de la revisión de la tarea 3. Un adjudicatario con clave cuyos
        # lotes son todos compartidos tiene dinero propio 0: el órgano da
        # `euros_top1 = 0` y `hhi = NULL` (no hay dinero propio que repartir).
        # `metricas` lo imprime como el par `0/7000.00` y `-`, sin lanzar, y
        # `euros_compartidos` dice a quién pertenece el dinero: 7000.00 de
        # 7000.00, el de un lote que ningún adjudicatario reparte. Es cierto
        # y no se parece a "ningún adjudicatario con clave" (`-/n = sin
        # clave`): hay dos, y no tienen dinero propio.
        _sembrar_contratos(
            conn,
            [
                {"documento_id": "BOE-B-2025-80010", "lote": "1",
                 "nif_adjudicatario": "A08435356", "adjudicatario_raw": "EMPRESA A",
                 "importe_adjudicacion": Decimal("7000.00"), "fila_hash": f"{80_010:064x}"},
                {"documento_id": "BOE-B-2025-80010", "lote": "1",
                 "nif_adjudicatario": "B12345674", "adjudicatario_raw": "EMPRESA B",
                 "importe_adjudicacion": Decimal("7000.00"), "fila_hash": f"{80_011:064x}"},
            ],
        )
        conn.commit()
        assert _uno(
            conn, "SELECT euros_top1, hhi FROM v_metrica_concentracion_organo"
        ) == (Decimal("0"), None)

        organo = self._bloque(_ejecutar(capsys), "v_metrica_concentracion_organo")

        assert organo[0] == "## v_metrica_concentracion_organo [contratos] (1 filas)"
        assert (
            "   Q2826000H · 2 · 2 · 7000.00 · 0 · top1 = 0/7000.00 = 0.000% · - · 7000.00"
        ) in organo


class TestElTope:
    """Como mucho `MAXIMO_FILAS_ESPERADO` filas por vista, con la cuenta
    verdadera en la cabecera: veinte filas impresas no se leen como veinte."""

    def test_veinticinco_beneficiarios_veinte_filas_y_la_cuenta_verdadera(self, conn, capsys):
        _sembrar_concesiones(
            conn,
            [_g(i, nif_beneficiario=None, id_persona=6000 + i,
                importe=Decimal(i + 1), ayuda_equivalente=Decimal(i + 1))
             for i in range(25)],
        )
        proyectar_convocantes(conn)
        conn.commit()
        (cuantas,) = _uno(conn, "SELECT count(*) FROM v_metrica_dependencia_beneficiario")
        assert cuantas == 25

        bloques = _bloques(_ejecutar(capsys))

        dependencia = bloques[1]
        assert dependencia[0] == (
            "## v_metrica_dependencia_beneficiario [concesiones] (25 filas)"
        )
        fin = dependencia.index("compañeras [concesiones]:")
        filas = dependencia[2:fin]  # tras la cabecera y la línea de columnas
        assert filas[-1] == "   … y 5 filas más"
        assert len(filas[:-1]) == MAXIMO_FILAS_ESPERADO
        # Una vista con una sola fila no lleva la línea del resto.
        assert bloques[0][0].endswith("(1 filas)")
        assert not any(l.startswith("   … y ") for l in bloques[0])


class TestSoloLee:
    def test_sobre_una_base_hasta_0018_sale_con_2_y_nombra_la_vista(
        self, conexion_bd, monkeypatch, tmp_path, capsys
    ):
        hasta_0018 = tmp_path / "migraciones"
        hasta_0018.mkdir()
        # Hasta `0018` inclusive, como dice el nombre: desde `0033` (A8) ya no
        # basta con quitar `0019`, porque `0033` re-crea las nueve métricas con
        # `CREATE OR REPLACE` y en una base sin `0019` las crearía todas.
        for fichero in Path(DIRECTORIO_POR_DEFECTO).glob("*.sql"):
            if fichero.name[:4] < "0019":
                shutil.copy(fichero, hasta_0018 / fichero.name)
        aplicar(conexion_bd, hasta_0018)
        conexion_bd.commit()
        monkeypatch.setattr(metricas, "conectar", lambda: ConexionQueNoSeCierra(conexion_bd))

        with pytest.raises(SystemExit) as info:
            metricas._main()

        assert info.value.code == 2
        assert "v_metrica_concentracion_convocante" in capsys.readouterr().err
        # Y no la creó: en una base hasta `0018` no existe ninguna métrica.
        # Hasta S9c la base era "todas menos `0019`" y el testigo,
        # `v_metrica_composicion`, que `0029` re-crea; desde `0033` (A8), que
        # re-crea las nueve, la base es la del nombre del test.
        assert _uno(conexion_bd, "SELECT to_regclass('v_metrica_fin_de_mes') IS NULL")[0]

    def test_sobre_una_base_sin_0027_sale_con_2_y_nombra_la_ruta(
        self, conexion_bd, monkeypatch, tmp_path, capsys
    ):
        sin_0027 = tmp_path / "migraciones"
        sin_0027.mkdir()
        # Hasta `0026` inclusive: `0028` (S9b) re-crea `v_cobertura` con las
        # filas de la ruta, así que depende de `v_ruta_convocatoria`.
        for fichero in Path(DIRECTORIO_POR_DEFECTO).glob("*.sql"):
            if fichero.name[:4] < "0027":
                shutil.copy(fichero, sin_0027 / fichero.name)
        aplicar(conexion_bd, sin_0027)
        conexion_bd.commit()
        monkeypatch.setattr(metricas, "conectar", lambda: ConexionQueNoSeCierra(conexion_bd))

        with pytest.raises(SystemExit) as info:
            metricas._main()

        assert info.value.code == 2
        assert "v_metrica_ruta" in capsys.readouterr().err

    def test_sobre_una_base_sin_0029_sale_con_2_y_nombra_la_funcion(
        self, conexion_bd, monkeypatch, tmp_path, capsys
    ):
        # S9d, tarea 2. `0028` tiene todas las vistas, pero `euros_compartidos`
        # de dos de ellas sale de `0029`: sin la comprobación, el primer
        # `SELECT` fallaría con `UndefinedColumn`.
        hasta_0028 = tmp_path / "migraciones"
        hasta_0028.mkdir()
        for fichero in Path(DIRECTORIO_POR_DEFECTO).glob("*.sql"):
            if fichero.name[:4] < "0029":
                shutil.copy(fichero, hasta_0028 / fichero.name)
        aplicar(conexion_bd, hasta_0028)
        conexion_bd.commit()
        monkeypatch.setattr(metricas, "conectar", lambda: ConexionQueNoSeCierra(conexion_bd))

        with pytest.raises(SystemExit) as info:
            metricas._main()

        assert info.value.code == 2
        error = capsys.readouterr().err
        assert "clave_adjudicatario(text,text) (migración 0029)" in error
        assert "UndefinedColumn" not in error

    def test_no_aplica_migraciones_y_sale_con_cero(self, conn, monkeypatch, capsys):
        def _rota(*args, **kwargs):
            raise AssertionError("metricas._main no debe aplicar migraciones")

        monkeypatch.setattr(migraciones, "aplicar", _rota)
        monkeypatch.setattr(metricas, "aplicar", _rota, raising=False)

        _ejecutar(capsys)  # retorno normal: salida 0

    def test_no_importa_nada_de_red(self):
        codigo = Path(metricas.__file__).read_text(encoding="utf-8")
        assert nombres_de_red_importados(codigo) == []
        assert "boe_agent.red" not in codigo
