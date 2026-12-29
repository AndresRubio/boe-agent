"""Lo que `python -m boe_agent.comandos.proyeccion` imprime, registra y devuelve."""

import re
from datetime import date, timedelta

import pytest

from boe_agent.comandos import proyeccion
from boe_agent.comandos.proyeccion import proyectar, proyectar_ventana
from boe_agent.db import concesiones_versionadas, cuarentena

from tests.apoyo.conexiones import ConexionDePapel, abrir_sin_cerrojo
from tests.apoyo.dia_en_l0 import (
    ID_INSTRUMENTO_SUBVENCION,
    VENTANA,
    cargar_fixture_en_l0,
    cargar_taxonomia_instrumentos,
    sembrar_vigente,
)
from tests.apoyo.plan_de_ventanas import ENERO, NOCHEVIEJA, parte_impreso, plan_de_ventanas
from tests.apoyo.registro import capturado


@pytest.fixture
def conn(conexion_migrada):
    """Conexión con las migraciones aplicadas (0001..0007)."""
    return conexion_migrada


@pytest.mark.db
class TestCLI:
    """El punto de entrada. Un script, no un CLI, igual que
    `barrido._main`/`paginas_redactadas._main`."""

    def test_sin_los_dos_argumentos_ni_el_flag_no_hace_nada(self, monkeypatch):
        """Los argumentos se validan **antes** de conectar. Sin el doble de
        `abrir`, una validación que se moviera detrás conectaría a la base
        de `BOE_AGENT_DSN` -- la que exporte la shell, quizá la de 5433 -- y
        le aplicaría las migraciones; con él, el test cae sin tocar nada.
        Mismo doble que `tests/comandos/test_proyeccion_boe.py`."""

        def no_conectar():
            raise AssertionError("no debería haber conectado")

        monkeypatch.setattr(proyeccion, "abrir", no_conectar)
        monkeypatch.setattr("sys.argv", ["proyeccion", VENTANA])
        with pytest.raises(SystemExit):
            proyeccion._main()

    def test_sale_con_cero_cuando_ninguna_ventana_falla(self, conn, monkeypatch):
        cargar_fixture_en_l0(conn)
        cargar_taxonomia_instrumentos(conn)
        monkeypatch.setattr(proyeccion, "abrir", abrir_sin_cerrojo(conn))
        monkeypatch.setattr("sys.argv", ["proyeccion", VENTANA, VENTANA])

        proyeccion._main()  # no lanza SystemExit: el código de salida es 0

        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA)) == 291

    def test_sale_con_codigo_no_cero_cuando_alguna_ventana_falla(self, conn, monkeypatch, capsys):
        sembrar_vigente(conn, id_=900000003, fecha_concesion=date(2026, 9, 6), ventana="2026-09-06")
        monkeypatch.setattr(proyeccion, "abrir", abrir_sin_cerrojo(conn))
        monkeypatch.setattr("sys.argv", ["proyeccion", "2026-09-06", "2026-09-06"])

        with pytest.raises(SystemExit) as excinfo:
            proyeccion._main()

        assert excinfo.value.code != 0
        assert "2026-09-06" in capsys.readouterr().out

    def test_modo_reprocesar_cuarentena(self, conn, monkeypatch):
        cargar_fixture_en_l0(conn)
        cargar_taxonomia_instrumentos(conn, excluir_ids=frozenset({ID_INSTRUMENTO_SUBVENCION}))
        proyectar_ventana(conn, ventana=VENTANA)
        cargar_taxonomia_instrumentos(conn)
        monkeypatch.setattr(proyeccion, "abrir", abrir_sin_cerrojo(conn))
        monkeypatch.setattr("sys.argv", ["proyeccion", "--reprocesar-cuarentena"])

        proyeccion._main()

        assert cuarentena.cuarentena_pendiente(conn) == []
        assert len(concesiones_versionadas.vigentes(conn, ventana=VENTANA)) == 291


def _main_con_plan(monkeypatch, plan, desde: str, hasta: str) -> SystemExit:
    """`python -m boe_agent.comandos.proyeccion desde hasta` con el plan de ventanas
    de `plan_de_ventanas`, sin base y sin migraciones. Devuelve el
    `SystemExit` con el que sale."""
    plan_de_ventanas(monkeypatch, plan)
    monkeypatch.setattr(proyeccion, "abrir", lambda: ConexionDePapel())
    monkeypatch.setattr("sys.argv", ["proyeccion", desde, hasta])

    with pytest.raises(SystemExit) as excinfo:
        proyeccion._main()
    return excinfo.value


class TestElParteDeUnaCorridaParada:
    """Todo lo que va **desde que la guarda decide parar hasta que el
    operador lee por qué**. La ronda C dejó ese tramo entero sin dientes:
    el parte parcial se podía borrar con la suite en verde (y lo que se
    imprimía era `None`), el mensaje podía nombrar una ventana distinta de
    aquella en la que la corrida se paró, contar mal las intentadas y
    mentir sobre su propia población.

    **La población de estos tests está elegida para que ningún número sea
    dos cosas a la vez**, que es como los tests de la ronda C pasaban por
    coincidencia: el rango pedido es 2025-03-01..2025-03-10 (diez
    ventanas), las dos primeras fallan, las dos siguientes proyectan 1.000
    leídos con 100 en cuarentena, y la cuota salta en 2025-03-04 con 200 de
    2.000 = 10 %. Así:

    - la ventana donde se para (`2025-03-04`) **no** es un extremo del
      rango pedido;
    - la primera proyectada (`2025-03-03`) **no aparece en ninguna otra
      parte** del mensaje, así que si aparece es que el mensaje nombra la
      ventana equivocada;
    - el denominador (2.000) no es ni el del rango pedido (10.000) ni el de
      lo intentado (4.000)."""

    DESDE = date(2025, 3, 1)
    HASTA = date(2025, 3, 10)
    VENTANAS_PEDIDAS = 10
    FALLIDAS = ("2025-03-01", "2025-03-02")
    PROYECTADAS = ("2025-03-03", "2025-03-04")

    def _plan(self, ventana):
        if ventana in self.FALLIDAS:
            return concesiones_versionadas.LoteVacio(f"{ventana}: L1 sostiene lo que L0 ya no trae")
        return (1000, 100)

    def _parar(self, monkeypatch) -> proyeccion.CuotaDeCuarentenaDeRangoExcedida:
        plan_de_ventanas(monkeypatch, self._plan)
        with pytest.raises(proyeccion.CuotaDeCuarentenaDeRangoExcedida) as excinfo:
            # `object()` y no una conexión: `plan_de_ventanas` sustituye
            # todo lo que tocaría la base, así que nunca se usa.
            proyectar(object(), self.DESDE, self.HASTA)  # type: ignore[arg-type]  # `object()` hace de conexión y nunca se usa
        return excinfo.value

    def test_el_mensaje_nombra_la_ventana_en_la_que_se_paro_y_no_otra(self, monkeypatch):
        """El mensaje termina diciendo *"Mírala antes de reanudar"*, así
        que la ventana que nombra es la que el operador va a mirar. Tiene
        que ser la **última confirmada**, que es donde la corrida se paró,
        no la primera: en un rango largo la diferencia no es de un día."""
        error = self._parar(monkeypatch)
        mensaje = str(error)

        assert error.proyectadas == self.PROYECTADAS
        assert "la corrida se para en '2025-03-04'" in mensaje
        # La primera proyectada no sale por ninguna otra ruta del mensaje.
        assert "2025-03-03" not in mensaje

    def test_el_recuento_de_intentadas_cuenta_tambien_las_que_fallaron(self, monkeypatch):
        """Un parte no puede contradecirse a sí mismo: decir *"se
        intentaron 2, de las que 2 fallaron"* mientras publica dos ventanas
        confirmadas, y nombrar como fallidas dos fechas que caen **fuera**
        del intervalo que acaba de publicar como intentado."""
        error = self._parar(monkeypatch)
        mensaje = str(error)

        publicado = re.search(
            r"Se intentaron (\d+) ventana\(s\) \((\d{4}-\d\d-\d\d)\.\.(\d{4}-\d\d-\d\d)\)",
            mensaje,
        )
        assert publicado is not None, mensaje
        cuantas = int(publicado.group(1))
        primera, ultima = publicado.group(2, 3)

        assert cuantas == len(error.proyectadas) + len(error.con_fallo) == 4
        assert (primera, ultima) == ("2025-03-01", "2025-03-04")
        # La propiedad, y no sólo las cifras: ninguna ventana que el
        # mensaje llame fallida puede caer fuera del intervalo que él mismo
        # publica como intentado.
        for fallida in error.con_fallo:
            assert primera <= fallida <= ultima

    def test_el_nombre_de_la_poblacion_se_comprueba_contra_la_aritmetica(self, monkeypatch):
        """**Restricción 5, verificada de verdad.** Las afirmaciones que
        había comparaban la constante consigo misma (`POBLACION_… in
        mensaje`), así que cualquier nombre pasaba -- incluido uno que
        dijese *"de TODO el rango pedido"*, que es justo la lectura que la
        constante existe para impedir.

        Aquí el texto está escrito **a mano** y se comprueba contra la
        aritmética que la función ejecuta: el denominador son las 2
        ventanas que se llegaron a proyectar, no las 10 pedidas ni las 4
        intentadas, y el nombre lleva ese 2 dentro. Si se cambia el
        nombre, este test hay que cambiarlo a mano: ése es el precio de que
        no se compare consigo mismo."""
        error = self._parar(monkeypatch)
        mensaje = str(error)

        # La aritmética: sólo lo proyectado aporta denominador.
        assert error.leidos == 2000
        assert len(error.proyectadas) == 2
        assert len(error.proyectadas) + len(error.con_fallo) == 4  # ni lo intentado

        # Y el texto que la nombra, con su cifra dentro.
        assert (
            "200 de los 2000 registros de organización que L0 sostuvo para las "
            "2 ventana(s) del rango que se llegaron a proyectar en cuarentena "
            "(10.000%)"
        ) in mensaje

    def test_el_parte_parcial_viaja_entero_con_la_excepcion(self, monkeypatch):
        """**El hallazgo mayor de la revisión de dientes**: el bloque que
        traslada el parte a la excepción se podía borrar entero con la
        suite en verde, y lo que el operador leía era `resumen PARCIAL
        (...): None`.

        El parte es el único sitio donde están las filas escritas: el
        mensaje da tasas y ventanas, no `nuevas`. Se compara **entero**
        para que no haya media asignación que pase."""
        error = self._parar(monkeypatch)

        assert error.resumen == {
            "ventanas": 2,
            "leidos": 2000,
            "nuevas": 1800,
            "sin_cambios": 0,
            "corregidas": 0,
            "reparseadas": 0,
            "desplazadas": 0,
            "lapidas": 0,
            "cuarentenados": 200,
            "reabiertas": 0,
            "sustituidas": 0,
            "fallos": 2,
            "ventanas_con_fallo": list(self.FALLIDAS),
            "motivos_de_fallo": {
                ventana: f"LoteVacio: {ventana}: L1 sostiene lo que L0 ya no trae"
                for ventana in self.FALLIDAS
            },
        }

    def test_main_imprime_el_parte_parcial_entero_y_no_la_palabra_None(
        self, monkeypatch, capsys
    ):
        """La mitad operativa del parte: lo que sale por `stdout` tiene que
        poder leerse como el parte, no como la palabra `None`. Se afirma
        sobre `ventanas` y `nuevas`, que `_informar` **no** imprime: la
        línea por ventana no puede sostener este verde."""
        salida_del_sistema = _main_con_plan(
            monkeypatch, self._plan, self.DESDE.isoformat(), self.HASTA.isoformat()
        )
        salida = capsys.readouterr().out

        parte = parte_impreso(salida, "resumen PARCIAL")
        assert parte["ventanas"] == 2
        assert parte["nuevas"] == 1800
        assert parte["leidos"] == 2000
        assert parte["cuarentenados"] == 200
        assert parte["fallos"] == 2
        assert parte["ventanas_con_fallo"] == list(self.FALLIDAS)
        assert salida_del_sistema.code != 0

    def test_main_no_rotula_PARCIAL_un_rango_que_se_intento_entero(self, monkeypatch, capsys):
        """**El borde de la última ventana, atravesando `_main`.** Las dos
        ventanas del rango se intentaron y se confirmaron: el parte es el
        parte **completo** y llamarlo PARCIAL es la misma mentira de rótulo
        del otro lado. Sigue saliendo con código distinto de cero -- el
        rango está sucio --, pero no manda a nadie a reanudar por una
        ventana que no existe."""
        salida_del_sistema = _main_con_plan(
            monkeypatch,
            lambda ventana: (4596, 0) if ventana == "2025-01-01" else (4596, 500),
            "2025-01-01",
            "2025-01-02",
        )
        salida = capsys.readouterr().out

        assert "PARCIAL" not in salida
        parte = parte_impreso(salida, "resumen COMPLETO PERO POR ENCIMA DE LA CUOTA")
        assert parte["ventanas"] == 2
        assert parte["leidos"] == 9192
        assert parte["cuarentenados"] == 500
        assert salida_del_sistema.code != 0
        assert "reanudar por la primera ventana que no se intentó" not in str(
            salida_del_sistema.code
        )

    def test_la_parada_de_corrida_no_se_degrada_a_fallo_de_ventana(self, monkeypatch):
        """**Que esto pare la corrida no puede depender de dónde está
        escrita la llamada.** La guarda se llama fuera del `try` que anota
        fallos de ventana, a propósito; pero si alguien mueve esas líneas
        dentro --o si algún día la lanza `proyectar_ventana`--, un
        `except ErrorIngesta` la convertiría en tres contadores y el bucle
        seguiría. Aquí se lanza desde dentro del `try` y tiene que subir
        igual: la propiedad la sostiene el **tipo**, no la colocación.

        El control positivo de que esto no apaga la anotación de fallos
        está al lado: `test_las_ventanas_que_fallan_no_entran_en_el_denominador`
        y `TestProyectarRangoDeVentanas::test_ventana_fallida_se_anota_y_las_demas_siguen`
        siguen anotando `LoteVacio` ventana a ventana."""

        def plan(ventana):
            return proyeccion.CuotaDeCuarentenaDeRangoExcedida(
                f"{ventana}: lanzada desde dentro del try de la ventana",
                leidos=1000,
                cuarentenados=1000,
                proyectadas=(ventana,),
                sin_intentar=(),
                con_fallo=(),
            )

        plan_de_ventanas(monkeypatch, plan)

        with pytest.raises(proyeccion.CuotaDeCuarentenaDeRangoExcedida):
            proyectar(object(), ENERO, NOCHEVIEJA)


class TestRegistroDeEventos:
    """`proyectar` deja `proyeccion.ventana` por ventana, `proyeccion.rango` al
    final y, cuando algo sale mal, `proyeccion.ventana_fallida` o
    `proyeccion.parada` (diseño 2026-10-20-registro)."""

    def test_un_rango_limpio_deja_una_proyeccion_ventana_por_dia_y_el_rango_en_info(
        self, monkeypatch
    ):
        plan_de_ventanas(monkeypatch, lambda _v: (291, 1))

        with capturado() as eventos:
            proyectar(object(), ENERO, ENERO + timedelta(days=2))

        ventanas = eventos.de("proyeccion.ventana")
        assert [e["ventana"] for e in ventanas] == ["2025-01-01", "2025-01-02", "2025-01-03"]
        assert {e["level"] for e in ventanas} == {"INFO"}
        assert {e["fuente"] for e in ventanas} == {"bdns"}
        assert {(e["leidos"], e["nuevas"], e["cuarentenados"]) for e in ventanas} == {(291, 290, 1)}
        assert eventos.de("proyeccion.ventana_fallida") == []

        (rango,) = eventos.de("proyeccion.rango")
        assert rango["level"] == "INFO"
        assert rango["fuente"] == "bdns"
        assert (rango["desde"], rango["hasta"]) == ("2025-01-01", "2025-01-03")
        assert rango["ventanas"] == 3
        assert rango["fallos"] == 0
        assert rango["leidos"] == 3 * 291

    @pytest.mark.db
    def test_una_ventana_que_falla_deja_su_motivo_en_error_y_el_rango_en_warning(self, conn):
        sembrar_vigente(conn, id_=900000002, fecha_concesion=date(2026, 9, 5), ventana="2026-09-05")
        cargar_fixture_en_l0(conn)
        cargar_taxonomia_instrumentos(conn)

        with capturado() as eventos:
            proyectar(conn, date(2026, 9, 3), date(2026, 9, 5))

        assert [e["ventana"] for e in eventos.de("proyeccion.ventana")] == ["2026-09-03", "2026-09-04"]
        (fallida,) = eventos.de("proyeccion.ventana_fallida")
        assert fallida["level"] == "ERROR"
        assert fallida["fuente"] == "bdns"
        assert fallida["ventana"] == "2026-09-05"
        assert fallida["motivo"] == "LoteVacio"
        assert "error" not in fallida

        (rango,) = eventos.de("proyeccion.rango")
        assert rango["level"] == "WARNING"
        assert rango["fallos"] == 1
        assert rango["ventanas_con_fallo"] == ["2026-09-05"]
        assert "motivos_de_fallo" not in rango

    def test_el_mensaje_de_una_ventana_fallida_se_corta_a_400_caracteres(self, monkeypatch):
        def plan(ventana):
            return concesiones_versionadas.LoteVacio("x" * 1000)

        plan_de_ventanas(monkeypatch, plan)
        with capturado() as eventos:
            resumen = proyectar(object(), ENERO, ENERO)

        (fallida,) = eventos.de("proyeccion.ventana_fallida")
        assert fallida["motivo"] == "LoteVacio"
        assert "error" not in fallida and "x" * 50 not in str(fallida)
        (rango,) = eventos.de("proyeccion.rango")
        assert "motivos_de_fallo" not in rango and "x" * 50 not in str(rango)
        # El mensaje sigue, cortado, en el resumen que devuelve la función.
        mensaje = resumen["motivos_de_fallo"][ENERO.isoformat()]
        assert len(mensaje) == proyeccion.LARGO_DEL_ERROR
        assert mensaje.endswith("x" * 100)

    def test_la_cuota_de_cuarentena_del_rango_deja_proyeccion_parada_en_error(self, monkeypatch):
        plan_de_ventanas(monkeypatch, lambda _v: (4596, 4573))

        with capturado() as eventos:
            with pytest.raises(proyeccion.CuotaDeCuarentenaDeRangoExcedida) as parado:
                proyectar(object(), ENERO, NOCHEVIEJA)

        assert [e["ventana"] for e in eventos.de("proyeccion.ventana")] == [
            "2025-01-01",
            "2025-01-02",
        ]
        (parada,) = eventos.de("proyeccion.parada")
        # El evento no lleva los motivos; el resumen de la excepción sí (T2d).
        assert "motivos_de_fallo" not in parada
        assert "motivos_de_fallo" in parado.value.resumen
        assert parada["level"] == "ERROR"
        assert parada["fuente"] == "bdns"
        assert parada["motivo"] == "CuotaDeCuarentenaDeRangoExcedida"
        assert parada["ventana"] == "2025-01-02"
        assert parada["ventanas"] == 2
        assert parada["leidos"] == 2 * 4596
        # La corrida no llegó al final: no hay parte de rango.
        assert eventos.de("proyeccion.rango") == []
