"""El conductor de la unidad 8, extendido a un rango por la unidad 9:
L0 de documentos -> L1 de contratos.

Sin red: lee lo que `l0_documentos` almacenó. La fixtura entra por el mismo
camino que la usaría un día real.

Las cifras del día de la fixtura (2025-03-12), medidas y no supuestas, porque
casi todo lo de aquí abajo se cuenta contra ellas: **46 anuncios, 29
formalizaciones, 17 sin adjudicación, 0 en cuarentena, 30 contratos**. Y las
del otro día que el manifiesto sostiene (2025-08-15): **1 anuncio, 0
formalizaciones** -- es una licitación, así que el día flojo del BOE ni
siquiera llega a la guarda de día.
"""

from __future__ import annotations

import itertools
import json
import re
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from tests.apoyo.conexiones import dsn_de_la_base
from tests.apoyo.escaner_red import nombres_de_red_importados
from tests.apoyo.registro import capturado

from boe_agent.comandos import proyeccion_boe
from boe_agent.db import contratos, documentos_integros as docs, observaciones_boe
from boe_agent.db.conexion import conectar
from boe_agent.dominio.errores import ErrorIngesta
from boe_agent.parseo import anuncios
from boe_agent.parseo.concesiones import PersonaFisicaEnL1

VENTANA = "2025-03-12"

#: Las tres ventanas con las que se arman los rangos de esta tanda. La del
#: medio es la fixtura; las otras dos son la misma fixtura con los
#: identificadores desplazados, porque `contrato_vigente_unico` es por
#: `(documento_id, lote, adjudicatario)` y no por ventana: el mismo anuncio en dos días daría
#: `sin_cambios` en el segundo y el rango contaría cero contratos nuevos sin
#: que nada estuviera mal.
VENTANA_ANTERIOR = "2025-03-10"
VENTANA_INTERMEDIA = "2025-03-11"

#: Lo que el día de la fixtura produce, medido con `anuncios.parsear` sobre los
#: 46 ficheros comiteados. Está aquí arriba porque varias afirmaciones de esta
#: tanda son aritmética sobre estas cifras y no sobre lo que devuelva la
#: función que se está probando.
FORMALIZACIONES_DEL_DIA = 29
ANUNCIOS_DEL_DIA = 46


@pytest.fixture
def conn(conexion_migrada):
    return conexion_migrada


def _identificadores_del_dia() -> list[str]:
    # Del manifiesto, no de un `glob` por prefijo: `BOE-B-2025-8*` cargaba 43
    # de los 46 del día -- 9001 y 9002 se caían en silencio-- y el test seguía
    # en verde porque nada afirmaba cuántos tenían que entrar.
    manifiesto = json.loads(
        open("tests/fixtures/boe/manifiesto.json", encoding="utf-8").read()
    )
    return list(manifiesto[VENTANA]["guardados"])


def _desplazado(identificador: str, desplazamiento: int) -> str:
    """El mismo anuncio con otro número, para poder meterlo en otra ventana.

    El año se conserva, que es lo que exige
    `l0_documentos_anio_concuerda_con_ventana`: sólo se mueve el ordinal."""
    if not desplazamiento:
        return identificador
    prefijo, numero = identificador.rsplit("-", 1)
    return f"{prefijo}-{int(numero) + desplazamiento}"


def _cargar_l0(
    conn,
    cuantos: int | None = None,
    transformar=None,
    ventana: str = VENTANA,
    desplazamiento: int = 0,
) -> list[str]:
    """Mete los anuncios de la fixtura en L0, como haría la unidad 7.

    Devuelve los identificadores tal y como quedaron almacenados -- con su
    desplazamiento aplicado--, que es lo que hace falta para afirmar cuál salió
    nombrado en un parte de cuarentena."""
    guardados = []
    for identificador in _identificadores_del_dia():
        ruta = f"tests/fixtures/boe/anuncios/{identificador}.xml"
        texto = open(ruta, encoding="utf-8").read()
        if transformar is not None:
            texto = transformar(identificador, texto)
        almacenado = _desplazado(identificador, desplazamiento)
        docs.guardar_documento(
            conn, fuente=docs.FUENTE_BOE, endpoint=docs.ENDPOINT_ANUNCIO,
            ventana=ventana, documento_id=almacenado, contenido=texto,
            source_url=f"https://www.boe.es/diario_boe/xml.php?id={almacenado}",
        )
        guardados.append(almacenado)
        if cuantos is not None and len(guardados) >= cuantos:
            break
    return guardados


def _es_formalizacion(identificador: str, texto: str) -> bool:
    try:
        anuncios.parsear(texto, identificador)
    except anuncios.NoEsUnaFormalizacion:
        return False
    return True


def _romper_formalizaciones(cuantas: int | None):
    """Un `transformar` que rompe la cabecera `Adjudicatarios` de las primeras
    `cuantas` formalizaciones del día (todas si es `None`).

    Rompe **formalizaciones** y no anuncios a secas porque una licitación rota
    sigue siendo una licitación: no adjudica, no se cuarentena, y romperla no
    movería ningún numerador. Contar sobre la población equivocada es
    exactamente el defecto que estas guardas existen para no cometer."""
    return _RomperFormalizaciones(cuantas)


class _RomperFormalizaciones:
    """El `transformar` de `_romper_formalizaciones`; apunta en `rotas` los
    identificadores que rompió."""

    def __init__(self, cuantas: int | None) -> None:
        self.cuantas = cuantas
        self.rotas: list[str] = []

    def __call__(self, identificador: str, texto: str) -> str:
        if self.cuantas is not None and len(self.rotas) >= self.cuantas:
            return texto
        if not _es_formalizacion(identificador, texto):
            return texto
        self.rotas.append(identificador)
        return texto.replace("Adjudicatarios", "Agraciados")


# El día entero de la fixtura (toda formalización rinde al menos un contrato,
# las licitaciones se cuentan aparte, lo que la corrida dice haber escrito es
# lo que L1 tiene) y la cabecera desconocida que va a cuarentena sin tirar el
# día los fija una sola vez la puerta de la unidad 8:
# `tests/bdd/features/unidades/unidad-8-el-parseo-no-pierde-adjudicaciones.feature`.


@pytest.mark.db
class TestLaLineaDeOrdenes:
    """`_main` no lo cubría ningún test, y llevaba un defecto por eso: usaba
    la conexión **después** de cerrarla en el `finally` para nombrar las
    cuarentenas. Sólo se ejecuta cuando hay alguna, que es el camino que nadie
    recorre en verde."""

    def _correr(self, conn, monkeypatch, capsys, ventana=VENTANA):
        monkeypatch.setattr(proyeccion_boe, "abrir", lambda: conn)
        monkeypatch.setattr(proyeccion_boe.sys, "argv",
                            ["proyeccion_boe", ventana])
        codigo: int | str | None = 0
        try:
            proyeccion_boe._main()
        except SystemExit as exc:
            codigo = exc.code
        return codigo, capsys.readouterr()

    def test_un_dia_con_cuarentena_sale_1_y_nombra_cual(self, conn, monkeypatch, capsys):
        def romper(identificador, texto):
            if identificador == "BOE-B-2025-8960":
                return texto.replace("Adjudicatarios", "Agraciados")
            return texto

        _cargar_l0(conn, transformar=romper)
        codigo, salida = self._correr(conn, monkeypatch, capsys)
        assert codigo == 1
        # El identificador, no sólo el número: un número suelto no dice cuál
        # mirar, y es la mutación que este repositorio ha visto sobrevivir.
        assert "BOE-B-2025-8960" in salida.err
        assert "sin_adjudicatarios" in salida.err

    def test_una_ventana_sin_recoger_no_se_confunde_con_un_dia_sin_contratos(
        self, conn, monkeypatch, capsys
    ):
        # Cuarto invariante: `proyectar_ventana` lanza en vez de devolver
        # ceros, que dirían "ese día no tuvo contratos".
        with pytest.raises(VentanaSinDocumentosEsperada):
            self._correr(conn, monkeypatch, capsys, ventana="2099-01-01")


VentanaSinDocumentosEsperada = proyeccion_boe.VentanaSinDocumentos


def _formalizaciones_sin_reflejo(conn) -> tuple:
    """`(numerador, denominador)` de `contratos / formalizaciones de L0 sin
    contrato ni cuarentena` (`0032`, B4)."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT numerador, denominador FROM v_cobertura WHERE libro = 'contratos'"
            " AND figura = 'formalizaciones de L0 sin contrato ni cuarentena'"
            " AND ventana IS NULL"
        )
        return cur.fetchone()


def _formalizaciones_contadas(conn) -> tuple[int, int]:
    """La misma fila contada con el parser: la última observación de cada
    anuncio en L0 que `anuncios.parsear` no rechaza por `NoEsUnaFormalizacion`,
    y de ellas las que no tienen contrato vigente ni cuarentena abierta."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT DISTINCT ON (documento_id) documento_id, contenido FROM l0_documentos"
            " WHERE endpoint = 'anuncio' ORDER BY documento_id, fetched_at DESC"
        )
        formalizaciones = {d for d, texto in cur.fetchall() if _es_formalizacion(d, texto)}
        cur.execute(
            "SELECT documento_id FROM contrato WHERE valid_to IS NULL UNION"
            " SELECT documento_id FROM contrato_cuarentena WHERE resuelta_en IS NULL"
        )
        en_l1 = {d for (d,) in cur.fetchall()}
    return len(formalizaciones - en_l1), len(formalizaciones)


@pytest.mark.db
class TestLasFormalizacionesDeL0SeVenEnL1:
    """B4 de punta a punta (`0032`): un día recogido y sin proyectar deja sus
    formalizaciones sin reflejo; proyectado, ninguna -- también la que el parser
    no entiende, que está en L1 como cuarentena --; y una licitación no cuenta
    nunca, ni en el numerador ni en el denominador."""

    def test_recogido_sin_proyectar_y_proyectado(self, conn):
        _cargar_l0(conn)
        assert _formalizaciones_sin_reflejo(conn) == _formalizaciones_contadas(conn) == (
            FORMALIZACIONES_DEL_DIA, FORMALIZACIONES_DEL_DIA,
        )

        proyeccion_boe.proyectar_ventana(conn, VENTANA)

        assert _formalizaciones_sin_reflejo(conn) == _formalizaciones_contadas(conn) == (
            0, FORMALIZACIONES_DEL_DIA,
        )

    def test_una_formalizacion_en_cuarentena_esta_en_l1(self, conn):
        romper = _romper_formalizaciones(1)
        _cargar_l0(conn, transformar=romper)
        proyeccion_boe.proyectar_ventana(conn, VENTANA)

        (rota,) = romper.rotas
        pendientes = {d for d, _, _ in contratos.cuarentena_pendiente(conn, VENTANA)}
        assert pendientes == {rota}
        assert _formalizaciones_sin_reflejo(conn) == _formalizaciones_contadas(conn) == (
            0, FORMALIZACIONES_DEL_DIA,
        )

    def test_las_licitaciones_no_cuentan(self, conn):
        # Los 46 anuncios del día, con la modalidad de las 29 formalizaciones
        # cambiada a licitación: L0 no está vacío y la fila es 0 de 0.
        licitaciones = 0

        def solo_licitaciones(identificador, texto):
            nonlocal licitaciones
            if _es_formalizacion(identificador, texto):
                return texto.replace("Formalización contrato", "Licitación")
            licitaciones += 1
            return texto

        _cargar_l0(conn, transformar=solo_licitaciones)
        assert licitaciones == ANUNCIOS_DEL_DIA - FORMALIZACIONES_DEL_DIA
        assert _formalizaciones_sin_reflejo(conn) == _formalizaciones_contadas(conn) == (0, 0)


# ---------------------------------------------------------------------------
# La unidad 9: el rango, y las tres guardas de §5.3
# ---------------------------------------------------------------------------


def _rango(**kwargs) -> None:
    """`_verificar_cuota_de_cuarentena_del_rango` con los tres argumentos de
    contexto por defecto, para que cada caso escriba sólo lo que mide."""
    kwargs.setdefault("proyectadas", ("2025-01-01", "2025-01-02"))
    proyeccion_boe._verificar_cuota_de_cuarentena_del_rango(**kwargs)


def _dia(**kwargs) -> None:
    kwargs.setdefault("ventana", "2025-01-01")
    proyeccion_boe._verificar_el_dia_no_se_fue_entero_a_cuarentena(**kwargs)


def _guardas_que_hablan(plan: list[tuple[int, int]]) -> set[str]:
    """Qué guardas llegan a hablar sobre un plan `[(formalizaciones,
    cuarentenados), ...]`, evaluando **todos** los prefijos.

    `proyectar` para en la primera que habla; aquí interesa la pregunta de la
    banda ciega, que es otra: *¿habría hablado alguna en algún momento?* Llama a
    las funciones de verdad y no reimplementa el predicado, que es lo que hace
    que una mutación del umbral o de un suelo se vea desde aquí."""
    hablan: set[str] = set()
    acumulado_f = acumulado_q = 0
    proyectadas: list[str] = []
    for indice, (formalizaciones, cuarentenados) in enumerate(plan):
        ventana = f"2025-01-{indice + 1:02d}"
        proyectadas.append(ventana)
        acumulado_f += formalizaciones
        acumulado_q += cuarentenados
        try:
            proyeccion_boe._verificar_el_dia_no_se_fue_entero_a_cuarentena(
                ventana=ventana,
                formalizaciones=formalizaciones,
                cuarentenados=cuarentenados,
                proyectadas=tuple(proyectadas),
            )
        except proyeccion_boe.DiaEnteroEnCuarentena:
            hablan.add("dia")
        try:
            proyeccion_boe._verificar_cuota_de_cuarentena_del_rango(
                formalizaciones=acumulado_f,
                cuarentenados=acumulado_q,
                proyectadas=tuple(proyectadas),
            )
        except proyeccion_boe.CuotaDeCuarentenaDeRangoExcedida:
            hablan.add("rango")
    return hablan


class TestElUmbralDeRangoEsIntencionDeclarada:
    """**D9-6.** El umbral no se deriva del corpus y estos tests no fingen que
    sí: lo que comprueban es que está donde la intención dice -- por encima de
    lo que el corpus admite, y por tanto no en el 0,05 de BDNS -- y que se
    comporta distinto de sus vecinos: el borde exacto (25 de 100 pasa, 26 para)
    lo separa de cualquier otro valor, porque un umbral que se comporta igual
    que otro sobre toda la población de test no está probado (unidad 6,
    cara 4). La otra mitad de D9-6 -- la guarda informa y no certifica, así
    que un mes que pierde una de cada cinco llega entero al parte -- la mide
    el conductor en
    `TestElRangoAEscalaDeMes::test_un_mes_al_20_por_ciento_llega_entero_al_parte`."""

    def test_no_refuta_lo_que_el_corpus_admite(self):
        """§5.2: 29 formalizaciones con 0 eventos admiten una tasa real de
        hasta **9,81 % al 95 %** y **14,68 % al 99 %**. Un umbral por debajo de
        esas cifras pararía el primer mes por parecerse al único corpus que
        tenemos, y el primer mes ES la medición."""
        assert proyeccion_boe.UMBRAL_CUARENTENA_RANGO_BOE > 0.0981
        assert proyeccion_boe.UMBRAL_CUARENTENA_RANGO_BOE > 0.1468
        # El corpus entero comportándose en su propia cota superior no para
        # nada: 3 de 29 son 10,34 %.
        _rango(formalizaciones=29, cuarentenados=3)

    def test_el_borde_exacto_no_dispara_y_el_siguiente_si(self):
        """La comparación es `<=`, así que la cuarta parte exacta pasa. Un
        `<` en su lugar cambia el veredicto de este caso y sólo de éste."""
        _rango(formalizaciones=100, cuarentenados=25)
        with pytest.raises(proyeccion_boe.CuotaDeCuarentenaDeRangoExcedida):
            _rango(formalizaciones=100, cuarentenados=26)


class TestLosDosSuelosDeLaCuotaDeRango:
    """Los suelos importan tanto como el umbral, y la unidad 6 tiene una banda
    del 33 % entre los suyos que ninguna de sus dos guardas ve. Aquí se
    enumera en vez de suponerse."""

    def test_un_rango_de_una_sola_ventana_no_es_un_rango(self):
        """Primer suelo. Una ventana suelta ya tiene juez --la guarda de día,
        que no lleva suelo-- y sobre un denominador de 1 una tasa por día sólo
        vale 0 % o 100 %."""
        _rango(formalizaciones=100, cuarentenados=90, proyectadas=("2025-01-01",))
        with pytest.raises(proyeccion_boe.CuotaDeCuarentenaDeRangoExcedida):
            _rango(
                formalizaciones=100,
                cuarentenados=90,
                proyectadas=("2025-01-01", "2025-01-02"),
            )

    def test_en_el_suelo_de_formalizaciones_la_cuota_ya_juzga(self):
        """Segundo suelo, y está puesto **donde las dos guardas dejan de
        solaparse**: con el denominador a 1 la única forma de pasar del 25 % es
        `1 de 1`, y eso es un día entero que la guarda de día ya para. A 2 la
        cuota dice algo que la otra no dice."""
        assert proyeccion_boe.MINIMO_DE_FORMALIZACIONES_PARA_JUZGAR_EL_RANGO == 2
        _rango(formalizaciones=1, cuarentenados=1)  # por debajo del suelo
        with pytest.raises(proyeccion_boe.DiaEnteroEnCuarentena):
            _dia(formalizaciones=1, cuarentenados=1)  # y la de día sí habla
        with pytest.raises(proyeccion_boe.CuotaDeCuarentenaDeRangoExcedida):
            _rango(formalizaciones=2, cuarentenados=1)

    def test_entre_los_dos_suelos_no_queda_banda_ciega(self):
        """**La diferencia con la unidad 6, y se enumera.**

        Aquélla declara un hueco medido: tres ventanas de 6 registros con 2 en
        cuarentena cada una son 6 de 18 = 33,33 %, y ni el rango llega a su
        suelo de 20 ni ninguna ventana se acerca al 99,5 %.

        Aquí se barren **todos** los planes de dos y tres ventanas con hasta 4
        formalizaciones por día y cualquier reparto de cuarentena, y se afirma
        que ninguno con tasa por encima del umbral se escapa de las dos
        guardas. Si alguien sube cualquiera de los dos suelos, o el umbral,
        este test nombra el plan exacto que deja de verse."""
        dias_posibles = [(f, q) for f in range(5) for q in range(f + 1)]
        mudos = []
        for cuantas_ventanas in (2, 3):
            for plan in itertools.product(dias_posibles, repeat=cuantas_ventanas):
                total_f = sum(f for f, _ in plan)
                total_q = sum(q for _, q in plan)
                if total_f == 0:
                    continue
                if total_q <= proyeccion_boe.UMBRAL_CUARENTENA_RANGO_BOE * total_f:
                    continue
                if not _guardas_que_hablan(list(plan)):
                    mudos.append(plan)
        assert mudos == [], (
            f"planes por encima del umbral que no ve ninguna guarda: {mudos[:5]}"
        )

    def test_una_ventana_fallida_no_cuenta_para_el_suelo_de_ventanas(self):
        """**Invariante 3 aplicado al otro denominador, el de ventanas.** Una
        ventana que falló no leyó nada: no aporta formalizaciones y tampoco
        aporta *ventana*. Si contara, un rango con un domingo sin edición y una
        sola ventana proyectada sería "dos ventanas" y la cuota juzgaría una
        ventana suelta -- que es exactamente lo que el primer suelo existe para
        no hacer.

        Medido: plegar `con_fallo` dentro de `proyectadas` hace saltar la cuota
        aquí."""
        _rango(
            formalizaciones=29,
            cuarentenados=26,
            proyectadas=("2025-01-02",),
            con_fallo=("2025-01-01",),
        )
        # Y con dos proyectadas de verdad, la misma tasa sí habla.
        with pytest.raises(proyeccion_boe.CuotaDeCuarentenaDeRangoExcedida):
            _rango(
                formalizaciones=29,
                cuarentenados=26,
                proyectadas=("2025-01-02", "2025-01-03"),
                con_fallo=("2025-01-01",),
            )

    def test_el_unico_hueco_de_los_suelos_esta_debajo_del_suelo_de_ventanas(self):
        """Y el hueco que sí queda, declarado en vez de escondido: **una sola
        ventana**. Un día que cuarentena 4 de sus 5 formalizaciones y proyecta
        la quinta no lo ve ninguna de las dos guardas -- la de día porque no se
        fue entero, la de rango porque una ventana no es un rango.

        Es el mismo hueco que la unidad 6 midió (365 corridas de un día se
        escapan enteras) y aquí es **más pequeño**, porque `_main` de una sola
        ventana ya sale con código distinto de cero ante cualquier cuarentena
        -- lo comprueba
        `TestLaLineaDeOrdenes::test_un_dia_con_cuarentena_sale_1_y_nombra_cual`.
        Lo que se escapa es la frase, no el código de salida."""
        assert _guardas_que_hablan([(5, 4)]) == set()
        # La misma tasa en cuanto hay composición de ventanas sí se ve.
        assert "rango" in _guardas_que_hablan([(5, 4), (5, 4)])


class TestLaGuardaDeDiaNoSeDiluyeYNoLlevaSuelo:
    """Primera guarda de §5.3. Es la firma de C-42 a una escala que un día del
    BOE sí alcanza, y **no se puede fundir con la cuota de rango**: aquélla
    acumula y por tanto se diluye -- un día entero perdido al final de un mes
    limpio son 29 de 870, y lo mide el conductor en
    `TestElRangoAEscalaDeMes::test_un_dia_entero_perdido_al_final_de_un_mes_limpio_lo_ve_la_de_dia`.

    Sin suelo de denominador, y es deliberado: un suelo sería escribir "a
    partir de tantas formalizaciones nos importa", y no hay tal cifra. Que un
    día de **una** formalización entera en cuarentena para lo comprueba
    `TestLosDosSuelosDeLaCuotaDeRango::test_en_el_suelo_de_formalizaciones_la_cuota_ya_juzga`."""

    def test_un_dia_sin_formalizaciones_no_se_juzga(self):
        """El cero por vacío no es el cero por roto. 17 de los 46 anuncios del
        día de la fixtura son licitaciones y 2025-08-15 es una entera: sin esta
        rama, un domingo de licitaciones pararía el mes."""
        _dia(formalizaciones=0, cuarentenados=0)

    def test_un_dia_al_que_le_queda_un_contrato_no_para(self):
        """28 de 29 es el 96,55 % y no para: esta guarda mira *entero*, no una
        tasa alta. La tasa alta es asunto de la cuota de rango, que es otra
        guarda con otra población."""
        _dia(formalizaciones=FORMALIZACIONES_DEL_DIA, cuarentenados=28)
        with pytest.raises(proyeccion_boe.DiaEnteroEnCuarentena):
            _dia(formalizaciones=FORMALIZACIONES_DEL_DIA, cuarentenados=29)

    def test_el_mensaje_nombra_la_ventana_su_cifra_y_su_poblacion(self):
        """Invariante 6 en el sitio donde se lee: nunca un porcentaje pelado.
        Y la población es **formalizaciones**, no anuncios -- meter las
        licitaciones en el denominador diluiría la tasa con la mitad del día
        que no puede ir a cuarentena."""
        with pytest.raises(proyeccion_boe.DiaEnteroEnCuarentena) as excinfo:
            _dia(ventana="2025-03-12", formalizaciones=29, cuarentenados=29)

        mensaje = str(excinfo.value)
        assert "2025-03-12" in mensaje
        # **Escrita a mano, no contra la constante.** `assert POBLACION... in
        # mensaje` compara la constante consigo misma: medido, sustituirla por
        # la palabra suelta "formalizaciones" --que no dice de qué día ni de
        # dónde salió el denominador-- dejaba la tanda entera en verde.
        assert (
            "29 de las 29 formalizaciones que L0 sostuvo para la ventana "
            "acabaron en cuarentena"
        ) in mensaje
        assert "100.000%" in mensaje


class TestElMensajeDeLaCuotaDeRango:
    """Invariante 6, y la lección 7 de la unidad 6: la población tiene que
    llevar una cifra o sobrevive a la mutación que la sustituye por una que
    significa lo contrario."""

    def test_lleva_numerador_denominador_porcentaje_umbral_y_poblacion(self):
        with pytest.raises(proyeccion_boe.CuotaDeCuarentenaDeRangoExcedida) as excinfo:
            _rango(
                formalizaciones=40,
                cuarentenados=11,
                proyectadas=("2025-01-01", "2025-01-02"),
                sin_intentar=("2025-01-03",),
            )

        mensaje = str(excinfo.value)
        assert "11" in mensaje
        assert "40" in mensaje
        assert "27.500%" in mensaje  # 11/40, con tres decimales
        assert f"{proyeccion_boe.UMBRAL_CUARENTENA_RANGO_BOE:.1%}" in mensaje

    def test_el_nombre_de_la_poblacion_se_comprueba_contra_la_aritmetica(self):
        """**Escrito a mano y no contra la constante.** Comparar la constante
        consigo misma es cómo la unidad 6 dejó pasar un nombre de población
        falso con la tanda entera en verde: las tres afirmaciones que lo
        miraban no podían contradecirlo.

        La frase entera, tal y como la lee el operador, con la cifra de
        ventanas dentro: si alguien cambia "que se llegaron a proyectar" por
        "de todo el rango pedido", esta afirmación cae."""
        with pytest.raises(proyeccion_boe.CuotaDeCuarentenaDeRangoExcedida) as excinfo:
            _rango(
                formalizaciones=40,
                cuarentenados=11,
                proyectadas=("2025-01-01", "2025-01-02"),
                con_fallo=("2025-01-03",),
            )

        assert (
            "11 de las 40 formalizaciones que L0 sostuvo para las 2 ventana(s) "
            "del rango que se llegaron a proyectar en cuarentena"
        ) in str(excinfo.value)

    def test_las_ventanas_que_fallaron_no_aportan_denominador_y_se_dice(self):
        """**Invariante 3** en el mensaje: una ventana que falló no leyó nada.
        Si no se dijera, la cuota se leería como "del rango" cuando es "de lo
        que se llegó a proyectar"."""
        with pytest.raises(proyeccion_boe.CuotaDeCuarentenaDeRangoExcedida) as excinfo:
            _rango(
                formalizaciones=40,
                cuarentenados=11,
                proyectadas=("2025-01-01", "2025-01-04"),
                con_fallo=("2025-01-02", "2025-01-03"),
            )

        error = excinfo.value
        assert error.formalizaciones == 40
        assert error.con_fallo == ("2025-01-02", "2025-01-03")
        mensaje = str(error)
        assert "2 fallaron (2025-01-02, 2025-01-03)" in mensaje
        assert "las 2 ventana(s) del rango que se llegaron a proyectar" in mensaje


class TestAbortarTerminarEInformarSonTresGuardas:
    """**C-50 de la unidad 6 es una instancia medida de las dos primeras
    fundidas en un mensaje.** Una corrida que se para en la ventana 2 de 31 y
    una que se intentó entera necesitan cosas distintas del operador."""

    def _parada(self, sin_intentar):
        with pytest.raises(proyeccion_boe.CuotaDeCuarentenaDeRangoExcedida) as excinfo:
            _rango(
                formalizaciones=40,
                cuarentenados=30,
                proyectadas=("2025-01-01", "2025-01-02"),
                sin_intentar=sin_intentar,
            )
        return excinfo.value

    def test_una_parada_a_mitad_dice_por_donde_reanudar(self):
        error = self._parada(("2025-01-03", "2025-01-04"))
        assert error.rango_intentado_entero is False
        mensaje = str(error)
        assert "2 ventana(s) NO se han intentado (2025-01-03..2025-01-04)" in mensaje
        assert "Reanuda por 2025-01-03" in mensaje
        assert "El rango no está completo" in mensaje

    def test_un_rango_entero_y_sucio_dice_que_no_hay_nada_que_reanudar(self):
        error = self._parada(())
        assert error.rango_intentado_entero is True
        mensaje = str(error)
        assert "no queda ninguna ventana por intentar" in mensaje
        assert "termina sucio" in mensaje
        assert "Reanuda por" not in mensaje

    def test_los_dos_desenlaces_no_comparten_ni_una_frase_de_las_dos(self):
        """Lo que impide fundirlos: ninguna de las dos frases clave aparece en
        el otro parte. Si alguien unifica el texto, una de las dos cae."""
        parcial = str(self._parada(("2025-01-03",)))
        entero = str(self._parada(()))
        assert "El rango no está completo" not in entero
        assert "termina sucio" not in parcial

    def test_el_mensaje_nombra_la_ventana_en_la_que_se_paro_y_no_otra(self):
        """Lección 6 de la unidad 6: **todo lo que hay entre decidir parar y
        decir por qué sobrevivió a cada mutación que su autor probó**, y una de
        ellas era nombrar una ventana distinta de aquélla en la que la corrida
        se paró. La ventana que para es la última proyectada, no la primera del
        rango, y las dos están en el mismo objeto."""
        with pytest.raises(proyeccion_boe.CuotaDeCuarentenaDeRangoExcedida) as excinfo:
            _rango(
                formalizaciones=40,
                cuarentenados=30,
                proyectadas=("2025-01-05", "2025-01-06", "2025-01-07"),
                sin_intentar=("2025-01-08",),
            )

        mensaje = str(excinfo.value)
        assert "la corrida se para en '2025-01-07'" in mensaje
        assert "se para en '2025-01-05'" not in mensaje

    def test_la_guarda_de_dia_tambien_nombra_su_propia_ventana(self):
        with pytest.raises(proyeccion_boe.DiaEnteroEnCuarentena) as excinfo:
            _dia(
                ventana="2025-01-07",
                formalizaciones=3,
                cuarentenados=3,
                proyectadas=("2025-01-05", "2025-01-06", "2025-01-07"),
            )
        assert "la corrida se para en '2025-01-07'" in str(excinfo.value)

    def test_los_cuatro_rotulos_son_cuatro_textos_distintos(self):
        """Dos guardas por dos desenlaces. Que sean cuatro y no uno es lo que
        deja al operador saber, en la primera línea del parte, si tiene que
        reanudar, mirar la tasa, o mirar un día concreto."""
        rotulos = {
            proyeccion_boe.DiaEnteroEnCuarentena.ROTULO_PARCIAL,
            proyeccion_boe.DiaEnteroEnCuarentena.ROTULO_ENTERO,
            proyeccion_boe.CuotaDeCuarentenaDeRangoExcedida.ROTULO_PARCIAL,
            proyeccion_boe.CuotaDeCuarentenaDeRangoExcedida.ROTULO_ENTERO,
        }
        assert len(rotulos) == 4
        assert all(r.startswith("resumen ") for r in rotulos)


# ---------------------------------------------------------------------------
# El rango a escala de mes y de año, sin Postgres: lo que se mide aquí es el
# conductor (qué se anota, qué para, qué rótulo sale), no el SQL.
# ---------------------------------------------------------------------------


class _ConexionDePapel:
    """La conexión que `_main` abre y cierra cuando el test no quiere
    Postgres. Lo que se prueba con ella es el **rótulo y el parte**, que se
    componen antes y después de cualquier SQL; la mitad que sí toca la base
    está en las clases marcadas `db`."""

    def close(self) -> None:
        pass


def _resultado(ventana: str, formalizaciones: int, cuarentenados: int, parciales: int = 0):
    """Una ventana del plan, con los contadores que las guardas miran y el
    resto coherente: cada formalización que no se cuarentena rinde un contrato,
    que es lo que el día de la fixtura hace (29 formalizaciones -> 30
    contratos, así que uno o más; aquí se toma uno para que la aritmética del
    parte sea comprobable a mano)."""
    return proyeccion_boe.Resultado(
        ventana=ventana,
        documentos=formalizaciones,
        formalizaciones=formalizaciones,
        sin_adjudicacion=0,
        contratos=formalizaciones - cuarentenados,
        sin_cambios=0,
        cuarentenados=cuarentenados,
        parciales=parciales,
    )


def _plan_de_ventanas(monkeypatch, plan: dict) -> None:
    """Sustituye `proyectar_ventana` por el plan: cada ventana devuelve su
    `Resultado` o lanza lo que el plan diga."""

    def falsa(conn, ventana):
        entrada = plan[ventana]
        if isinstance(entrada, BaseException):
            raise entrada
        return entrada

    monkeypatch.setattr(proyeccion_boe, "proyectar_ventana", falsa)
    # El parte de cuarentena lee la base; aquí no hay base. Lo que esta mitad
    # mide es el rótulo, y la otra mitad --que la cuarentena sale nombrada-- la
    # miden las clases `db`.
    monkeypatch.setattr(proyeccion_boe, "cuarentena_del_rango", lambda conn, ventanas: [])


def _main_con_plan(monkeypatch, plan, desde: str, hasta: str) -> SystemExit:
    _plan_de_ventanas(monkeypatch, plan)
    monkeypatch.setattr(proyeccion_boe, "abrir", lambda: _ConexionDePapel())
    monkeypatch.setattr("sys.argv", ["proyeccion_boe", desde, hasta])

    with pytest.raises(SystemExit) as excinfo:
        proyeccion_boe._main()
    return excinfo.value


ENERO = date(2025, 1, 1)
NOCHEVIEJA = date(2025, 12, 31)
DIAS_DE_2025 = 365


def _dias(desde: date, hasta: date) -> list[str]:
    return [d.isoformat() for d in proyeccion_boe.dias_del_rango(desde, hasta)]


class TestUnaVentanaFallidaNoSePliegaComoCero:
    """**Invariante 3**, y la unidad 6 ya encontró la trampa: 364 fallos y una
    ventana limpia dan una cuota del 0 %, y lo que habla ahí es el recuento de
    fallos y el código de salida, no la tasa."""

    def _un_anio_con_una_sola_ventana_buena(self, cuarentenados: int) -> dict:
        limpia = "2025-07-01"
        plan = {
            dia: proyeccion_boe.VentanaSinDocumentos(f"{dia}: no hay anuncios")
            for dia in _dias(ENERO, NOCHEVIEJA)
        }
        plan[limpia] = _resultado(limpia, FORMALIZACIONES_DEL_DIA, cuarentenados)
        return plan

    def test_364_fallos_y_una_ventana_limpia_dan_una_cuota_de_cero(self, monkeypatch):
        """El escenario exacto. La cuota no salta --ni debe--, y el resumen no
        puede leerse como un año proyectado."""
        _plan_de_ventanas(monkeypatch, self._un_anio_con_una_sola_ventana_buena(0))
        resumen = proyeccion_boe.proyectar(_ConexionDePapel(), ENERO, NOCHEVIEJA)

        assert resumen["fallos"] == DIAS_DE_2025 - 1
        assert resumen["ventanas"] == 1
        assert resumen["cuarentenados"] == 0
        assert resumen["formalizaciones"] == FORMALIZACIONES_DEL_DIA
        # La tasa es 0 % y no dice nada: el denominador son 29 de las ~10.600
        # formalizaciones que un año tendría.
        assert resumen["cuarentenados"] == 0 * resumen["formalizaciones"]

    def test_las_364_no_aportan_denominador_y_el_codigo_de_salida_lo_dice(
        self, monkeypatch, capsys
    ):
        """Lo que habla es el recuento de fallos, no la tasa -- y el mensaje de
        salida lo dice con esas palabras, porque "364 ventanas fallaron" sin
        más se lee como un problema de transporte y no como *"la cuota que
        acabas de leer no cubre el año"*."""
        salida = _main_con_plan(
            monkeypatch,
            self._un_anio_con_una_sola_ventana_buena(0),
            ENERO.isoformat(),
            NOCHEVIEJA.isoformat(),
        )
        assert salida.code != 0
        assert "364 de 365 ventanas fallaron" in str(salida)
        assert "NO aportan denominador a ninguna tasa" in str(salida)
        assert "resumen COMPLETO" in capsys.readouterr().out

    def test_una_ventana_fallida_no_adelanta_el_suelo_de_ventanas_del_rango(
        self, monkeypatch
    ):
        """**Invariante 3 en el conductor, no en la guarda**, y es un sitio
        distinto: la guarda recibe `proyectadas` y `con_fallo` por separado,
        pero quien los separa es `proyectar`. Plegar los fallos dentro de
        `proyectadas` en la llamada hace que la cuota juzgue **una sola ventana
        proyectada** creyendo que son dos.

        El caso que lo separa: un domingo sin edición, un lunes con 10 de 29
        (34,5 %) y un martes limpio. Bien contado el rango termina --10 de 58 es
        el 17,2 %--; mal contado se para el lunes, y el operador va a buscar un
        problema de parseo donde hay un domingo."""
        dias = _dias(date(2025, 1, 1), date(2025, 1, 3))
        plan = {
            dias[0]: proyeccion_boe.VentanaSinDocumentos("domingo sin edición"),
            dias[1]: _resultado(dias[1], FORMALIZACIONES_DEL_DIA, 10),
            dias[2]: _resultado(dias[2], FORMALIZACIONES_DEL_DIA, 0),
        }
        _plan_de_ventanas(monkeypatch, plan)
        resumen = proyeccion_boe.proyectar(
            _ConexionDePapel(), date(2025, 1, 1), date(2025, 1, 3)
        )

        assert resumen["fallos"] == 1
        assert resumen["ventanas"] == 2
        assert resumen["cuarentenados"] == 10
        assert resumen["formalizaciones"] == 2 * FORMALIZACIONES_DEL_DIA

    def test_una_sola_ventana_sucia_entre_364_fallos_la_ve_la_guarda_de_dia(
        self, monkeypatch
    ):
        """Y el complemento: si esa única ventana se fue entera a cuarentena,
        la cuota de rango sigue sin poder hablar --una ventana no es un
        rango-- y quien habla es la guarda de día, que no lleva suelo."""
        _plan_de_ventanas(
            monkeypatch,
            self._un_anio_con_una_sola_ventana_buena(FORMALIZACIONES_DEL_DIA),
        )
        with pytest.raises(proyeccion_boe.DiaEnteroEnCuarentena) as excinfo:
            proyeccion_boe.proyectar(_ConexionDePapel(), ENERO, NOCHEVIEJA)

        assert excinfo.value.proyectadas == ("2025-07-01",)
        assert len(excinfo.value.con_fallo) == 181  # las de enero a junio


class TestElRangoAEscalaDeMes:
    """El mes de D9-1, con las cifras del día de la fixtura: 31 ventanas de 29
    formalizaciones."""

    def _mes(self, cuarentenados_por_dia) -> dict:
        dias = _dias(date(2025, 1, 1), date(2025, 1, 31))
        return {
            dia: _resultado(dia, FORMALIZACIONES_DEL_DIA, cuarentenados_por_dia(indice))
            for indice, dia in enumerate(dias)
        }

    def test_un_mes_limpio_se_proyecta_entero(self, monkeypatch):
        _plan_de_ventanas(monkeypatch, self._mes(lambda i: 0))
        resumen = proyeccion_boe.proyectar(
            _ConexionDePapel(), date(2025, 1, 1), date(2025, 1, 31)
        )
        assert resumen["ventanas"] == 31
        assert resumen["formalizaciones"] == 31 * FORMALIZACIONES_DEL_DIA
        assert resumen["cuarentenados"] == 0

    def test_un_mes_al_20_por_ciento_llega_entero_al_parte(self, monkeypatch):
        """D9-6 dicho en la escala en la que importa: **el mes es la
        medición**, así que un mes que pierda una de cada cinco
        formalizaciones tiene que producir su cifra, no una parada."""
        _plan_de_ventanas(monkeypatch, self._mes(lambda i: 5))  # 5/29 = 17,2 %
        resumen = proyeccion_boe.proyectar(
            _ConexionDePapel(), date(2025, 1, 1), date(2025, 1, 31)
        )
        assert resumen["ventanas"] == 31
        assert resumen["cuarentenados"] == 155

    def test_un_mes_al_41_por_ciento_se_para_en_la_ventana_2_de_31(self, monkeypatch):
        """12 de 29 es el 41,4 %. La ventana 1 no se juzga --una ventana no es
        un rango--; en la 2 la cuota habla, y quedan 29 sin intentar."""
        _plan_de_ventanas(monkeypatch, self._mes(lambda i: 12))
        with pytest.raises(proyeccion_boe.CuotaDeCuarentenaDeRangoExcedida) as excinfo:
            proyeccion_boe.proyectar(
                _ConexionDePapel(), date(2025, 1, 1), date(2025, 1, 31)
            )

        error = excinfo.value
        assert error.proyectadas == ("2025-01-01", "2025-01-02")
        assert len(error.sin_intentar) == 29
        assert error.sin_intentar[0] == "2025-01-03"
        assert error.formalizaciones == 2 * FORMALIZACIONES_DEL_DIA
        assert error.cuarentenados == 24

    def test_un_dia_entero_perdido_al_final_de_un_mes_limpio_lo_ve_la_de_dia(
        self, monkeypatch
    ):
        """29 de 870 son el 3,33 %: la cuota de rango no lo ve **nunca**. Es el
        caso que justifica que sean dos guardas, medido sobre el mes entero y
        no sobre la aritmética suelta."""
        plan = self._mes(lambda i: FORMALIZACIONES_DEL_DIA if i == 29 else 0)
        _plan_de_ventanas(monkeypatch, plan)
        with pytest.raises(proyeccion_boe.DiaEnteroEnCuarentena) as excinfo:
            proyeccion_boe.proyectar(
                _ConexionDePapel(), date(2025, 1, 1), date(2025, 1, 31)
            )

        error = excinfo.value
        assert error.proyectadas[-1] == "2025-01-30"
        assert error.sin_intentar == ("2025-01-31",)
        # Y la cuota, con esos mismos acumulados, calla.
        proyeccion_boe._verificar_cuota_de_cuarentena_del_rango(
            formalizaciones=30 * FORMALIZACIONES_DEL_DIA,
            cuarentenados=FORMALIZACIONES_DEL_DIA,
            proyectadas=error.proyectadas,
        )

    def test_la_cuota_se_evalua_por_prefijos_y_eso_es_la_decision(self, monkeypatch):
        """Evaluar después de cada ventana es evaluar cada prefijo, y el rango
        entero es uno de ellos. El precio, que se declara: **el mismo conjunto
        de ventanas da veredicto distinto según el orden**.

        Diez días al 90 % al principio del mes paran en el segundo; los mismos
        diez al final quedan diluidos por los veintiún días limpios de delante
        (261 de 899 = 29 %)... y también paran. Con el umbral en 0,25 hace
        falta bajar el reparto para que el orden decida: cinco días al 90 %
        primero paran, y al final no (130 de 899 = 14,5 %)."""
        sucios = 5
        limpio_primero = self._mes(lambda i: 26 if i >= 31 - sucios else 0)
        resumen = None

        _plan_de_ventanas(monkeypatch, limpio_primero)
        resumen = proyeccion_boe.proyectar(
            _ConexionDePapel(), date(2025, 1, 1), date(2025, 1, 31)
        )
        assert resumen["ventanas"] == 31
        assert resumen["cuarentenados"] == 5 * 26

        sucio_primero = self._mes(lambda i: 26 if i < sucios else 0)
        _plan_de_ventanas(monkeypatch, sucio_primero)
        with pytest.raises(proyeccion_boe.CuotaDeCuarentenaDeRangoExcedida) as excinfo:
            proyeccion_boe.proyectar(
                _ConexionDePapel(), date(2025, 1, 1), date(2025, 1, 31)
            )
        assert excinfo.value.proyectadas == ("2025-01-01", "2025-01-02")


class TestElParteDeUnaCorridaParada:
    """Lo que `_main` imprime, que es lo único que un operador ve."""

    def _mes_que_para_en_la_2(self) -> dict:
        dias = _dias(date(2025, 1, 1), date(2025, 1, 31))
        return {dia: _resultado(dia, FORMALIZACIONES_DEL_DIA, 12) for dia in dias}

    def test_el_parte_parcial_viaja_entero_con_la_excepcion(self, monkeypatch):
        _plan_de_ventanas(monkeypatch, self._mes_que_para_en_la_2())
        with pytest.raises(proyeccion_boe.CuotaDeCuarentenaDeRangoExcedida) as excinfo:
            proyeccion_boe.proyectar(
                _ConexionDePapel(), date(2025, 1, 1), date(2025, 1, 31)
            )

        parte = excinfo.value.resumen
        assert parte is not None
        assert parte["ventanas"] == 2
        assert parte["cuarentenados"] == 24
        assert parte["formalizaciones"] == 58

    def test_main_imprime_el_parte_parcial_entero_y_no_la_palabra_None(
        self, monkeypatch, capsys
    ):
        """Medido en la unidad 6: el bloque que compone el parte se podía
        borrar entero con la suite en verde, y la corrida parada imprimía la
        palabra `None`."""
        salida = _main_con_plan(
            monkeypatch, self._mes_que_para_en_la_2(), "2025-01-01", "2025-01-31"
        )
        impreso = capsys.readouterr().out
        assert salida.code != 0
        assert "None" not in impreso
        assert "'ventanas': 2" in impreso
        assert "'cuarentenados': 24" in impreso

    def test_main_rotula_PARCIAL_una_corrida_parada_a_mitad(self, monkeypatch, capsys):
        _main_con_plan(
            monkeypatch, self._mes_que_para_en_la_2(), "2025-01-01", "2025-01-31"
        )
        impreso = capsys.readouterr().out
        assert proyeccion_boe.CuotaDeCuarentenaDeRangoExcedida.ROTULO_PARCIAL in impreso
        assert "COMPLETO" not in impreso

    def test_main_no_rotula_PARCIAL_un_rango_que_se_intento_entero(
        self, monkeypatch, capsys
    ):
        """La cuota salta en la última ventana: no hay nada que reanudar, y
        llamarlo PARCIAL manda al operador a buscar una ventana que no existe.
        Es C-50 de la unidad 6, en el sitio donde se lee."""
        dias = _dias(date(2025, 1, 1), date(2025, 1, 3))
        plan = {dia: _resultado(dia, FORMALIZACIONES_DEL_DIA, 0) for dia in dias}
        plan[dias[-1]] = _resultado(dias[-1], FORMALIZACIONES_DEL_DIA, 28)

        _main_con_plan(monkeypatch, plan, dias[0], dias[-1])
        impreso = capsys.readouterr().out
        assert proyeccion_boe.CuotaDeCuarentenaDeRangoExcedida.ROTULO_ENTERO in impreso
        assert "PARCIAL" not in impreso

    def test_los_dos_rotulos_de_las_dos_guardas_salen_distintos_de_main(
        self, monkeypatch, capsys
    ):
        """**Abortar por un día entero y abortar por la cuota no son la misma
        parada**, y el operador tiene que saber cuál mirar sin leerse el
        párrafo."""
        dias = _dias(date(2025, 1, 1), date(2025, 1, 5))
        por_dia = {dia: _resultado(dia, FORMALIZACIONES_DEL_DIA, 0) for dia in dias}
        por_dia[dias[1]] = _resultado(dias[1], FORMALIZACIONES_DEL_DIA, 29)
        _main_con_plan(monkeypatch, por_dia, dias[0], dias[-1])
        salida_dia = capsys.readouterr().out

        por_cuota = {dia: _resultado(dia, FORMALIZACIONES_DEL_DIA, 12) for dia in dias}
        _main_con_plan(monkeypatch, por_cuota, dias[0], dias[-1])
        salida_cuota = capsys.readouterr().out

        assert proyeccion_boe.DiaEnteroEnCuarentena.ROTULO_PARCIAL in salida_dia
        assert proyeccion_boe.CuotaDeCuarentenaDeRangoExcedida.ROTULO_PARCIAL in salida_cuota
        assert salida_dia.splitlines()[-1] != salida_cuota.splitlines()[-1]

    def test_un_rango_limpio_sale_con_cero_y_lo_dice(self, monkeypatch, capsys):
        """El tercer desenlace, y el que no puede confundirse con los otros
        dos: ninguna guarda habló."""
        dias = _dias(date(2025, 1, 1), date(2025, 1, 5))
        plan = {dia: _resultado(dia, FORMALIZACIONES_DEL_DIA, 0) for dia in dias}
        _plan_de_ventanas(monkeypatch, plan)
        monkeypatch.setattr(proyeccion_boe, "abrir", lambda: _ConexionDePapel())
        monkeypatch.setattr("sys.argv", ["proyeccion_boe", dias[0], dias[-1]])

        proyeccion_boe._main()  # no sale con SystemExit ninguno

        impreso = capsys.readouterr().out
        assert "ninguna guarda lo paró" in impreso
        assert "PARCIAL" not in impreso and "SUCIO" not in impreso

    def test_un_rango_que_termina_con_cuarentena_bajo_la_cuota_no_sale_limpio(
        self, monkeypatch, capsys
    ):
        """**La tercera guarda: informar.** El mes es la medición, así que una
        tasa por debajo de la cuota no para la corrida -- pero tampoco sale con
        cero, porque un rango con cuarentena no es un rango limpio."""
        dias = _dias(date(2025, 1, 1), date(2025, 1, 5))
        plan = {dia: _resultado(dia, FORMALIZACIONES_DEL_DIA, 2) for dia in dias}
        salida = _main_con_plan(monkeypatch, plan, dias[0], dias[-1])

        assert salida.code != 0
        assert "10 de las 145" in str(salida)
        assert "por debajo de la cuota" in str(salida)
        assert "ninguna guarda lo paró" in capsys.readouterr().out


class TestLaParadaNoSeDegradaAFalloDeVentana:
    """Las dos paradas y la restricción del propietario suben en crudo. La
    unidad 6 midió lo que pasa si no: lanzadas desde dentro del `try` que
    anota, el final de una corrida se convertía en tres contadores y el bucle
    seguía."""

    def test_un_error_no_previsto_aborta_la_corrida_en_vez_de_contarse(
        self, monkeypatch
    ):
        """Un `ErrorIngesta` que nadie ha escrito todavía **aborta**, no se
        cuenta como "día procesado": lo que se anota es una lista blanca, y
        una lista negra sólo prohíbe los nombres que alguien previó."""

        class ErrorQueNadieHaPrevisto(ErrorIngesta):
            pass

        dias = _dias(date(2025, 1, 1), date(2025, 1, 5))
        plan = {dia: _resultado(dia, FORMALIZACIONES_DEL_DIA, 0) for dia in dias}
        plan[dias[1]] = ErrorQueNadieHaPrevisto("algo nuevo")
        _plan_de_ventanas(monkeypatch, plan)

        with pytest.raises(ErrorQueNadieHaPrevisto):
            proyeccion_boe.proyectar(_ConexionDePapel(), date(2025, 1, 1), date(2025, 1, 5))

    def test_un_dia_sin_recoger_si_se_anota_y_el_rango_sigue(self, monkeypatch):
        """El domingo sin edición es la razón: un mes los trae por diseño, y
        matar los otros treinta días por uno sería desproporcionado."""
        dias = _dias(date(2025, 1, 1), date(2025, 1, 5))
        plan = {dia: _resultado(dia, FORMALIZACIONES_DEL_DIA, 0) for dia in dias}
        plan[dias[1]] = proyeccion_boe.VentanaSinDocumentos("no hay anuncios")
        _plan_de_ventanas(monkeypatch, plan)

        resumen = proyeccion_boe.proyectar(
            _ConexionDePapel(), date(2025, 1, 1), date(2025, 1, 5)
        )
        assert resumen["fallos"] == 1
        assert resumen["ventanas_con_fallo"] == [dias[1]]
        assert resumen["motivos_de_fallo"][dias[1]].startswith("VentanaSinDocumentos: ")
        assert resumen["ventanas"] == 4


class TestPersonaFisicaEnL1EsUnAbortoYNuncaUnContador:
    """**La restricción vinculante del propietario, atravesando el camino de
    rango.** Una fila en cuarentena sigue siendo persistencia, así que
    convertirla en un contador de un parte es exactamente lo que no puede
    pasar. Y el riesgo es concreto: `PersonaFisicaEnL1` **es** un
    `ErrorIngesta`, así que un `except ErrorIngesta` de rango se la tragaría."""

    def test_sigue_subiendo_aunque_alguien_ensanche_la_lista_blanca(self, monkeypatch):
        """**Por qué la redundancia no es cosmética.** `_FALLOS_DE_VENTANA` es
        hoy una lista blanca de dos, y con ella `except _NO_SE_ANOTA: raise` no
        tiene dientes -- borrarlo no pone nada en rojo, medido. Los tiene el
        día que alguien ensancha la lista blanca, que es el movimiento que un
        `except ErrorIngesta` inocente hace.

        Así que se simula el ensanche aquí: con la lista blanca en
        `ErrorIngesta`, la restricción del propietario tiene que seguir
        subiendo en crudo. Lo que la sostiene es el tipo y el orden de los dos
        `except`, no que nadie toque la lista."""
        monkeypatch.setattr(proyeccion_boe, "_FALLOS_DE_VENTANA", (ErrorIngesta,))
        dias = _dias(date(2025, 1, 1), date(2025, 1, 5))
        plan = {dia: _resultado(dia, FORMALIZACIONES_DEL_DIA, 0) for dia in dias}
        plan[dias[2]] = PersonaFisicaEnL1("****6112*: máscara en L1")
        _plan_de_ventanas(monkeypatch, plan)

        with pytest.raises(PersonaFisicaEnL1):
            proyeccion_boe.proyectar(
                _ConexionDePapel(), date(2025, 1, 1), date(2025, 1, 5)
            )

    def test_no_se_anota_como_fallo_ni_deja_resumen_que_leer(self, monkeypatch):
        """No hay parte: la corrida no termina. Si alguien la anotase, el rango
        seguiría y saldría un resumen con `fallos: 1` -- la restricción
        convertida en un contador."""
        dias = _dias(date(2025, 1, 1), date(2025, 1, 5))
        plan = {dia: _resultado(dia, FORMALIZACIONES_DEL_DIA, 0) for dia in dias}
        plan[dias[2]] = PersonaFisicaEnL1("****6112*: máscara en L1")
        _plan_de_ventanas(monkeypatch, plan)

        vistas = []
        with pytest.raises(PersonaFisicaEnL1):
            proyeccion_boe.proyectar(
                _ConexionDePapel(),
                date(2025, 1, 1),
                date(2025, 1, 5),
                al_completar=vistas.append,
            )
        # Se paró en la tercera: las dos de antes sí se proyectaron, las dos de
        # después no se intentaron.
        assert [r.ventana for r in vistas] == dias[:2]


class TestSinRedEstructural:
    """**Cero peticiones, nunca**, y medido en vez de prometido. La unidad 4
    tiene el equivalente para `comandos.proyeccion`. Desde T2d el camino del BOE
    carga `comandos.proyeccion` (por `_campos_del_evento`) y con él
    `fuentes.bdns`, pero ni `httpx` ni la capa de red: lo mide el test de abajo."""

    PROHIBIDOS = ("httpx", "boe_agent.red.cliente", "boe_agent.red", "boe_agent.fuentes.boe")

    def test_el_modulo_no_importa_httpx_ni_el_cliente(self):
        """Con el escáner compartido (`tests/apoyo/escaner_red.py`), el mismo
        que usa `tests/comandos/test_proyeccion.py`. El recorrido propio que
        había aquí sólo buscaba `httpx` y el prefijo `boe_agent.red` en los
        módulos importados: dejaba pasar `import socket`, `import http.client`
        y `from boe_agent import red`."""
        codigo_fuente = Path(proyeccion_boe.__file__).read_text(encoding="utf-8")
        assert nombres_de_red_importados(codigo_fuente) == []

    def test_importar_el_modulo_no_carga_httpx_ni_la_capa_de_red(self):
        """Lo que `ast.parse` no puede ver: qué carga Python de verdad. Se mide
        en un intérprete limpio, no en el proceso de pytest, que para cuando
        llega aquí ya ha importado media librería del proyecto por otras
        razones.

        `comandos.proyeccion` tiene este mismo test (fue un `xfail(strict=True)`
        hasta el 2026-10-14). Si alguien introduce `httpx` o la capa de red en
        el camino del BOE, esto se pone en rojo."""
        import subprocess
        import sys as _sys

        codigo = (
            "import sys\n"
            "import boe_agent.comandos.proyeccion_boe\n"
            "print(','.join(sorted(m for m in "
            f"{self.PROHIBIDOS!r} if m in sys.modules)))\n"
        )
        resultado = subprocess.run(
            [_sys.executable, "-c", codigo], capture_output=True, text=True, timeout=60
        )
        assert resultado.returncode == 0, resultado.stderr
        assert resultado.stdout.strip() == "", (
            f"módulos de red cargados: {resultado.stdout.strip()}"
        )

    def test_ninguna_funcion_declara_un_parametro_cliente(self):
        import inspect

        for nombre, objeto in vars(proyeccion_boe).items():
            if not inspect.isfunction(objeto):
                continue
            parametros = inspect.signature(objeto).parameters
            assert "cliente" not in parametros, nombre


# ---------------------------------------------------------------------------
# El rango contra Postgres y contra los 46 anuncios comiteados
# ---------------------------------------------------------------------------

#: Las tres ventanas del rango de estas pruebas, con el desplazamiento que
#: hace único a cada anuncio. 2025-03-12 se queda con los identificadores de
#: la fixtura para que las afirmaciones que los nombran sigan leyéndose.
RANGO = (
    (VENTANA_ANTERIOR, 100_000),
    (VENTANA_INTERMEDIA, 200_000),
    (VENTANA, 0),
)
RANGO_DESDE = date.fromisoformat(VENTANA_ANTERIOR)
RANGO_HASTA = date.fromisoformat(VENTANA)


def _cargar_rango(conn, rotas_por_ventana: dict | None = None) -> dict[str, list[str]]:
    """Las tres ventanas en L0. `rotas_por_ventana` dice cuántas
    formalizaciones se rompen en cada una (`None` = todas).

    Devuelve, por ventana, los identificadores rotos **ya desplazados**: es lo
    que hace falta para afirmar que el parte de cuarentena nombra justo ésos, y
    hay que recogerlo antes de correr `_main`, que cierra la conexión."""
    rotas_por_ventana = rotas_por_ventana or {}
    rotas = {}
    for ventana, desplazamiento in RANGO:
        transformar = None
        if ventana in rotas_por_ventana:
            transformar = _romper_formalizaciones(rotas_por_ventana[ventana])
        _cargar_l0(
            conn, transformar=transformar, ventana=ventana,
            desplazamiento=desplazamiento,
        )
        if transformar is not None:
            rotas[ventana] = [
                _desplazado(identificador, desplazamiento)
                for identificador in transformar.rotas
            ]
    return rotas


def _romper_arreglar_y_volver_a_romper(conn, monkeypatch, **kwargs) -> dict:
    """Tres pasadas sobre las mismas coordenadas de L0: rota, arreglada y rota
    otra vez. Devuelve el resumen de la tercera.

    Es el camino por el que hoy se llega a una reapertura, y no es
    hipotético: volver al parser de antes --revertir el bump de
    `PARSER_VERSION`, correr un `checkout` anterior-- rompe otra vez los
    mismos anuncios sobre la misma observación, que es un grano ya resuelto.
    `marcar_cuarentena_resuelta` cierra por `(ventana, documento_id)`, más
    grueso que el grano, así que la pasada arreglada cierra la fila que dejó
    la rota."""
    _cargar_rango(conn, {VENTANA: 3})
    proyeccion_boe.proyectar(conn, RANGO_DESDE, RANGO_HASTA, **kwargs)
    parsear_original = anuncios.parsear
    monkeypatch.setattr(
        proyeccion_boe.anuncios,
        "parsear",
        lambda texto, documento_id: parsear_original(
            texto.replace("Agraciados", "Adjudicatarios"), documento_id
        ),
    )
    arreglada = proyeccion_boe.proyectar(conn, RANGO_DESDE, RANGO_HASTA, **kwargs)
    assert arreglada["resueltas"] == 3

    monkeypatch.undo()
    return proyeccion_boe.proyectar(conn, RANGO_DESDE, RANGO_HASTA, **kwargs)


@pytest.mark.db
class TestUnRangoDeVerdad:
    def test_tres_ventanas_limpias_se_proyectan_enteras(self, conn):
        _cargar_rango(conn)
        resumen = proyeccion_boe.proyectar(conn, RANGO_DESDE, RANGO_HASTA)

        assert resumen["ventanas"] == 3
        assert resumen["fallos"] == 0
        assert resumen["documentos"] == 3 * ANUNCIOS_DEL_DIA
        assert resumen["formalizaciones"] == 3 * FORMALIZACIONES_DEL_DIA
        assert resumen["cuarentenados"] == 0
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM contrato WHERE valid_to IS NULL")
            assert cur.fetchone()[0] == resumen["contratos"]

    def test_la_segunda_pasada_del_rango_no_escribe_nada(self, conn):
        """Re-ejecutable, que es la mitad barata de D9-7: L0 guarda los bytes,
        así que volver a proyectar el mes entero tiene que ser seguro."""
        _cargar_rango(conn)
        proyeccion_boe.proyectar(conn, RANGO_DESDE, RANGO_HASTA)
        with conn.cursor() as cur:
            cur.execute("SELECT count(*), max(ingested_at) FROM contrato")
            antes = cur.fetchone()

        resumen = proyeccion_boe.proyectar(conn, RANGO_DESDE, RANGO_HASTA)

        with conn.cursor() as cur:
            cur.execute("SELECT count(*), max(ingested_at) FROM contrato")
            assert cur.fetchone() == antes
        assert resumen["sin_cambios"] == resumen["contratos"]

    def test_un_dia_que_no_se_recogio_se_anota_y_el_rango_sigue(self, conn):
        """El domingo sin edición, que un mes trae por diseño. Y **no aporta
        denominador**: las formalizaciones del resumen son las de las dos
        ventanas que sí se proyectaron."""
        _cargar_l0(conn, ventana=VENTANA_ANTERIOR, desplazamiento=100_000)
        _cargar_l0(conn, ventana=VENTANA, desplazamiento=0)

        resumen = proyeccion_boe.proyectar(conn, RANGO_DESDE, RANGO_HASTA)

        assert resumen["fallos"] == 1
        assert resumen["ventanas_con_fallo"] == [VENTANA_INTERMEDIA]
        assert resumen["ventanas"] == 2
        assert resumen["formalizaciones"] == 2 * FORMALIZACIONES_DEL_DIA

    def test_un_rango_al_reves_lanza(self, conn):
        with pytest.raises(ValueError):
            proyeccion_boe.proyectar(conn, RANGO_HASTA, RANGO_DESDE)


@pytest.mark.db
class TestLasDosGuardasSobrePoblacionReal:
    """Las mismas guardas que la aritmética pura prueba, contra los 46
    anuncios comiteados: una guarda a la que no llega población real es una
    rama que lo pasa todo sin existir."""

    def test_un_dia_entero_en_cuarentena_para_el_rango_en_su_primera_ventana(self, conn):
        _cargar_rango(conn, {VENTANA_ANTERIOR: None})

        with pytest.raises(proyeccion_boe.DiaEnteroEnCuarentena) as excinfo:
            proyeccion_boe.proyectar(conn, RANGO_DESDE, RANGO_HASTA)

        error = excinfo.value
        assert error.formalizaciones == FORMALIZACIONES_DEL_DIA
        assert error.cuarentenados == FORMALIZACIONES_DEL_DIA
        assert error.proyectadas == (VENTANA_ANTERIOR,)
        assert error.sin_intentar == (VENTANA_INTERMEDIA, VENTANA)
        assert error.rango_intentado_entero is False

    def test_un_dia_entero_en_cuarentena_llamado_solo_para_con_su_resumen_y_sus_filas(
        self, conn, dsn_contenedor
    ):
        """Diseño T1 §2.10: para BOE, un día entero en cuarentena lanza
        `DiaEnteroEnCuarentena` con su `resumen`, y sus filas de cuarentena
        ya están confirmadas. La proyección programada de T2 llama un día por
        vez y lee de aquí la causa y lo escrito."""
        _cargar_rango(conn, {VENTANA_ANTERIOR: None})

        with pytest.raises(proyeccion_boe.DiaEnteroEnCuarentena) as excinfo:
            proyeccion_boe.proyectar(conn, RANGO_DESDE, RANGO_DESDE)

        assert excinfo.value.rango_intentado_entero is True
        assert excinfo.value.resumen["contratos"] == 0
        # Confirmadas: las ve otra conexión, que no comparte la transacción.
        otra = conectar(dsn_de_la_base(dsn_contenedor, conn.info.dbname))
        try:
            with otra.cursor() as cur:
                cur.execute(
                    "SELECT count(*) FROM contrato_cuarentena WHERE resuelta_en IS NULL"
                )
                assert cur.fetchone()[0] == FORMALIZACIONES_DEL_DIA
        finally:
            otra.close()

    def test_y_las_dos_ventanas_que_no_se_intentaron_no_tienen_ni_un_contrato(self, conn):
        """Lo que la guarda **sí** puede hacer: dejar de escribir. Lo que no
        puede es deshacer, y por eso la cuarentena del primer día sigue ahí --
        es el camino de vuelta desde L0."""
        _cargar_rango(conn, {VENTANA_ANTERIOR: None})
        with pytest.raises(proyeccion_boe.DiaEnteroEnCuarentena):
            proyeccion_boe.proyectar(conn, RANGO_DESDE, RANGO_HASTA)

        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM contrato")
            assert cur.fetchone()[0] == 0
            cur.execute("SELECT count(*) FROM contrato_cuarentena WHERE resuelta_en IS NULL")
            assert cur.fetchone()[0] == FORMALIZACIONES_DEL_DIA

    def test_la_cuota_de_rango_para_en_la_segunda_ventana_y_no_en_la_primera(self, conn):
        """12 de 29 es el 41,4 %: por encima del 25 %, pero la primera ventana
        no se juzga --una ventana no es un rango--. En la segunda, 24 de 58."""
        _cargar_rango(conn, {VENTANA_ANTERIOR: 12, VENTANA_INTERMEDIA: 12})

        with pytest.raises(proyeccion_boe.CuotaDeCuarentenaDeRangoExcedida) as excinfo:
            proyeccion_boe.proyectar(conn, RANGO_DESDE, RANGO_HASTA)

        error = excinfo.value
        assert error.proyectadas == (VENTANA_ANTERIOR, VENTANA_INTERMEDIA)
        assert error.sin_intentar == (VENTANA,)
        assert error.formalizaciones == 2 * FORMALIZACIONES_DEL_DIA
        assert error.cuarentenados == 24
        assert "24 de las 58 formalizaciones" in str(error)

    def test_control_positivo_seis_de_29_por_dia_no_para_nada(self, conn):
        """20,7 % por día: por debajo de la cuota, así que el rango llega
        entero al parte. **El mes es la medición** y una guarda que parase aquí
        impediría medirlo."""
        _cargar_rango(conn, {v: 6 for v, _ in RANGO})
        resumen = proyeccion_boe.proyectar(conn, RANGO_DESDE, RANGO_HASTA)

        assert resumen["ventanas"] == 3
        assert resumen["cuarentenados"] == 18
        assert resumen["formalizaciones"] == 3 * FORMALIZACIONES_DEL_DIA


class TestElConductorAtiendeElDesenlaceQueLeDevuelven:
    """Sin base de datos: la aritmética de un contador que en BDNS estuvo
    tirado durante una unidad entera."""

    def test_solo_la_reapertura_cuenta_como_reapertura(self):
        assert proyeccion_boe._contar_reabierta(contratos.CUARENTENA_REABIERTA) == 1
        assert proyeccion_boe._contar_reabierta(contratos.CUARENTENA_NUEVA) == 0
        assert proyeccion_boe._contar_reabierta(contratos.CUARENTENA_REPLAY) == 0

    def test_un_desenlace_que_este_conductor_no_conoce_lanza_y_lo_nombra(self):
        """No se ignora ni se cuenta como cero: contarlo sería afirmar que se
        sabe qué pasó con ese anuncio. El mensaje nombra el valor recibido y
        los que sí sabe tratar, porque un `AssertionError` desnudo obligaría a
        leer el código para saber qué se añadió."""
        with pytest.raises(AssertionError) as excinfo:
            proyeccion_boe._contar_reabierta("me_lo_invento")

        assert "me_lo_invento" in str(excinfo.value)
        assert contratos.CUARENTENA_REABIERTA in str(excinfo.value)


@pytest.mark.db
class TestInformarEsLaTerceraGuarda:
    """*"Cada registro en cuarentena, con su `documento_id` y el invariante que
    rompió"*: la mitad del §9 que se puede cerrar hoy, y se cierra porque L0
    guarda los bytes exactos."""

    def test_cada_fila_sale_con_su_documento_id_y_su_invariante(self, conn):
        _cargar_rango(conn, {VENTANA: 3})
        proyeccion_boe.proyectar(conn, RANGO_DESDE, RANGO_HASTA)

        parte = proyeccion_boe.cuarentena_del_rango(
            conn, [v for v, _ in RANGO]
        )
        assert len(parte) == 3
        for ventana, documento_id, invariante, detalle in parte:
            assert ventana == VENTANA
            assert documento_id.startswith("BOE-B-2025-")
            assert invariante == "sin_adjudicatarios"
            assert detalle

    def test_el_parte_solo_cubre_lo_que_esta_corrida_llego_a_proyectar(self, conn):
        """Un parte que mezclara cuarentenas de días que esta invocación no ha
        mirado diría de ellas que las acaba de producir."""
        _cargar_rango(conn, {VENTANA_ANTERIOR: None})
        with pytest.raises(proyeccion_boe.DiaEnteroEnCuarentena) as excinfo:
            proyeccion_boe.proyectar(conn, RANGO_DESDE, RANGO_HASTA)

        parte = proyeccion_boe.cuarentena_del_rango(conn, excinfo.value.proyectadas)
        assert {fila[0] for fila in parte} == {VENTANA_ANTERIOR}

    def test_correr_el_rango_tres_veces_no_triplica_el_parte(self, conn):
        """**Re-ejecutable de verdad.** Sin `contrato_cuarentena_grano` --la
        UNIQUE de `0010` que `poner_en_cuarentena` nombra en su
        `ON CONFLICT`-- cada pasada añadía una fila más del mismo anuncio:
        tres corridas y el parte nombraba tres anuncios rotos donde hay uno."""
        _cargar_rango(conn, {VENTANA: 3})
        for _ in range(3):
            proyeccion_boe.proyectar(conn, RANGO_DESDE, RANGO_HASTA)

        parte = proyeccion_boe.cuarentena_del_rango(conn, [v for v, _ in RANGO])
        assert len(parte) == 3
        assert len({fila[1] for fila in parte}) == 3

    def test_la_cuarentena_se_reprocesa_desde_l0_sin_una_sola_peticion(
        self, conn, monkeypatch
    ):
        """El criterio de la unidad 4 aplicado al rango del BOE: se arregla el
        parser --aquí, que aprenda la cabecera nueva-- y se vuelve a proyectar.
        Los bytes salen de `l0_documentos`, así que el precio es **cero
        peticiones**.

        Y la fila deja de estar pendiente, que es lo que hace que el parte de
        la tercera guarda diga la verdad en la corrida siguiente."""
        _cargar_rango(conn, {VENTANA: 3})
        resumen = proyeccion_boe.proyectar(conn, RANGO_DESDE, RANGO_HASTA)
        assert resumen["cuarentenados"] == 3
        # Tres roturas nuevas y ninguna reapertura: `reabiertas` es un
        # subconjunto de `cuarentenados`, no un sinónimo, también en el resumen
        # del rango (rojo con `resumen["reabiertas"] += resultado.cuarentenados`).
        assert resumen["reabiertas"] == 0
        rotas = [fila[1] for fila in proyeccion_boe.cuarentena_del_rango(conn, [VENTANA])]

        parsear_original = anuncios.parsear

        def parser_que_aprendio_la_cabecera(texto: str, documento_id: str):
            return parsear_original(
                texto.replace("Agraciados", "Adjudicatarios"), documento_id
            )

        monkeypatch.setattr(
            proyeccion_boe.anuncios, "parsear", parser_que_aprendio_la_cabecera
        )
        segunda = proyeccion_boe.proyectar(conn, RANGO_DESDE, RANGO_HASTA)

        assert segunda["cuarentenados"] == 0
        assert segunda["resueltas"] == 3
        assert proyeccion_boe.cuarentena_del_rango(conn, [VENTANA]) == []
        for documento_id in rotas:
            assert contratos.vigentes(conn, documento_id)

    def test_lo_que_se_dio_por_arreglado_y_se_vuelve_a_romper_regresa_al_parte(
        self, conn, monkeypatch
    ):
        """La afirmación es sobre el parte: los tres vuelven a estar nombrados.
        Un `ON CONFLICT DO NOTHING` los dejaría fuera con la corrida
        contándolos, que es el defecto que la unidad 4 midió
        (`cuarentenados=289` con `cuarentena_pendiente=0`) y el cuarto
        invariante con otra ropa."""
        de_nuevo_rota = _romper_arreglar_y_volver_a_romper(conn, monkeypatch)

        assert de_nuevo_rota["cuarentenados"] == 3
        assert de_nuevo_rota["reabiertas"] == 3
        parte = proyeccion_boe.cuarentena_del_rango(conn, [v for v, _ in RANGO])
        assert len({fila[1] for fila in parte}) == 3
        for _ventana, _documento_id, _invariante, detalle in parte:
            assert "ya se había resuelto" in detalle

    def test_la_linea_del_dia_distingue_lo_roto_de_nuevo_de_lo_que_ya_se_arreglo_una_vez(
        self, conn, monkeypatch, capsys
    ):
        """La frase que el operador lee, no sólo el número que lleva dentro.
        "3 en cuarentena" y "3 en cuarentena, y las 3 se daban por arregladas"
        piden cosas distintas: la segunda dice que una corrección no aguantó.

        El recuento va **dentro** del paréntesis de `cuarentenados` porque es
        un subconjunto suyo; una línea que los pusiera al mismo nivel
        invitaría a sumarlos."""
        _romper_arreglar_y_volver_a_romper(
            conn, monkeypatch, al_completar=proyeccion_boe._informar
        )

        linea = [
            salida for salida in capsys.readouterr().out.splitlines()
            if salida.startswith(VENTANA)
        ][-1]
        assert (
            "3 en cuarentena (3 de ellas ya se habían dado por resueltas, "
            "0 con lotes escritos)"
        ) in linea


@pytest.mark.db
class TestLaLineaDeOrdenesDeUnRango:
    def _correr(self, conn, monkeypatch, capsys, desde: str, hasta: str):
        monkeypatch.setattr(proyeccion_boe, "abrir", lambda: conn)
        monkeypatch.setattr(proyeccion_boe.sys, "argv", ["proyeccion_boe", desde, hasta])
        codigo: int | str | None = 0
        try:
            proyeccion_boe._main()
        except SystemExit as exc:
            codigo = exc.code
        return codigo, capsys.readouterr()

    def test_un_rango_limpio_sale_cero_y_dice_que_ninguna_guarda_lo_paro(
        self, conn, monkeypatch, capsys
    ):
        _cargar_rango(conn)
        codigo, salida = self._correr(conn, monkeypatch, capsys, VENTANA_ANTERIOR, VENTANA)

        assert codigo == 0
        assert "ninguna guarda lo paró" in salida.out
        assert salida.err == ""

    def test_un_rango_con_cuarentena_bajo_la_cuota_no_sale_cero_y_nombra_cada_fila(
        self, conn, monkeypatch, capsys
    ):
        """La tercera guarda de punta a punta: el operador ve **qué**
        documento y **qué** invariante, no un número."""
        rotas = _cargar_rango(conn, {VENTANA: 3})
        codigo, salida = self._correr(conn, monkeypatch, capsys, VENTANA_ANTERIOR, VENTANA)

        assert codigo != 0
        assert "por debajo de la cuota" in str(codigo)
        assert "3 de las 87" in str(codigo)
        assert salida.err.count("sin_adjudicatarios") == 3
        assert salida.err.count(VENTANA) == 3
        # **Nombrados, no contados.** Medido: quitar el `documento_id` de la
        # línea del parte dejaba la tanda en verde, y el operador se quedaba
        # con tres veces la misma frase y ninguna forma de saber cuál mirar.
        assert len(rotas[VENTANA]) == 3
        for documento_id in rotas[VENTANA]:
            assert documento_id in salida.err

    def test_una_corrida_parada_se_rotula_PARCIAL_y_dice_por_donde_reanudar(
        self, conn, monkeypatch, capsys
    ):
        _cargar_rango(conn, {VENTANA_ANTERIOR: None})
        codigo, salida = self._correr(conn, monkeypatch, capsys, VENTANA_ANTERIOR, VENTANA)

        assert codigo != 0
        assert proyeccion_boe.DiaEnteroEnCuarentena.ROTULO_PARCIAL in salida.out
        assert f"Reanuda por {VENTANA_INTERMEDIA}" in str(codigo)
        # Y la cuarentena del día que sí se proyectó sale nombrada igualmente.
        assert salida.err.count("sin_adjudicatarios") == FORMALIZACIONES_DEL_DIA

    def test_una_ventana_suelta_sigue_funcionando_exactamente_igual(
        self, conn, monkeypatch, capsys
    ):
        """El camino de la unidad 8, intacto: dos argumentos son un rango, uno
        es una ventana, y la salida de la ventana no cambia."""
        _cargar_l0(conn)
        monkeypatch.setattr(proyeccion_boe, "abrir", lambda: conn)
        monkeypatch.setattr(proyeccion_boe.sys, "argv", ["proyeccion_boe", VENTANA])
        proyeccion_boe._main()

        salida = capsys.readouterr().out
        assert "formalizaciones" in salida
        assert "contratos proyectados" in salida
        assert "resumen" not in salida


class TestElUsoDeLaLineaDeOrdenes:
    """Los argumentos se validan **antes** de conectar: un uso incorrecto no
    puede haber tocado la base."""

    @pytest.mark.parametrize(
        "argv",
        [
            ["proyeccion_boe"],
            ["proyeccion_boe", "2025-01-01", "2025-01-31", "de más"],
        ],
    )
    def test_ni_uno_ni_dos_argumentos_no_hace_nada(self, monkeypatch, argv):
        def no_conectar():
            raise AssertionError("no debería haber conectado")

        monkeypatch.setattr(proyeccion_boe, "abrir", no_conectar)
        monkeypatch.setattr(proyeccion_boe.sys, "argv", argv)
        with pytest.raises(SystemExit) as excinfo:
            proyeccion_boe._main()
        assert excinfo.value.code == 2

    @pytest.mark.parametrize("fechas", [["2025-13-45"], ["2025-01-01", "2025-13-45"]])
    def test_una_fecha_imposible_no_llega_a_conectar(self, monkeypatch, fechas):
        """`abrir` aplica las migraciones pendientes, y no se deshacen."""
        def no_conectar():
            raise AssertionError("no debería haber conectado")

        monkeypatch.setattr(proyeccion_boe, "abrir", no_conectar)
        monkeypatch.setattr(proyeccion_boe.sys, "argv", ["proyeccion_boe", *fechas])
        with pytest.raises(ValueError):
            proyeccion_boe._main()

    def test_un_dia_sin_guiones_es_la_misma_ventana(self, monkeypatch):
        """`date.fromisoformat` admite `20250101`; la ventana de L0 lleva guiones."""
        pedidas = []
        monkeypatch.setattr(proyeccion_boe, "abrir", lambda: _ConexionDePapel())
        monkeypatch.setattr(proyeccion_boe, "_main_una_ventana",
                            lambda conn, ventana: pedidas.append(ventana))
        monkeypatch.setattr(proyeccion_boe.sys, "argv", ["proyeccion_boe", "20250101"])
        proyeccion_boe._main()
        assert pedidas == ["2025-01-01"]

    def test_el_uso_nombra_las_dos_formas(self, monkeypatch, capsys):
        def no_conectar():
            raise AssertionError("no debería haber conectado")

        monkeypatch.setattr(proyeccion_boe, "abrir", no_conectar)
        monkeypatch.setattr(proyeccion_boe.sys, "argv", ["proyeccion_boe"])
        with pytest.raises(SystemExit):
            proyeccion_boe._main()
        assert "AAAA-MM-DD [AAAA-MM-DD]" in capsys.readouterr().err


def _parser_de_antes(monkeypatch) -> None:
    """El parser `anuncios_l1/3`: los mismos contratos sin los cuatro campos
    de `<analisis>` y con el `fila_hash` de entonces, sobre los diez primeros
    campos. Es exactamente lo que 5433 guarda hoy."""
    parsear_actual = anuncios.parsear

    def parsear_v3(texto: str, documento_id: str):
        salida = parsear_actual(texto, documento_id)
        if not isinstance(salida, list):
            return salida
        return [
            c._replace(
                procedimiento_codigo=None, procedimiento_raw=None,
                tipo_contrato_codigo=None, tipo_contrato_raw=None,
                fila_hash=anuncios._fila_hash(tuple(c)[:10]),
            )
            for c in salida
        ]

    monkeypatch.setattr(proyeccion_boe.anuncios, "parsear", parsear_v3)
    monkeypatch.setattr(anuncios, "PARSER_VERSION", "anuncios_l1/3")


@pytest.mark.db
class TestUnCambioDelParserSaleReparseado:
    """S6b. Re-proyectar tras subir `PARSER_VERSION` re-escribe cada contrato
    vigente, y el parte lo tiene que llamar por su nombre: `reparseado`, no
    un contrato que el BOE corrigió."""

    def test_la_pasada_con_el_parser_nuevo_es_reparseado_y_la_siguiente_sin_cambios(
        self, conn, monkeypatch
    ):
        _cargar_l0(conn)
        _parser_de_antes(monkeypatch)
        primera = proyeccion_boe.proyectar_ventana(conn, VENTANA)
        monkeypatch.undo()

        segunda = proyeccion_boe.proyectar_ventana(conn, VENTANA)
        tercera = proyeccion_boe.proyectar_ventana(conn, VENTANA)

        assert primera.contratos == segunda.contratos == 30
        assert (segunda.reparseados, segunda.sin_cambios) == (30, 0)
        assert (tercera.reparseados, tercera.sin_cambios) == (0, 30)
        with conn.cursor() as cur:
            cur.execute(
                "SELECT parser_version, count(*) FROM contrato"
                " WHERE valid_to IS NULL GROUP BY 1"
            )
            assert cur.fetchall() == [(anuncios.PARSER_VERSION, 30)]
            cur.execute("SELECT count(*) FROM contrato WHERE valid_to IS NOT NULL")
            assert cur.fetchone()[0] == 30

    def test_un_anuncio_que_la_fuente_corrigio_no_se_cuenta_como_reparseado(
        self, conn, monkeypatch
    ):
        _cargar_l0(conn)
        _parser_de_antes(monkeypatch)
        proyeccion_boe.proyectar_ventana(conn, VENTANA)
        monkeypatch.undo()
        # El BOE publica otra versión de un anuncio: nueva observación en L0.
        ruta = "tests/fixtures/boe/anuncios/BOE-B-2025-8960.xml"
        texto = open(ruta, encoding="utf-8").read()
        assert "Medios Personales" in texto
        assert docs.guardar_documento(
            conn, fuente=docs.FUENTE_BOE, endpoint=docs.ENDPOINT_ANUNCIO,
            ventana=VENTANA, documento_id="BOE-B-2025-8960",
            contenido=texto.replace("Medios Personales", "Medios Humanos"),
            source_url="https://www.boe.es/diario_boe/xml.php?id=BOE-B-2025-8960",
        ) == "modificado"

        segunda = proyeccion_boe.proyectar_ventana(conn, VENTANA)

        # 29 reparseados y uno que no es ni reparseado ni sin cambios.
        assert (segunda.contratos, segunda.reparseados, segunda.sin_cambios) == (30, 29, 0)


class TestLosReparseadosSeInforman:
    """Sin base: las dos líneas del parte y el resumen del rango."""

    def _resultado(self) -> proyeccion_boe.Resultado:
        return proyeccion_boe.Resultado(
            ventana=VENTANA, documentos=46, formalizaciones=29, sin_adjudicacion=17,
            contratos=30, sin_cambios=0, cuarentenados=0, reparseados=30,
        )

    def test_la_linea_del_dia_los_nombra_dentro_del_parentesis(self, capsys):
        # Son un subconjunto de `contratos`, como `sin cambios`: van dentro
        # del mismo paréntesis y no como un número suelto.
        proyeccion_boe._informar(self._resultado())
        assert "30 contratos (0 sin cambios, 30 reparseados)" in capsys.readouterr().out

    def test_la_linea_de_una_ventana_suelta_los_nombra(self, monkeypatch, capsys):
        monkeypatch.setattr(
            proyeccion_boe, "proyectar_ventana", lambda conn, ventana: self._resultado()
        )
        proyeccion_boe._main_una_ventana(None, VENTANA)
        assert (
            f"{VENTANA}: 30 contratos proyectados (0 sin cambios, 30 reparseados)"
            in capsys.readouterr().out
        )

    def test_una_ventana_suelta_deja_su_proyeccion_ventana(self, monkeypatch):
        monkeypatch.setattr(
            proyeccion_boe, "proyectar_ventana", lambda conn, ventana: self._resultado()
        )
        with capturado() as eventos:
            proyeccion_boe._main_una_ventana(None, VENTANA)
        [ventana] = eventos.de("proyeccion.ventana")
        assert ventana["ventana"] == VENTANA and ventana["contratos"] == 30
        assert ventana["fuente"] == "boe"

    def test_una_ventana_suelta_vacia_por_la_fuente_deja_proyeccion_vacia(self, monkeypatch):
        def vacia(conn, ventana):
            raise proyeccion_boe.VentanaVaciaPorLaFuente(ventana, "sin_5a")

        monkeypatch.setattr(proyeccion_boe, "proyectar_ventana", vacia)
        with capturado() as eventos:
            proyeccion_boe._main_una_ventana(None, VENTANA)
        [evento] = eventos.de("proyeccion.vacia")
        assert evento["ventana"] == VENTANA and evento["desenlace"] == "sin_5a"
        assert eventos.de("proyeccion.ventana") == []

    def test_el_resumen_del_rango_los_suma(self, monkeypatch):
        _plan_de_ventanas(
            monkeypatch,
            {
                "2025-01-01": proyeccion_boe.Resultado(
                    ventana="2025-01-01", documentos=5, formalizaciones=5,
                    sin_adjudicacion=0, contratos=5, sin_cambios=0, cuarentenados=0,
                    reparseados=5),
                "2025-01-02": proyeccion_boe.Resultado(
                    ventana="2025-01-02", documentos=3, formalizaciones=3,
                    sin_adjudicacion=0, contratos=3, sin_cambios=0, cuarentenados=0,
                    reparseados=3),
            },
        )
        resumen = proyeccion_boe.proyectar(
            _ConexionDePapel(), date(2025, 1, 1), date(2025, 1, 2)
        )
        assert resumen["reparseados"] == 8


@pytest.mark.db
class TestUnCambioDelParserSobreUnAnuncioQueSigueRoto:
    """§7 de la propuesta S6b, y la decisión del controlador del 2026-09-25:
    se arregla en lo que se INFORMA, no en los datos.

    `contrato_cuarentena_grano` lleva `parser_version` a propósito (`0010`:
    que la versión nueva también lo rechace es un hecho distinto), y
    `marcar_cuarentena_resuelta` sólo cierra cuando una pasada ESCRIBE el
    anuncio. Así que un anuncio que `/3` dejó en cuarentena y `/4` tampoco
    entiende queda con DOS filas pendientes, y las dos se conservan. Lo que
    no puede pasar es que el parte lo nombre dos veces ni que `v_cobertura`
    cuente dos anuncios intentados donde hay uno."""

    def _dos_pasadas(self, conn, monkeypatch):
        def romper(identificador, texto):
            if identificador == "BOE-B-2025-8960":
                return texto.replace("Adjudicatarios", "Agraciados")
            return texto

        _cargar_l0(conn, transformar=romper)
        monkeypatch.setattr(anuncios, "PARSER_VERSION", "anuncios_l1/3")
        primera = proyeccion_boe.proyectar_ventana(conn, VENTANA)
        monkeypatch.undo()
        segunda = proyeccion_boe.proyectar_ventana(conn, VENTANA)
        return primera, segunda

    def test_las_dos_filas_se_conservan_pendientes(self, conn, monkeypatch):
        # Los datos no se tocan: ninguna fila se cierra, la historia queda.
        primera, segunda = self._dos_pasadas(conn, monkeypatch)
        assert (primera.cuarentenados, segunda.cuarentenados) == (1, 1)
        assert (primera.reabiertas, segunda.reabiertas) == (0, 0)
        with conn.cursor() as cur:
            cur.execute(
                "SELECT documento_id, parser_version, resuelta_en FROM contrato_cuarentena"
                " ORDER BY parser_version"
            )
            assert cur.fetchall() == [
                ("BOE-B-2025-8960", "anuncios_l1/3", None),
                ("BOE-B-2025-8960", anuncios.PARSER_VERSION, None),
            ]

    def test_v_cobertura_cuenta_el_anuncio_una_vez(self, conn, monkeypatch):
        # 28 anuncios con contrato vigente + 1 anuncio en cuarentena = 29, las
        # 29 formalizaciones del día. Antes del arreglo: 2/30.
        self._dos_pasadas(conn, monkeypatch)
        with conn.cursor() as cur:
            cur.execute(
                "SELECT numerador, denominador FROM v_cobertura"
                " WHERE libro = 'contratos' AND figura = 'cuarentena'"
                "   AND ventana IS NULL"
            )
            assert cur.fetchall() == [(Decimal("1"), Decimal("29"))]

    def test_el_parte_nombra_el_anuncio_una_vez(self, conn, monkeypatch):
        # El de la versión que corrió la última: su detalle es el de hoy.
        self._dos_pasadas(conn, monkeypatch)
        assert [fila[0] for fila in contratos.cuarentena_pendiente(conn, VENTANA)] == [
            "BOE-B-2025-8960",
        ]
        assert [fila[1] for fila in proyeccion_boe.cuarentena_del_rango(conn, [VENTANA])] == [
            "BOE-B-2025-8960",
        ]


#: La modalidad de la fixtura y la de una licitación: cambiar la una por la otra
#: es lo que hace que `anuncios.parsear` lance `NoEsUnaFormalizacion`.
MODALIDAD_DE_FORMALIZACION = '<modalidad codigo="F">Formalización contrato</modalidad>'
MODALIDAD_DE_LICITACION = '<modalidad codigo="L">Licitación</modalidad>'


def _fixtura_cambiada(identificador: str, viejo: str, nuevo: str) -> str:
    """La fixtura de `identificador` con `viejo` cambiado por `nuevo`; falla si
    no cambia nada, porque una observación igual a la última no se guarda."""
    cambiada = _fixtura(identificador).replace(viejo, nuevo)
    assert cambiada != _fixtura(identificador), f"la fixtura ya no trae {viejo!r}"
    return cambiada


def _como_licitacion(identificador: str) -> str:
    return _fixtura_cambiada(identificador, MODALIDAD_DE_FORMALIZACION, MODALIDAD_DE_LICITACION)


@pytest.mark.db
class TestUnaCuarentenaCuyoAnuncioYaNoAdjudicaSeCierra:
    """RV-2 (`pendientes.md`). Un anuncio en cuarentena cuya última observación
    de L0 ya no es una formalización: una observación nueva, con otros bytes,
    trae la modalidad de una licitación. La fila de `contrato_cuarentena` decía
    "esta formalización no se entiende", y eso ha dejado de ser cierto, así que
    esta pasada la cierra, después de cerrar los contratos que el anuncio
    tuviera vigentes (R-9).

    Antes del arreglo la rama `NoEsUnaFormalizacion` de `proyectar_ventana`
    seguía de largo: la fila quedaba pendiente para siempre, el parte la seguía
    nombrando y `v_cobertura` la contaba en `contratos / cuarentena`."""

    ROTO = "BOE-B-2025-8960"

    def _en_cuarentena_y_despues_licitacion(self, conn):
        def romper(identificador, texto):
            if identificador == self.ROTO:
                return texto.replace("Adjudicatarios", "Agraciados")
            return texto

        _cargar_l0(conn, transformar=romper)
        primera = proyeccion_boe.proyectar_ventana(conn, VENTANA)

        _guardar_anuncio(conn, self.ROTO, _como_licitacion(self.ROTO))
        segunda = proyeccion_boe.proyectar_ventana(conn, VENTANA)
        return primera, segunda

    def test_con_contratos_vigentes_los_retira_y_cierra_la_fila(self, conn):
        # El anuncio se escribió, una lectura posterior lo puso en cuarentena sin
        # cerrar sus contratos (el camino del parser no cierra nada), y hoy se lee
        # como licitación: sus contratos se retiran y la fila deja de ser cierta.
        _cargar_l0(conn)
        proyeccion_boe.proyectar_ventana(conn, VENTANA)
        _guardar_anuncio(
            conn, self.ROTO, _fixtura_cambiada(self.ROTO, "Adjudicatarios", "Agraciados")
        )
        en_cuarentena = proyeccion_boe.proyectar_ventana(conn, VENTANA)
        assert en_cuarentena.cuarentenados == 1
        vigentes_antes = contratos.vigentes(conn, self.ROTO)
        assert vigentes_antes != []

        _guardar_anuncio(conn, self.ROTO, _como_licitacion(self.ROTO))
        licitacion = proyeccion_boe.proyectar_ventana(conn, VENTANA)

        assert (licitacion.retirados, licitacion.resueltas) == (len(vigentes_antes), 1)
        assert contratos.vigentes(conn, self.ROTO) == []
        assert contratos.cuarentena_pendiente(conn, VENTANA) == []

    def test_la_fila_pendiente_se_cierra_y_cuenta_como_resuelta(self, conn):
        primera, segunda = self._en_cuarentena_y_despues_licitacion(conn)

        assert (primera.formalizaciones, primera.cuarentenados) == (FORMALIZACIONES_DEL_DIA, 1)
        assert (segunda.formalizaciones, segunda.cuarentenados) == (FORMALIZACIONES_DEL_DIA - 1, 0)
        assert segunda.resueltas == 1
        assert contratos.cuarentena_pendiente(conn, VENTANA) == []
        with conn.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM contrato_cuarentena"
                " WHERE documento_id = %s AND resuelta_en IS NOT NULL",
                (self.ROTO,),
            )
            assert cur.fetchone() == (1,)

    def test_v_cobertura_deja_de_contarla(self, conn):
        # 28 formalizaciones con contrato vigente y ninguna en cuarentena. Antes
        # del arreglo: 1/29, la fila pendiente sumando arriba y abajo.
        self._en_cuarentena_y_despues_licitacion(conn)
        with conn.cursor() as cur:
            cur.execute(
                "SELECT numerador, denominador FROM v_cobertura"
                " WHERE libro = 'contratos' AND figura = 'cuarentena'"
                "   AND ventana IS NULL"
            )
            assert cur.fetchall() == [(Decimal("0"), Decimal("28"))]

    def test_una_pasada_mas_no_escribe_nada(self, conn):
        # Cerrar sólo lo pendiente al empezar: una licitación que nunca estuvo en
        # cuarentena (15 en el día; los 2 `Otros` no mandan ni una sentencia) no
        # puede costar un UPDATE por pasada.
        self._en_cuarentena_y_despues_licitacion(conn)
        anotada = _ConexionQueAnota(conn)

        tercera = proyeccion_boe.proyectar_ventana(anotada, VENTANA)

        assert tercera.resueltas == 0
        assert anotada.escrituras() == []


@pytest.mark.db
class TestUnAnuncioQueYaNoAdjudicaRetiraSusContratos:
    """R-9 (`pendientes.md`). Un anuncio escrito cuya última observación de L0
    se lee como licitación. La lectura dice que no adjudica nada, así que no
    trae ningún lote, y cada contrato vigente suyo se cierra y cuenta en
    `retirados`: la regla de S9c para un lote que la lectura ya no trae.

    Antes del arreglo la rama `NoEsUnaFormalizacion` no los tocaba, y seguían
    vigentes aunque L0 ya no adjudicara nada."""

    ESCRITO = "BOE-B-2025-8960"

    def _escrito_y_despues_licitacion(self, conn):
        _cargar_l0(conn)
        proyeccion_boe.proyectar_ventana(conn, VENTANA)
        vigentes_antes = contratos.vigentes(conn, self.ESCRITO)
        assert vigentes_antes != []

        _guardar_anuncio(conn, self.ESCRITO, _como_licitacion(self.ESCRITO))
        licitacion = proyeccion_boe.proyectar_ventana(conn, VENTANA)
        return vigentes_antes, licitacion

    def test_sus_contratos_se_cierran_y_cuentan_como_retirados(self, conn):
        vigentes_antes, licitacion = self._escrito_y_despues_licitacion(conn)

        assert (licitacion.retirados, licitacion.sustituidos) == (len(vigentes_antes), 0)
        assert contratos.vigentes(conn, self.ESCRITO) == []
        # Cerrar es poner `valid_to`: las filas siguen ahí, y son las únicas
        # cerradas de la tabla, así que ningún otro anuncio del día se tocó.
        with conn.cursor() as cur:
            cur.execute("SELECT DISTINCT documento_id FROM contrato WHERE valid_to IS NOT NULL")
            assert cur.fetchall() == [(self.ESCRITO,)]
            cur.execute(
                "SELECT count(*) FROM contrato WHERE documento_id = %s", (self.ESCRITO,)
            )
            assert cur.fetchone() == (len(vigentes_antes),)

    def test_si_vuelve_a_adjudicar_sus_contratos_vuelven(self, conn):
        # Lo retirado no se pierde: una lectura que vuelve a ser formalización
        # escribe otra vez los mismos contratos, como versiones nuevas.
        vigentes_antes, _ = self._escrito_y_despues_licitacion(conn)

        _guardar_anuncio(conn, self.ESCRITO, _fixtura(self.ESCRITO))
        de_vuelta = proyeccion_boe.proyectar_ventana(conn, VENTANA)

        assert de_vuelta.retirados == 0
        assert contratos.vigentes(conn, self.ESCRITO) == vigentes_antes


#: Lecturas que no son una formalización y tampoco dicen que el anuncio no
#: adjudique: la etiqueta de modalidad quitada, vacía, o con una modalidad fuera
#: de `anuncios.MODALIDADES_SIN_ADJUDICACION`. `Otros` es el cajón de sastre del
#: BOE, y en 5433 guarda una formalización y correcciones de formalizaciones.
LECTURAS_QUE_NO_DICEN_QUE_NO_ADJUDICA = [
    pytest.param("", id="sin-etiqueta"),
    pytest.param('<modalidad codigo="F"></modalidad>', id="vacia"),
    pytest.param('<modalidad codigo="A">Adjudicación</modalidad>', id="adjudicacion"),
    pytest.param('<modalidad codigo="O">Otros</modalidad>', id="otros"),
]


@pytest.mark.db
class TestUnaLecturaQueNoDiceQueNoAdjudicaNoCierraNada:
    """La revisión de §106: `parsear` lanza `NoEsUnaFormalizacion` también
    cuando falta la etiqueta de modalidad, viene vacía, trae una que no
    conocemos o trae `Otros`, el cajón de sastre del BOE, y nada en el borde
    del BOE lo impide (`exigir_documento` sólo
    mira la raíz). Esa lectura no dice que el anuncio no adjudique, así que ni
    R-9 ni RV-2 actúan: los contratos siguen vigentes y la fila pendiente sigue
    pendiente, como antes de la unidad. El anuncio cuenta en `sin_adjudicacion`,
    como siempre."""

    ANUNCIO = "BOE-B-2025-8960"

    @pytest.mark.parametrize("etiqueta", LECTURAS_QUE_NO_DICEN_QUE_NO_ADJUDICA)
    def test_sus_contratos_siguen_vigentes(self, conn, etiqueta):
        _cargar_l0(conn)
        proyeccion_boe.proyectar_ventana(conn, VENTANA)
        vigentes_antes = contratos.vigentes(conn, self.ANUNCIO)
        assert vigentes_antes != []

        _guardar_anuncio(
            conn, self.ANUNCIO,
            _fixtura_cambiada(self.ANUNCIO, MODALIDAD_DE_FORMALIZACION, etiqueta),
        )
        resultado = proyeccion_boe.proyectar_ventana(conn, VENTANA)

        assert resultado.sin_adjudicacion == ANUNCIOS_DEL_DIA - FORMALIZACIONES_DEL_DIA + 1
        assert resultado.retirados == 0
        assert contratos.vigentes(conn, self.ANUNCIO) == vigentes_antes

    @pytest.mark.parametrize("etiqueta", LECTURAS_QUE_NO_DICEN_QUE_NO_ADJUDICA)
    def test_su_fila_de_cuarentena_sigue_pendiente(self, conn, etiqueta):
        def romper(identificador, texto):
            if identificador == self.ANUNCIO:
                return texto.replace("Adjudicatarios", "Agraciados")
            return texto

        _cargar_l0(conn, transformar=romper)
        proyeccion_boe.proyectar_ventana(conn, VENTANA)

        _guardar_anuncio(
            conn, self.ANUNCIO,
            _fixtura_cambiada(self.ANUNCIO, MODALIDAD_DE_FORMALIZACION, etiqueta),
        )
        resultado = proyeccion_boe.proyectar_ventana(conn, VENTANA)

        assert resultado.resueltas == 0
        assert [fila[0] for fila in contratos.cuarentena_pendiente(conn, VENTANA)] == [
            self.ANUNCIO
        ]


# ---------------------------------------------------------------------------
# S9b: el importe 0,00 se guarda, y un lote que la base rechaza no tira la ventana
# ---------------------------------------------------------------------------


def _guardar_anuncio(conn, identificador: str, texto: str, ventana: str = VENTANA) -> None:
    docs.guardar_documento(
        conn, fuente=docs.FUENTE_BOE, endpoint=docs.ENDPOINT_ANUNCIO,
        ventana=ventana, documento_id=identificador, contenido=texto,
        source_url=f"https://www.boe.es/diario_boe/xml.php?id={identificador}",
    )


def _fixtura(identificador: str) -> str:
    return open(
        f"tests/fixtures/boe/anuncios/{identificador}.xml", encoding="utf-8"
    ).read()


def _con_tercer_lote(texto: str) -> str:
    """BOE-B-2025-8986 trae dos lotes; esto le añade un tercero copiando cada
    bloque `N.2) Lote 2` de las secciones 10 a 13 como `N.3) Lote 3`.

    Por qué: es la única fixtura con más de un lote, y para afirmar que el lote
    1 **y el 3** sobreviven al rechazo del 2 hace falta un tercero. El bloque es
    el `<dt>` y el `<dd>` que le sigue, y acaba donde el `<dd>` cierra a su misma
    sangría."""
    lineas = texto.split("\n")
    salida: list[str] = []
    i = 0
    while i < len(lineas):
        linea = lineas[i]
        salida.append(linea)
        i += 1
        if not re.match(r"^\s*<dt>\d+\.2\) Lote 2: </dt>$", linea):
            continue
        sangria = len(linea) - len(linea.lstrip())
        bloque = []
        while True:
            actual = lineas[i]
            bloque.append(actual)
            i += 1
            cierra = len(actual) - len(actual.lstrip()) == sangria
            if cierra and actual.lstrip().startswith(("</dd>", "<dd>")) and actual.rstrip().endswith("</dd>"):
                break
        salida.extend(bloque)
        copia = [linea, *bloque]
        copia = [re.sub(r"(\d+)\.2\) Lote 2", r"\1.3) Lote 3", c) for c in copia]
        copia = [re.sub(r"(\d+)\.2\.(\d+\))", r"\1.3.\2", c) for c in copia]
        salida.extend(copia)
    return "\n".join(salida)


def _rechazar_el_lote(monkeypatch, documento_id: str, lote: str) -> list[tuple]:
    """Hace que la base **de verdad** rechace ese lote: le pone un importe
    negativo y delega en `guardar_contrato`, que viola
    `contrato_importe_no_negativo`, deshace y lanza `ContratoIncoherente`. Los
    demás lotes pasan intactos. Devuelve la lista donde se anota cada rechazo."""
    real = contratos.guardar_contrato
    rechazados: list[tuple] = []

    def guardar(conn, contrato, **kwargs):
        if (contrato.documento_id, contrato.lote) == (documento_id, lote):
            rechazados.append((contrato.documento_id, contrato.lote))
            contrato = contrato._replace(importe_adjudicacion=Decimal("-1"))
        return real(conn, contrato, **kwargs)

    monkeypatch.setattr(contratos, "guardar_contrato", guardar)
    return rechazados


ANUNCIO_DE_TRES_LOTES = "BOE-B-2025-8986"


def _tres_anuncios_con_uno_de_tres_lotes(conn) -> None:
    """Un anuncio de un lote, el de tres lotes, y otro de un lote: en ese orden
    de identificador, que es el que lee `anuncios_de`."""
    _guardar_anuncio(conn, "BOE-B-2025-8983", _fixtura("BOE-B-2025-8983"))
    _guardar_anuncio(
        conn, ANUNCIO_DE_TRES_LOTES, _con_tercer_lote(_fixtura(ANUNCIO_DE_TRES_LOTES))
    )
    _guardar_anuncio(conn, "BOE-B-2025-8987", _fixtura("BOE-B-2025-8987"))


class TestLaFixturaDeTresLotes:
    def test_la_fixtura_sintetica_trae_los_lotes_1_2_y_3(self):
        salida = anuncios.parsear(
            _con_tercer_lote(_fixtura(ANUNCIO_DE_TRES_LOTES)), ANUNCIO_DE_TRES_LOTES
        )
        assert [c.lote for c in salida] == ["1", "2", "3"]


@pytest.mark.db
class TestUnImporteCeroSeProyectaComoEs:
    def test_un_lote_a_cero_coma_cero_cero_es_un_contrato_a_cero(self, conn):
        texto = _fixtura("BOE-B-2025-8960")
        assert "<dd>4.526,60 euros.</dd>" in texto
        # Sólo la oferta seleccionada (13.1): la de menor coste queda como está.
        _guardar_anuncio(
            conn, "BOE-B-2025-8960",
            texto.replace("<dd>4.526,60 euros.</dd>", "<dd>0,00 euros.</dd>", 1),
        )
        r = proyeccion_boe.proyectar_ventana(conn, VENTANA)
        assert (r.contratos, r.cuarentenados) == (1, 0)
        assert [f[4] for f in contratos.vigentes(conn, "BOE-B-2025-8960")] == [
            Decimal("0.00")
        ]
        assert contratos.cuarentena_pendiente(conn, VENTANA) == []


@pytest.mark.db
class TestUnLoteRechazadoPorLaBaseNoTiraLaVentana:
    def test_los_otros_lotes_se_escriben_y_el_anuncio_va_a_cuarentena_una_vez(
        self, conn, monkeypatch
    ):
        _tres_anuncios_con_uno_de_tres_lotes(conn)
        rechazados = _rechazar_el_lote(monkeypatch, ANUNCIO_DE_TRES_LOTES, "2")

        r = proyeccion_boe.proyectar_ventana(conn, VENTANA)

        assert rechazados == [(ANUNCIO_DE_TRES_LOTES, "2")]
        assert (r.formalizaciones, r.cuarentenados, r.resueltas) == (3, 1, 0)
        # 1 (primero) + lotes 1 y 3 (segundo) + 1 (tercero): el lote 2 no cuenta.
        assert r.contratos == 4
        with conn.cursor() as cur:
            cur.execute(
                "SELECT documento_id, lote FROM contrato WHERE valid_to IS NULL"
                " ORDER BY documento_id, lote"
            )
            assert cur.fetchall() == [
                ("BOE-B-2025-8983", "001"),
                (ANUNCIO_DE_TRES_LOTES, "1"),
                (ANUNCIO_DE_TRES_LOTES, "3"),
                ("BOE-B-2025-8987", None),
            ]
            cur.execute(
                "SELECT documento_id, invariante, detalle, parcial, resuelta_en"
                " FROM contrato_cuarentena"
            )
            (fila,) = cur.fetchall()
        assert fila[0] == ANUNCIO_DE_TRES_LOTES
        assert fila[1] == "contrato_incoherente"
        assert "lote 2: contrato_importe_no_negativo" in fila[2]
        assert "lote 1" not in fila[2] and "lote 3" not in fila[2]
        assert fila[3] is None and fila[4] is None

    def test_dos_lotes_rechazados_van_en_un_solo_detalle(self, conn, monkeypatch):
        _tres_anuncios_con_uno_de_tres_lotes(conn)
        real = contratos.guardar_contrato

        def guardar(conn, contrato, **kwargs):
            if contrato.documento_id == ANUNCIO_DE_TRES_LOTES and contrato.lote in ("1", "3"):
                contrato = contrato._replace(importe_adjudicacion=Decimal("-1"))
            return real(conn, contrato, **kwargs)

        monkeypatch.setattr(contratos, "guardar_contrato", guardar)
        r = proyeccion_boe.proyectar_ventana(conn, VENTANA)

        assert (r.cuarentenados, r.contratos) == (1, 3)
        with conn.cursor() as cur:
            cur.execute("SELECT detalle FROM contrato_cuarentena")
            (detalle,) = [f[0] for f in cur.fetchall()]
        assert detalle == (
            "lote 1: contrato_importe_no_negativo; lote 3: contrato_importe_no_negativo"
        )

    def test_correrla_dos_veces_deja_una_sola_fila_pendiente(self, conn, monkeypatch):
        _tres_anuncios_con_uno_de_tres_lotes(conn)
        _rechazar_el_lote(monkeypatch, ANUNCIO_DE_TRES_LOTES, "2")

        primera = proyeccion_boe.proyectar_ventana(conn, VENTANA)
        segunda = proyeccion_boe.proyectar_ventana(conn, VENTANA)

        assert (primera.cuarentenados, segunda.cuarentenados) == (1, 1)
        assert (primera.reabiertas, segunda.reabiertas) == (0, 0)
        assert (primera.resueltas, segunda.resueltas) == (0, 0)
        # Lo que ya estaba escrito sale sin cambios, y el lote 2 sigue fuera.
        assert (segunda.contratos, segunda.sin_cambios) == (4, 4)
        with conn.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM contrato_cuarentena WHERE resuelta_en IS NULL"
            )
            assert cur.fetchone()[0] == 1
        assert [f[0] for f in contratos.cuarentena_pendiente(conn, VENTANA)] == [
            ANUNCIO_DE_TRES_LOTES
        ]

    def test_un_anuncio_con_un_lote_rechazado_no_se_da_por_resuelto(
        self, conn, monkeypatch
    ):
        # Primera pasada: el parser no lo entiende y queda pendiente
        # (`sin_adjudicatarios`). Segunda: el BOE lo corrige, el parser lo
        # entiende, y la base rechaza un lote. Escribir los lotes 1 y 3 no es
        # haberlo arreglado: la fila vieja sigue pendiente y no cuenta como
        # resuelta.
        _guardar_anuncio(conn, "BOE-B-2025-8983", _fixtura("BOE-B-2025-8983"))
        buena = _con_tercer_lote(_fixtura(ANUNCIO_DE_TRES_LOTES))
        _guardar_anuncio(
            conn, ANUNCIO_DE_TRES_LOTES, buena.replace("Adjudicatarios", "Agraciados")
        )
        primera = proyeccion_boe.proyectar_ventana(conn, VENTANA)
        assert primera.cuarentenados == 1
        _guardar_anuncio(conn, ANUNCIO_DE_TRES_LOTES, buena)
        _rechazar_el_lote(monkeypatch, ANUNCIO_DE_TRES_LOTES, "2")

        segunda = proyeccion_boe.proyectar_ventana(conn, VENTANA)

        assert (segunda.cuarentenados, segunda.resueltas) == (1, 0)
        with conn.cursor() as cur:
            cur.execute(
                "SELECT invariante FROM contrato_cuarentena WHERE resuelta_en IS NULL"
                " ORDER BY id"
            )
            assert [f[0] for f in cur.fetchall()] == [
                "sin_adjudicatarios", "contrato_incoherente",
            ]


# ---------------------------------------------------------------------------
# S9c: un contrato vigente por anuncio, lote y adjudicatario
# ---------------------------------------------------------------------------

#: Un acuerdo marco real (tarea 1 de S9c): 5 lotes, 35 adjudicatarios, el lote 1
#: con 7. Sus nombres son fabricados (D7-7), así que se casa por NIF.
ACUERDO_MARCO = "BOE-B-2025-2696"
ADJUDICATARIOS_DEL_ACUERDO = 35


class _CursorQueAnota:
    """Un cursor que apunta cada sentencia antes de ejecutarla."""

    def __init__(self, cur, sentencias: list[str]):
        self._cur = cur
        self._sentencias = sentencias

    def execute(self, consulta, parametros=None, **kwargs):
        self._sentencias.append(str(consulta))
        return self._cur.execute(consulta, parametros, **kwargs)

    def executemany(self, consulta, parametros, **kwargs):
        self._sentencias.append(str(consulta))
        return self._cur.executemany(consulta, parametros, **kwargs)

    def __getattr__(self, nombre):
        return getattr(self._cur, nombre)

    def __enter__(self):
        self._cur.__enter__()
        return self

    def __exit__(self, *excepcion):
        return self._cur.__exit__(*excepcion)


_COMENTARIO_DE_LINEA = re.compile(r"--[^\n]*")
_COMENTARIO_DE_BLOQUE = re.compile(r"/\*.*?\*/", re.S)
_VERBO_DE_ESCRITURA = re.compile(r"\b(INSERT|UPDATE|DELETE)\b", re.I)


def _sin_comentarios(sentencia: str) -> str:
    return _COMENTARIO_DE_LINEA.sub(" ", _COMENTARIO_DE_BLOQUE.sub(" ", sentencia))


class _ConexionQueAnota:
    """La conexión de siempre, con cada sentencia apuntada en `sentencias`.

    Por qué no basta con mirar la tabla: un `UPDATE` que no casa ninguna fila
    no deja rastro en `contrato`, y "una reejecución limpia no escribe" es
    también no mandarlo."""

    def __init__(self, conn):
        self._conn = conn
        self.sentencias: list[str] = []

    def cursor(self, *args, **kwargs):
        return _CursorQueAnota(self._conn.cursor(*args, **kwargs), self.sentencias)

    def execute(self, consulta, parametros=None, **kwargs):
        self.sentencias.append(str(consulta))
        return self._conn.execute(consulta, parametros, **kwargs)

    def __getattr__(self, nombre):
        return getattr(self._conn, nombre)

    def escrituras(self) -> list[str]:
        """Las sentencias apuntadas que escriben: las que contienen
        `INSERT`, `UPDATE` o `DELETE` como palabra completa, en cualquier
        posición y sin contar lo que hay dentro de un comentario.

        Por qué no `startswith`: `-- nota\nUPDATE ...` y `WITH x AS (UPDATE
        ... RETURNING 1) SELECT ...` son escrituras de verdad que llegan a
        Postgres, y mirar la primera palabra las dejaba pasar como lecturas;
        "una reejecución limpia no escribe" se cumplía en falso. Mismo
        escáner que `tests/db/test_entidades.py::_borra`. Yerra hacia contar de
        más: un `SELECT ... FOR UPDATE` cuenta como escritura y un `--` dentro de
        un literal corta la línea; ningún camino de estas pruebas manda ninguno
        de los dos, y un falso positivo haría fallar la prueba, no pasarla."""
        return [s for s in self.sentencias if _VERBO_DE_ESCRITURA.search(_sin_comentarios(s))]


def _rehecho(contrato: anuncios.Contrato, **cambios) -> anuncios.Contrato:
    """El contrato con `cambios` y su `fila_hash` recalculado como lo haría el
    parser, para que el cambio sea un cambio y no sólo otro valor en una fila
    con el hash viejo."""
    cambiado = contrato._replace(**cambios)
    return cambiado._replace(fila_hash=anuncios._fila_hash(tuple(cambiado)[:-1]))


def _releer(monkeypatch, cambiar) -> None:
    """La siguiente pasada lee `ACUERDO_MARCO` con `cambiar(contratos)`
    aplicado a lo que el parser real devuelve: es la corrección que el BOE
    publicaría, sin tener que reescribir el XML a mano."""
    real = anuncios.parsear

    def parsear(texto, documento_id):
        salida = real(texto, documento_id)
        if documento_id != ACUERDO_MARCO or isinstance(salida, anuncios.ContratoEnCuarentena):
            return salida
        return cambiar(salida)

    monkeypatch.setattr(anuncios, "parsear", parsear)


def _vigentes_del_acuerdo(conn) -> list[tuple[str, str]]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT lote, nif_adjudicatario FROM contrato"
            " WHERE documento_id = %s AND valid_to IS NULL ORDER BY lote, nif_adjudicatario",
            (ACUERDO_MARCO,),
        )
        return cur.fetchall()


def _cerrados_del_acuerdo(conn) -> list[tuple[str, str]]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT lote, nif_adjudicatario FROM contrato"
            " WHERE documento_id = %s AND valid_to IS NOT NULL ORDER BY lote, nif_adjudicatario",
            (ACUERDO_MARCO,),
        )
        return cur.fetchall()


def _proyectado_el_acuerdo(conn) -> proyeccion_boe.Resultado:
    _guardar_anuncio(conn, ACUERDO_MARCO, _fixtura(ACUERDO_MARCO))
    return proyeccion_boe.proyectar_ventana(conn, VENTANA)


class TestElDetectorDeEscrituras:
    """`_ConexionQueAnota.escrituras()` (S9f): sin base, sobre sentencias
    escritas a mano.

    Por qué: varias pruebas afirman "no se ha escrito nada" con
    `escrituras() == []`; si el detector no ve una escritura escondida en un
    `WITH` o detrás de un comentario, todas ellas pasan en falso."""

    @staticmethod
    def _escrituras(*sentencias: str) -> list[str]:
        conexion = _ConexionQueAnota(None)
        conexion.sentencias.extend(sentencias)
        return conexion.escrituras()

    @pytest.mark.parametrize(
        "sentencia",
        [
            pytest.param("UPDATE contrato SET valid_to = now()", id="la-primera-palabra"),
            pytest.param("insert into contrato (a) values (1)", id="minusculas"),
            pytest.param("DELETE FROM contrato", id="delete"),
            pytest.param(
                "WITH x AS (UPDATE contrato SET valid_to = now() RETURNING 1) SELECT * FROM x",
                id="dentro-de-un-with",
            ),
            pytest.param("-- nota\nUPDATE contrato SET valid_to = now()", id="tras-un-comentario"),
            pytest.param("/* nota */ DELETE FROM contrato", id="tras-un-comentario-de-bloque"),
        ],
    )
    def test_una_escritura_se_ve_donde_este(self, sentencia):
        assert self._escrituras(sentencia) == [sentencia]

    @pytest.mark.parametrize(
        "sentencia",
        [
            pytest.param("SELECT 1 -- UPDATE", id="verbo-en-un-comentario"),
            pytest.param("SELECT 1 /* DELETE FROM contrato */", id="verbo-en-un-bloque"),
            pytest.param("SELECT actualizado_en FROM t", id="verbo-dentro-de-una-palabra"),
            pytest.param("SELECT * FROM contrato", id="una-lectura"),
        ],
    )
    def test_una_lectura_no_se_cuenta(self, sentencia):
        assert self._escrituras(sentencia) == []


@pytest.mark.db
class TestUnAcuerdoMarcoEntraEntero:
    def test_los_35_adjudicatarios_quedan_vigentes(self, conn):
        r = _proyectado_el_acuerdo(conn)

        assert (r.formalizaciones, r.contratos, r.sin_cambios, r.cuarentenados) == (
            1, ADJUDICATARIOS_DEL_ACUERDO, 0, 0,
        )
        assert (r.retirados, r.sustituidos) == (0, 0)
        vigentes = _vigentes_del_acuerdo(conn)
        assert len(vigentes) == ADJUDICATARIOS_DEL_ACUERDO
        assert sum(1 for lote, _ in vigentes if lote == "1") == 7
        assert _cerrados_del_acuerdo(conn) == []

    def test_reproyectarlo_no_escribe_nada(self, conn):
        _proyectado_el_acuerdo(conn)
        anotada = _ConexionQueAnota(conn)

        r = proyeccion_boe.proyectar_ventana(anotada, VENTANA)

        assert (r.contratos, r.sin_cambios) == (
            ADJUDICATARIOS_DEL_ACUERDO, ADJUDICATARIOS_DEL_ACUERDO,
        )
        assert (r.retirados, r.sustituidos) == (0, 0)
        # Ni un INSERT ni un UPDATE: tampoco el de cerrar ausentes, que sólo se
        # manda cuando hay algo que cerrar.
        assert anotada.escrituras() == []
        assert len(_vigentes_del_acuerdo(conn)) == ADJUDICATARIOS_DEL_ACUERDO
        assert _cerrados_del_acuerdo(conn) == []


@pytest.mark.db
class TestUnaClaveRepetidaEnUnAnuncio:
    """§2.1, la guarda de duplicados: dos filas con la misma clave en un lote
    se cambiarían de sitio en cada corrida, que es el defecto que S9c arregla.
    Antes de escribir nada, el anuncio entero va a cuarentena."""

    def _repetido(self, contratos_del_anuncio):
        primero = contratos_del_anuncio[0]
        # El mismo NIF en minúsculas: la clave es `upper(nif)`, así que es el
        # mismo adjudicatario aunque el texto difiera.
        return [
            *contratos_del_anuncio,
            _rehecho(primero, nif_adjudicatario=primero.nif_adjudicatario.lower()),
        ]

    def test_va_a_cuarentena_sin_adjudicatarios_nombrando_la_clave(self, conn, monkeypatch):
        _releer(monkeypatch, self._repetido)

        r = _proyectado_el_acuerdo(conn)

        assert (r.formalizaciones, r.cuarentenados, r.contratos) == (1, 1, 0)
        ((documento_id, invariante, detalle),) = contratos.cuarentena_pendiente(conn, VENTANA)
        assert (documento_id, invariante) == (ACUERDO_MARCO, "sin_adjudicatarios")
        assert "A47329180" in detalle
        assert "lote 1" in detalle

    def test_no_escribe_ningun_contrato(self, conn, monkeypatch):
        _releer(monkeypatch, self._repetido)
        _proyectado_el_acuerdo(conn)
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM contrato")
            assert cur.fetchone()[0] == 0

    def test_y_no_cierra_lo_que_ya_estaba(self, conn, monkeypatch):
        _proyectado_el_acuerdo(conn)
        _releer(monkeypatch, self._repetido)

        r = proyeccion_boe.proyectar_ventana(conn, VENTANA)

        assert (r.cuarentenados, r.contratos, r.retirados) == (1, 0, 0)
        assert len(_vigentes_del_acuerdo(conn)) == ADJUDICATARIOS_DEL_ACUERDO

    def test_la_misma_clave_en_dos_lotes_no_es_una_repeticion(self, conn):
        # A47329180 gana los cinco lotes de 2696, y el anuncio entra entero.
        r = _proyectado_el_acuerdo(conn)
        assert r.cuarentenados == 0
        assert [lote for lote, nif in _vigentes_del_acuerdo(conn) if nif == "A47329180"] == [
            "1", "2", "3", "4", "5",
        ]


@pytest.mark.db
class TestLaGuardaUsaLaClaveDeLaBase:
    """S9d §2.3: la guarda de claves repetidas con las dos claves que no son
    un NIF entero, a través de `proyectar_ventana`. La clave es la de
    `clave_adjudicatario` (`0029`): el nombre cuando el NIF falta o lleva la
    máscara. Comparar el NIF dejaría pasar dos filas enmascaradas del mismo
    adjudicatario y pararía a dos adjudicatarios distintos sin NIF."""

    @staticmethod
    def _sin_nif_dos_veces(cs):
        # El primer adjudicatario del lote 1, sin NIF y repetido: su clave es
        # su nombre, la misma en las dos filas.
        primero = _rehecho(cs[0], nif_adjudicatario=None)
        return [primero, *cs[1:], primero]

    @staticmethod
    def _enmascarado_dos_veces(cs):
        # El mismo nombre con dos NIF enmascarados distintos: la máscara no es
        # clave, así que las dos filas son el mismo adjudicatario.
        primero = cs[0]
        return [
            _rehecho(primero, nif_adjudicatario="****6603*"),
            *cs[1:],
            _rehecho(primero, nif_adjudicatario="****1945*"),
        ]

    @pytest.mark.parametrize("cambiar", ["_sin_nif_dos_veces", "_enmascarado_dos_veces"])
    def test_va_a_cuarentena_nombrando_el_nombre_y_no_escribe_nada(
        self, conn, monkeypatch, cambiar
    ):
        nombre = anuncios.parsear(_fixtura(ACUERDO_MARCO), ACUERDO_MARCO)[0].adjudicatario_raw
        _releer(monkeypatch, getattr(self, cambiar))

        r = _proyectado_el_acuerdo(conn)

        assert (r.formalizaciones, r.cuarentenados, r.contratos) == (1, 1, 0)
        ((documento_id, invariante, detalle),) = contratos.cuarentena_pendiente(conn, VENTANA)
        assert (documento_id, invariante) == (ACUERDO_MARCO, "sin_adjudicatarios")
        assert f"lote 1: clave de adjudicatario repetida {nombre!r}" in detalle
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM contrato")
            assert cur.fetchone()[0] == 0

    def test_dos_adjudicatarios_sin_nif_y_de_nombre_distinto_no_son_una_repeticion(
        self, conn, monkeypatch
    ):
        # Los dos primeros del lote 1 sin NIF: dos claves, dos nombres. El
        # anuncio entra entero.
        def sin_nif(cs):
            return [_rehecho(c, nif_adjudicatario=None) for c in cs[:2]] + list(cs[2:])

        _releer(monkeypatch, sin_nif)

        r = _proyectado_el_acuerdo(conn)

        assert (r.cuarentenados, r.contratos) == (0, ADJUDICATARIOS_DEL_ACUERDO)
        assert len(_vigentes_del_acuerdo(conn)) == ADJUDICATARIOS_DEL_ACUERDO


#: El contrato sin lotes con dos adjudicatarios de S9d (diseño §1): el mismo
#: `esDONES/2024/0001` en las dos entradas, 2.017.174,00 euros en cada una.
CONTRATO_COMPARTIDO = "BOE-B-2025-385"
IMPORTE_DEL_CONTRATO_COMPARTIDO = Decimal("2017174.00")


@pytest.mark.db
class TestUnContratoSinLotesConDosAdjudicatariosCuentaUnaVez:
    """S9d §3: proyectado, 385 es un lote con dos adjudicatarios y su dinero
    cuenta una vez, por `importe_lote` y `representa_al_lote` (`0029`). Con
    `anuncios_l1/5` eran dos lotes y el total llevaba el importe dos veces."""

    def _proyectado(self, conn) -> proyeccion_boe.Resultado:
        _guardar_anuncio(conn, CONTRATO_COMPARTIDO, _fixtura(CONTRATO_COMPARTIDO))
        return proyeccion_boe.proyectar_ventana(conn, VENTANA)

    def test_un_lote_con_dos_adjudicatarios_y_un_representante(self, conn):
        r = self._proyectado(conn)

        assert (r.formalizaciones, r.contratos, r.cuarentenados) == (1, 2, 0)
        with conn.cursor() as cur:
            cur.execute(
                "SELECT nif_adjudicatario, lote, adjudicatarios_del_lote, importe_lote,"
                "       representa_al_lote"
                "  FROM v_adjudicacion WHERE documento_id = %s ORDER BY nif_adjudicatario",
                (CONTRATO_COMPARTIDO,),
            )
            filas = cur.fetchall()
        assert [f[:4] for f in filas] == [
            ("A81608077", "1", 2, IMPORTE_DEL_CONTRATO_COMPARTIDO),
            ("B78891421", "1", 2, IMPORTE_DEL_CONTRATO_COMPARTIDO),
        ]
        assert sum(1 for f in filas if f[4]) == 1

    def test_el_total_de_v_cobertura_lo_cuenta_una_vez(self, conn):
        # Es el único anuncio de la base: el total es su importe, una vez, y
        # todo él es dinero de un lote compartido.
        self._proyectado(conn)
        with conn.cursor() as cur:
            cur.execute(
                "SELECT numerador, denominador FROM v_cobertura"
                " WHERE libro = 'contratos' AND figura = 'dinero en lotes compartidos'"
            )
            assert cur.fetchall() == [
                (IMPORTE_DEL_CONTRATO_COMPARTIDO, IMPORTE_DEL_CONTRATO_COMPARTIDO),
            ]


@pytest.mark.db
class TestLoQueElAnuncioYaNoTraeSeCierra:
    """§2.1, cerrar los ausentes, lote a lote. Primera pasada: el anuncio de
    verdad, 35 vigentes. Segunda: el BOE lo corrige."""

    def test_un_adjudicatario_que_desaparece_de_su_lote_se_cierra(self, conn, monkeypatch):
        _proyectado_el_acuerdo(conn)
        _releer(
            monkeypatch,
            lambda cs: [c for c in cs if (c.lote, c.nif_adjudicatario) != ("1", "B50629187")],
        )

        r = proyeccion_boe.proyectar_ventana(conn, VENTANA)

        assert (r.retirados, r.sustituidos) == (1, 0)
        assert (r.contratos, r.sin_cambios) == (34, 34)
        assert _cerrados_del_acuerdo(conn) == [("1", "B50629187")]
        assert len(_vigentes_del_acuerdo(conn)) == 34
        # Cerrado, no borrado: las 35 versiones siguen en la tabla.
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM contrato")
            assert cur.fetchone()[0] == ADJUDICATARIOS_DEL_ACUERDO

    def test_un_adjudicatario_sustituido_por_otro_en_su_lote_es_sustituido(
        self, conn, monkeypatch
    ):
        _proyectado_el_acuerdo(conn)

        def sustituir(cs):
            # B85432805 gana los lotes 3, 4 y 5 pero no el 1: la corrección le
            # da el puesto de B50629187 en el lote 1.
            return [
                _rehecho(c, nif_adjudicatario="B85432805")
                if (c.lote, c.nif_adjudicatario) == ("1", "B50629187") else c
                for c in cs
            ]

        _releer(monkeypatch, sustituir)

        r = proyeccion_boe.proyectar_ventana(conn, VENTANA)

        # Un cambio de clave es una fila nueva más una cerrada, no `modificado`.
        assert (r.contratos, r.sin_cambios) == (35, 34)
        assert (r.retirados, r.sustituidos) == (1, 1)
        assert _cerrados_del_acuerdo(conn) == [("1", "B50629187")]
        assert ("1", "B85432805") in _vigentes_del_acuerdo(conn)

    def test_un_lote_que_desaparece_cierra_todos_sus_adjudicatarios(self, conn, monkeypatch):
        _proyectado_el_acuerdo(conn)
        _releer(monkeypatch, lambda cs: [c for c in cs if c.lote != "5"])

        r = proyeccion_boe.proyectar_ventana(conn, VENTANA)

        assert (r.retirados, r.sustituidos) == (6, 0)
        assert [lote for lote, _ in _cerrados_del_acuerdo(conn)] == ["5"] * 6
        assert {lote for lote, _ in _vigentes_del_acuerdo(conn)} == {"1", "2", "3", "4"}

    def test_un_lote_con_una_fila_rechazada_no_se_toca_y_los_otros_si(
        self, conn, monkeypatch
    ):
        # La segunda pasada quita un adjudicatario del lote 1 y otro del lote 2,
        # y la base rechaza una fila del lote 2 (S9b): la corrección le pone un
        # importe negativo, con su `fila_hash` rehecho para que sea un cambio
        # y llegue a la base. El ausente del lote 1 se cierra; el del lote 2
        # sigue vigente: una fila que no se entendió no es una fila ausente, y
        # su lote no se toca.
        _proyectado_el_acuerdo(conn)

        def corregir(cs):
            return [
                _rehecho(c, importe_adjudicacion=Decimal("-1"))
                if (c.lote, c.nif_adjudicatario) == ("2", "A47329180") else c
                for c in cs
                if (c.lote, c.nif_adjudicatario) not in {("1", "B50629187"), ("2", "B50629187")}
            ]

        _releer(monkeypatch, corregir)

        r = proyeccion_boe.proyectar_ventana(conn, VENTANA)

        assert r.cuarentenados == 1
        assert (r.retirados, r.sustituidos) == (1, 0)
        assert _cerrados_del_acuerdo(conn) == [("1", "B50629187")]
        assert ("2", "B50629187") in _vigentes_del_acuerdo(conn)
        # La fila rechazada sigue con su versión de antes, vigente.
        assert ("2", "A47329180") in _vigentes_del_acuerdo(conn)
        assert len(_vigentes_del_acuerdo(conn)) == 34
        ((_, invariante, detalle),) = contratos.cuarentena_pendiente(conn, VENTANA)
        assert (invariante, detalle) == (
            "contrato_incoherente", "lote 2: contrato_importe_no_negativo",
        )

    def test_si_el_parser_no_lo_entiende_no_cierra_nada(self, conn):
        _proyectado_el_acuerdo(conn)
        # El BOE publica otra versión que el parser no entiende: la última
        # observación de L0 va a cuarentena y lo vigente se queda como estaba.
        _guardar_anuncio(
            conn, ACUERDO_MARCO,
            _fixtura(ACUERDO_MARCO).replace("Adjudicatarios", "Agraciados"),
        )

        r = proyeccion_boe.proyectar_ventana(conn, VENTANA)

        assert (r.cuarentenados, r.contratos, r.retirados) == (1, 0, 0)
        assert len(_vigentes_del_acuerdo(conn)) == ADJUDICATARIOS_DEL_ACUERDO
        assert _cerrados_del_acuerdo(conn) == []

    def test_volver_a_correr_la_correccion_no_escribe_nada(self, conn, monkeypatch):
        _proyectado_el_acuerdo(conn)
        _releer(monkeypatch, lambda cs: [c for c in cs if c.lote != "5"])
        proyeccion_boe.proyectar_ventana(conn, VENTANA)
        anotada = _ConexionQueAnota(conn)

        r = proyeccion_boe.proyectar_ventana(anotada, VENTANA)

        assert (r.retirados, r.sustituidos) == (0, 0)
        assert anotada.escrituras() == []


class TestLosRetiradosSeInforman:
    """Sin base: las dos líneas del parte y el resumen del rango."""

    def _resultado(self) -> proyeccion_boe.Resultado:
        return proyeccion_boe.Resultado(
            ventana=VENTANA, documentos=46, formalizaciones=29, sin_adjudicacion=17,
            contratos=30, sin_cambios=29, cuarentenados=0, retirados=3, sustituidos=1,
        )

    def test_la_linea_del_dia_los_nombra(self, capsys):
        proyeccion_boe._informar(self._resultado())
        assert "3 retirados (1 sustituidos por otro adjudicatario)" in capsys.readouterr().out

    def test_la_linea_de_una_ventana_suelta_los_nombra(self, monkeypatch, capsys):
        monkeypatch.setattr(
            proyeccion_boe, "proyectar_ventana", lambda conn, ventana: self._resultado()
        )
        proyeccion_boe._main_una_ventana(None, VENTANA)
        assert "3 retirados (1 sustituidos por otro adjudicatario)" in capsys.readouterr().out

    def test_el_resumen_del_rango_los_suma(self, monkeypatch):
        _plan_de_ventanas(
            monkeypatch,
            {
                "2025-01-01": proyeccion_boe.Resultado(
                    ventana="2025-01-01", documentos=5, formalizaciones=5,
                    sin_adjudicacion=0, contratos=5, sin_cambios=5, cuarentenados=0,
                    retirados=2, sustituidos=1),
                "2025-01-02": proyeccion_boe.Resultado(
                    ventana="2025-01-02", documentos=3, formalizaciones=3,
                    sin_adjudicacion=0, contratos=3, sin_cambios=3, cuarentenados=0,
                    retirados=4, sustituidos=0),
            },
        )
        resumen = proyeccion_boe.proyectar(
            _ConexionDePapel(), date(2025, 1, 1), date(2025, 1, 2)
        )
        assert (resumen["retirados"], resumen["sustituidos"]) == (6, 1)


# ---------------------------------------------------------------------------
# S9e: un anuncio con lotes escritos y en cuarentena (`parciales`)
# ---------------------------------------------------------------------------


@pytest.mark.db
class TestLosAnunciosParcialesSeCuentan:
    """`parciales` es un subconjunto de `cuarentenados`: los anuncios que van a
    cuarentena por el camino del lote rechazado **después de escribir al menos
    uno de sus lotes**. Los tres controles negativos importan tanto como el
    positivo: un contador que sumara siempre que hay rechazados, o en los otros
    dos caminos, pasaría el caso feliz."""

    def test_un_lote_rechazado_y_otro_bueno_es_un_anuncio_parcial(self, conn, monkeypatch):
        _tres_anuncios_con_uno_de_tres_lotes(conn)
        _rechazar_el_lote(monkeypatch, ANUNCIO_DE_TRES_LOTES, "2")

        r = proyeccion_boe.proyectar_ventana(conn, VENTANA)

        assert (r.cuarentenados, r.parciales) == (1, 1)
        assert r.contratos == 4

    def test_dos_lotes_rechazados_y_uno_bueno_siguen_siendo_un_solo_anuncio_parcial(
        self, conn, monkeypatch
    ):
        _tres_anuncios_con_uno_de_tres_lotes(conn)
        real = contratos.guardar_contrato

        def guardar(conn, contrato, **kwargs):
            if contrato.documento_id == ANUNCIO_DE_TRES_LOTES and contrato.lote in ("1", "3"):
                contrato = contrato._replace(importe_adjudicacion=Decimal("-1"))
            return real(conn, contrato, **kwargs)

        monkeypatch.setattr(contratos, "guardar_contrato", guardar)
        r = proyeccion_boe.proyectar_ventana(conn, VENTANA)

        assert (r.cuarentenados, r.parciales) == (1, 1)

    def test_con_todos_los_lotes_rechazados_es_una_cuarentena_entera(self, conn, monkeypatch):
        """El control que mata `parciales += 1` siempre que `rechazados` no
        esté vacío. `contratos` sólo cuenta los dos anuncios de un lote: no
        queda ningún lote del anuncio rechazado."""
        _tres_anuncios_con_uno_de_tres_lotes(conn)
        real = contratos.guardar_contrato

        def guardar(conn, contrato, **kwargs):
            if contrato.documento_id == ANUNCIO_DE_TRES_LOTES:
                contrato = contrato._replace(importe_adjudicacion=Decimal("-1"))
            return real(conn, contrato, **kwargs)

        monkeypatch.setattr(contratos, "guardar_contrato", guardar)
        r = proyeccion_boe.proyectar_ventana(conn, VENTANA)

        assert (r.cuarentenados, r.parciales, r.contratos) == (1, 0, 2)

    def test_una_cuarentena_del_parser_no_es_parcial(self, conn):
        _guardar_anuncio(conn, "BOE-B-2025-8983", _fixtura("BOE-B-2025-8983"))
        _guardar_anuncio(
            conn, ANUNCIO_DE_TRES_LOTES,
            _con_tercer_lote(_fixtura(ANUNCIO_DE_TRES_LOTES)).replace(
                "Adjudicatarios", "Agraciados"
            ),
        )

        r = proyeccion_boe.proyectar_ventana(conn, VENTANA)

        assert (r.cuarentenados, r.parciales) == (1, 0)
        assert r.contratos == 1

    def test_una_cuarentena_de_clave_repetida_no_es_parcial(self, conn, monkeypatch):
        real = anuncios.parsear

        def parsear(texto, documento_id):
            salida = real(texto, documento_id)
            if documento_id != ACUERDO_MARCO or isinstance(
                salida, anuncios.ContratoEnCuarentena
            ):
                return salida
            primero = salida[0]
            return [
                *salida,
                _rehecho(primero, nif_adjudicatario=primero.nif_adjudicatario.lower()),
            ]

        monkeypatch.setattr(anuncios, "parsear", parsear)

        r = _proyectado_el_acuerdo(conn)

        assert (r.cuarentenados, r.parciales, r.contratos) == (1, 0, 0)

    def test_una_segunda_pasada_mantiene_el_anuncio_como_parcial(self, conn, monkeypatch):
        """Los lotes que salen `sin_cambios` cuentan como escritos: el anuncio
        sigue teniendo contrato vigente, y contarlo como cuarentena entera haría
        que volver a correr un día con contratos vigentes parase la corrida.

        Cifras de la segunda pasada, de la fixtura: tres anuncios (1 lote, 3
        lotes, 1 lote). El lote 2 del segundo se rechaza en las dos pasadas, así
        que nunca se escribe. Segunda pasada: los lotes 1 y 3 del segundo salen
        `sin_cambios` (2) y los otros dos anuncios también (2), luego
        `sin_cambios == 4`. El anuncio rechazado va a cuarentena una vez
        (`cuarentenados == 1`) con dos lotes sin cambios (`parciales == 1`), y
        su fila pendiente ya existía abierta, así que no es una reapertura
        (`reabiertas == 0`)."""
        _tres_anuncios_con_uno_de_tres_lotes(conn)
        _rechazar_el_lote(monkeypatch, ANUNCIO_DE_TRES_LOTES, "2")

        primera = proyeccion_boe.proyectar_ventana(conn, VENTANA)
        segunda = proyeccion_boe.proyectar_ventana(conn, VENTANA)

        assert (primera.cuarentenados, primera.parciales) == (1, 1)
        assert (
            segunda.cuarentenados, segunda.parciales, segunda.reabiertas, segunda.sin_cambios,
        ) == (1, 1, 0, 4)

    def test_un_dia_limpio_no_tiene_parciales(self, conn):
        _tres_anuncios_con_uno_de_tres_lotes(conn)
        r = proyeccion_boe.proyectar_ventana(conn, VENTANA)
        assert (r.cuarentenados, r.parciales) == (0, 0)


class TestLaGuardaDeDiaNoCuentaLosParciales:
    def test_un_dia_con_todo_en_cuarentena_pero_con_lotes_escritos_no_para(self):
        _dia(formalizaciones=2, cuarentenados=2, parciales=1)

    def test_un_dia_de_un_solo_anuncio_parcial_no_para_la_corrida(self):
        """La razón de ser del cambio: sin suelo de denominador, un lote suelto
        rechazado en un día de un anuncio pararía el año entero."""
        _dia(formalizaciones=1, cuarentenados=1, parciales=1)

    def test_una_parcial_basta_para_que_el_dia_no_sea_entero(self):
        """Cualquier `parciales > 0` significa que el día no es entero: la
        resta `cuarentenados - parciales` (2) queda bajo las 3 formalizaciones
        y la guarda no salta."""
        _dia(formalizaciones=3, cuarentenados=3, parciales=1)


class TestLaGuardaDeRangoCuentaLosParciales:
    def test_sube_igual_con_o_sin_parciales(self):
        for parciales in (0, 3, 11):
            with pytest.raises(proyeccion_boe.CuotaDeCuarentenaDeRangoExcedida):
                _rango(formalizaciones=40, cuarentenados=11, parciales=parciales)

    def test_no_sube_en_el_umbral_aunque_haya_parciales(self):
        _rango(formalizaciones=40, cuarentenados=10, parciales=10)

    def test_el_valor_por_defecto_deja_validas_las_llamadas_anteriores(self):
        with pytest.raises(proyeccion_boe.CuotaDeCuarentenaDeRangoExcedida) as excinfo:
            _rango(formalizaciones=40, cuarentenados=11)
        assert excinfo.value.parciales == 0
        assert "con lotes escritos" not in str(excinfo.value)

    def test_el_mensaje_nombra_cuantas_tenian_lotes_escritos(self):
        with pytest.raises(proyeccion_boe.CuotaDeCuarentenaDeRangoExcedida) as excinfo:
            _rango(formalizaciones=40, cuarentenados=11, parciales=4)

        assert (
            "11 de las 40 formalizaciones que L0 sostuvo para las 2 ventana(s) "
            "del rango que se llegaron a proyectar en cuarentena (27.500%), "
            "4 de ellas con lotes escritos, por encima de la cuota"
        ) in str(excinfo.value)


class TestLosParcialesViajanPorElRango:
    """Sin base: el plan de ventanas y la fábrica `_resultado`."""

    def test_el_resumen_los_suma(self, monkeypatch):
        _plan_de_ventanas(
            monkeypatch,
            {
                "2025-01-01": _resultado("2025-01-01", 100, 1, parciales=1),
                "2025-01-02": _resultado("2025-01-02", 100, 2, parciales=2),
            },
        )
        resumen = proyeccion_boe.proyectar(
            _ConexionDePapel(), date(2025, 1, 1), date(2025, 1, 2)
        )
        assert (resumen["cuarentenados"], resumen["parciales"]) == (3, 3)

    def test_un_dia_de_un_anuncio_parcial_no_para_proyectar(self, monkeypatch):
        _plan_de_ventanas(
            monkeypatch, {"2025-01-01": _resultado("2025-01-01", 1, 1, parciales=1)}
        )
        resumen = proyeccion_boe.proyectar(
            _ConexionDePapel(), date(2025, 1, 1), date(2025, 1, 1)
        )
        assert (resumen["ventanas"], resumen["parciales"]) == (1, 1)

    def test_el_mismo_dia_con_la_cuarentena_entera_si_para_proyectar(self, monkeypatch):
        _plan_de_ventanas(
            monkeypatch, {"2025-01-01": _resultado("2025-01-01", 1, 1, parciales=0)}
        )
        with pytest.raises(proyeccion_boe.DiaEnteroEnCuarentena):
            proyeccion_boe.proyectar(_ConexionDePapel(), date(2025, 1, 1), date(2025, 1, 1))

    def test_la_cuota_de_rango_ve_los_parciales_acumulados(self, monkeypatch):
        """La de día calla (todo parcial) y la de rango habla: es el reparto
        de DS9e-2, de punta a punta por `proyectar`."""
        _plan_de_ventanas(
            monkeypatch,
            {
                "2025-01-01": _resultado("2025-01-01", 20, 20, parciales=20),
                "2025-01-02": _resultado("2025-01-02", 20, 20, parciales=20),
            },
        )
        with pytest.raises(proyeccion_boe.CuotaDeCuarentenaDeRangoExcedida) as excinfo:
            proyeccion_boe.proyectar(_ConexionDePapel(), date(2025, 1, 1), date(2025, 1, 2))

        assert excinfo.value.parciales == 40
        assert "40 de ellas con lotes escritos" in str(excinfo.value)
        assert excinfo.value.resumen["parciales"] == 40


class TestLosParcialesSeInforman:
    def _resultado(self, parciales: int = 2) -> proyeccion_boe.Resultado:
        return proyeccion_boe.Resultado(
            ventana=VENTANA, documentos=46, formalizaciones=29, sin_adjudicacion=17,
            contratos=30, sin_cambios=29, cuarentenados=3, reabiertas=1,
            parciales=parciales,
        )

    def test_la_linea_de_la_ventana_los_nombra_dentro_del_parentesis_de_cuarentena(
        self, capsys
    ):
        proyeccion_boe._informar(self._resultado())
        assert (
            "3 en cuarentena (1 de ellas ya se habían dado por resueltas, "
            "2 con lotes escritos)"
        ) in capsys.readouterr().out

    def test_la_linea_de_una_ventana_suelta_los_nombra_y_sale_con_uno(
        self, monkeypatch, capsys
    ):
        monkeypatch.setattr(
            proyeccion_boe, "proyectar_ventana", lambda conn, ventana: self._resultado()
        )
        monkeypatch.setattr(
            proyeccion_boe.db_contratos, "cuarentena_pendiente",
            lambda conn, ventana: [("BOE-B-2025-1", "contrato_incoherente", "lote 2: x")],
        )
        with pytest.raises(SystemExit) as excinfo:
            proyeccion_boe._main_una_ventana(None, VENTANA)

        assert excinfo.value.code == 1
        assert (
            f"{VENTANA}: 3 de 29 formalizaciones en cuarentena (2 con lotes escritos)"
        ) in capsys.readouterr().err

    def test_la_linea_del_final_del_rango_los_nombra_cuando_hay(self, monkeypatch, capsys):
        dias = _dias(date(2025, 1, 1), date(2025, 1, 5))
        plan = {dia: _resultado(dia, FORMALIZACIONES_DEL_DIA, 2, parciales=1) for dia in dias}

        salida = _main_con_plan(monkeypatch, plan, dias[0], dias[-1])

        assert (
            "10 de las 145 formalizaciones que L0 sostuvo para las 5 ventana(s) "
            "del rango que se llegaron a proyectar en cuarentena, "
            "5 de ellas con lotes escritos: por debajo de la cuota"
        ) in str(salida)
        assert "'parciales': 5" in capsys.readouterr().out

    def test_la_linea_del_final_del_rango_calla_sin_parciales(self, monkeypatch):
        dias = _dias(date(2025, 1, 1), date(2025, 1, 5))
        plan = {dia: _resultado(dia, FORMALIZACIONES_DEL_DIA, 2) for dia in dias}

        salida = _main_con_plan(monkeypatch, plan, dias[0], dias[-1])

        assert "con lotes escritos" not in str(salida)
        assert "en cuarentena: por debajo de la cuota" in str(salida)


# --- B11: un día vacío por la fuente no es un fallo ---------------------------
#
# Diseño `docs/superpowers/specs/2026-10-16-arreglos-baratos-design.md` §B11.
# Un día sin anuncios en L0 cuya ÚLTIMA observación es `sin_edicion` (no hubo
# sumario) o `sin_5a` (el sumario no traía 5A) está vacío por la fuente: no es
# un fallo, no aporta denominador y no cambia el código de salida. Cualquier
# otra última observación -- ninguna, `fallo`, `incompleto`, `completo` -- sigue
# siendo `VentanaSinDocumentos`: "no recogido", o L0 contradiciendo su propia
# observación, que es peor.


def _observar(conn, ventana: str, desenlace: str, hora: int = 10) -> None:
    """Una observación de `ventana` con las cifras que su desenlace exige
    (`observaciones_boe_desenlace_coherente`), a la hora `hora` de ese día."""
    por_desenlace: dict[str, dict[str, Any]] = {
        "sin_edicion": {},
        "sin_5a": {"sumario_id": "BOE-S-2025-60", "declarados": 0, "almacenados": 0},
        "completo": {"sumario_id": "BOE-S-2025-60", "declarados": 3, "almacenados": 3},
        "incompleto": {"sumario_id": "BOE-S-2025-60", "declarados": 3, "almacenados": 1},
        "fallo": {"error": "ReadTimeout"},
    }
    cifras = por_desenlace[desenlace]
    observaciones_boe.registrar_observacion(
        conn, ventana=ventana, desenlace=desenlace,
        observado_en=datetime.fromisoformat(f"{ventana}T{hora:02d}:00:00").replace(
            tzinfo=timezone.utc),
        **cifras,
    )


@pytest.mark.db
class TestUnDiaVacioPorLaFuente:
    @pytest.mark.parametrize("desenlace", ["sin_edicion", "sin_5a"])
    def test_la_ultima_observacion_dice_por_que_esta_vacio(self, conn, desenlace):
        _observar(conn, VENTANA, desenlace)

        with pytest.raises(proyeccion_boe.VentanaVaciaPorLaFuente) as excinfo:
            proyeccion_boe.proyectar_ventana(conn, VENTANA)

        assert excinfo.value.ventana == VENTANA
        assert excinfo.value.desenlace == desenlace
        # No es un fallo de ingesta: ningún `except ErrorIngesta` lo cuenta.
        assert not isinstance(excinfo.value, ErrorIngesta)

    @pytest.mark.parametrize("desenlace", [None, "fallo", "incompleto", "completo"])
    def test_cualquier_otra_ultima_observacion_sigue_siendo_un_fallo(self, conn, desenlace):
        if desenlace is not None:
            _observar(conn, VENTANA, desenlace)

        with pytest.raises(proyeccion_boe.VentanaSinDocumentos) as excinfo:
            proyeccion_boe.proyectar_ventana(conn, VENTANA)

        mensaje = str(excinfo.value)
        assert f"recogida_boe {VENTANA}" in mensaje
        if desenlace is None:
            assert "ninguna observación" in mensaje
        else:
            assert f"la última observación del BOE es {desenlace!r}" in mensaje
        # `completo` e `incompleto` dicen que hubo anuncios: L0 contradice su
        # propia observación, y el mensaje lo nombra.
        assert ("contradice" in mensaje) == (desenlace in ("completo", "incompleto"))

    def test_manda_la_ultima_observacion_y_no_la_primera(self, conn):
        # Un domingo mal observado primero (`fallo`) y bien después: vacío.
        _observar(conn, VENTANA_ANTERIOR, "fallo", hora=8)
        _observar(conn, VENTANA_ANTERIOR, "sin_edicion", hora=9)
        # Y al revés: lo último que se sabe es un fallo.
        _observar(conn, VENTANA, "sin_edicion", hora=8)
        _observar(conn, VENTANA, "fallo", hora=9)

        with pytest.raises(proyeccion_boe.VentanaVaciaPorLaFuente):
            proyeccion_boe.proyectar_ventana(conn, VENTANA_ANTERIOR)
        with pytest.raises(proyeccion_boe.VentanaSinDocumentos):
            proyeccion_boe.proyectar_ventana(conn, VENTANA)

    def test_en_un_rango_no_es_un_fallo_ni_aporta_denominador(self, conn):
        _cargar_l0(conn, ventana=VENTANA_ANTERIOR, desplazamiento=100_000)
        _cargar_l0(conn, ventana=VENTANA, desplazamiento=0)
        _observar(conn, VENTANA_INTERMEDIA, "sin_edicion")

        resumen = proyeccion_boe.proyectar(conn, RANGO_DESDE, RANGO_HASTA)

        assert resumen["fallos"] == 0
        assert resumen["ventanas_con_fallo"] == []
        assert resumen["vacias_por_la_fuente"] == {VENTANA_INTERMEDIA: "sin_edicion"}
        assert resumen["ventanas"] == 2
        assert resumen["formalizaciones"] == 2 * FORMALIZACIONES_DEL_DIA

    def _correr(self, conn, monkeypatch, capsys, *argumentos: str):
        monkeypatch.setattr(proyeccion_boe, "abrir", lambda: conn)
        monkeypatch.setattr(proyeccion_boe.sys, "argv", ["proyeccion_boe", *argumentos])
        codigo: int | str | None = 0
        try:
            proyeccion_boe._main()
        except SystemExit as exc:
            codigo = exc.code
        return codigo, capsys.readouterr()

    def test_un_rango_con_un_domingo_sale_cero_y_lo_nombra(self, conn, monkeypatch, capsys):
        _cargar_l0(conn, ventana=VENTANA_ANTERIOR, desplazamiento=100_000)
        _cargar_l0(conn, ventana=VENTANA, desplazamiento=0)
        _observar(conn, VENTANA_INTERMEDIA, "sin_edicion")

        codigo, salida = self._correr(conn, monkeypatch, capsys, VENTANA_ANTERIOR, VENTANA)

        assert codigo == 0
        assert "ninguna guarda lo paró" in salida.out
        assert f"'vacias_por_la_fuente': {{'{VENTANA_INTERMEDIA}': 'sin_edicion'}}" in salida.out
        assert "'fallos': 0" in salida.out
        assert salida.err == ""

    def test_un_rango_con_un_dia_sin_recoger_sigue_saliendo_distinto_de_cero(
        self, conn, monkeypatch, capsys
    ):
        # 03-10 vacío por la fuente, 03-11 sin recoger, 03-12 proyectado: el
        # recuento de fallos se cuenta sobre las tres ventanas del rango.
        _cargar_l0(conn, ventana=VENTANA, desplazamiento=0)
        _observar(conn, VENTANA_ANTERIOR, "sin_5a")

        codigo, salida = self._correr(conn, monkeypatch, capsys, VENTANA_ANTERIOR, VENTANA)

        assert codigo == (
            f"1 de 3 ventanas fallaron y NO aportan denominador a ninguna tasa:"
            f" {VENTANA_INTERMEDIA}"
        )
        assert f"'vacias_por_la_fuente': {{'{VENTANA_ANTERIOR}': 'sin_5a'}}" in salida.out

    @pytest.mark.parametrize("desenlace, motivo", [
        ("sin_edicion", "el BOE no publicó sumario ese día"),
        ("sin_5a", "el sumario de ese día no trae la sección 5A"),
    ])
    def test_una_ventana_suelta_vacia_por_la_fuente_sale_cero_y_dice_por_que(
        self, conn, monkeypatch, capsys, desenlace, motivo
    ):
        _observar(conn, VENTANA, desenlace)

        codigo, salida = self._correr(conn, monkeypatch, capsys, VENTANA)

        assert codigo == 0
        assert salida.out == (
            f"{VENTANA}: 0 anuncios en L0 y la última observación del BOE es {desenlace}"
            f" ({motivo}): vacío por la fuente, no es un fallo; nada que proyectar\n"
        )
        assert salida.err == ""


class TestLaParadaLlevaLasVaciasPorLaFuente:
    def test_el_parte_parcial_las_nombra(self, monkeypatch):
        dias = _dias(date(2025, 1, 5), date(2025, 1, 7))
        plan = {
            dias[0]: proyeccion_boe.VentanaVaciaPorLaFuente(dias[0], "sin_edicion"),
            dias[1]: _resultado(dias[1], FORMALIZACIONES_DEL_DIA, FORMALIZACIONES_DEL_DIA),
            dias[2]: _resultado(dias[2], FORMALIZACIONES_DEL_DIA, 0),
        }
        _plan_de_ventanas(monkeypatch, plan)

        with pytest.raises(proyeccion_boe.DiaEnteroEnCuarentena) as excinfo:
            proyeccion_boe.proyectar(_ConexionDePapel(), date(2025, 1, 5), date(2025, 1, 7))

        assert excinfo.value.resumen is not None
        assert excinfo.value.resumen["vacias_por_la_fuente"] == {dias[0]: "sin_edicion"}
        assert excinfo.value.resumen["fallos"] == 0
        assert excinfo.value.con_fallo == ()

    def test_dos_corridas_no_comparten_las_vacias(self, monkeypatch):
        # El resumen sale de `_RESUMEN_CERO`, y `dict()` no copia el dict de
        # dentro: sin uno nuevo en cada corrida, la segunda heredaría los
        # domingos de la primera.
        domingo, lunes = "2025-01-05", "2025-01-06"
        _plan_de_ventanas(monkeypatch, {
            domingo: proyeccion_boe.VentanaVaciaPorLaFuente(domingo, "sin_edicion"),
            lunes: _resultado(lunes, FORMALIZACIONES_DEL_DIA, 0),
        })
        primera = proyeccion_boe.proyectar(
            _ConexionDePapel(), date(2025, 1, 5), date(2025, 1, 5))
        segunda = proyeccion_boe.proyectar(
            _ConexionDePapel(), date(2025, 1, 6), date(2025, 1, 6))

        assert primera["vacias_por_la_fuente"] == {domingo: "sin_edicion"}
        assert segunda["vacias_por_la_fuente"] == {}


# --- El registro de eventos (diseño 2026-10-20-registro) ----------------------


class TestRegistroDeEventos:
    """`proyectar` deja `proyeccion.ventana` por ventana, `proyeccion.vacia` por
    un día que la fuente dejó vacío, `proyeccion.ventana_fallida`,
    `proyeccion.parada` y `proyeccion.rango`, todos con `fuente` boe."""

    def test_un_rango_limpio_deja_una_proyeccion_ventana_por_dia_y_el_rango_en_info(
        self, monkeypatch
    ):
        dias = _dias(date(2025, 1, 1), date(2025, 1, 3))
        _plan_de_ventanas(
            monkeypatch, {dia: _resultado(dia, FORMALIZACIONES_DEL_DIA, 2) for dia in dias}
        )

        with capturado() as eventos:
            proyeccion_boe.proyectar(_ConexionDePapel(), date(2025, 1, 1), date(2025, 1, 3))

        ventanas = eventos.de("proyeccion.ventana")
        assert [e["ventana"] for e in ventanas] == dias
        assert {e["level"] for e in ventanas} == {"INFO"}
        assert {e["fuente"] for e in ventanas} == {"boe"}
        assert {(e["formalizaciones"], e["cuarentenados"]) for e in ventanas} == {
            (FORMALIZACIONES_DEL_DIA, 2)
        }
        (rango,) = eventos.de("proyeccion.rango")
        assert rango["level"] == "INFO"
        assert rango["fuente"] == "boe"
        assert (rango["desde"], rango["hasta"]) == ("2025-01-01", "2025-01-03")
        assert rango["ventanas"] == 3
        assert rango["fallos"] == 0

    def test_una_ventana_sin_documentos_deja_su_motivo_en_error_y_el_rango_en_warning(
        self, monkeypatch
    ):
        dias = _dias(date(2025, 1, 1), date(2025, 1, 3))
        plan = {dia: _resultado(dia, FORMALIZACIONES_DEL_DIA, 0) for dia in dias}
        plan[dias[1]] = proyeccion_boe.VentanaSinDocumentos("no hay anuncios")
        _plan_de_ventanas(monkeypatch, plan)

        with capturado() as eventos:
            proyeccion_boe.proyectar(_ConexionDePapel(), date(2025, 1, 1), date(2025, 1, 3))

        assert [e["ventana"] for e in eventos.de("proyeccion.ventana")] == [dias[0], dias[2]]
        (fallida,) = eventos.de("proyeccion.ventana_fallida")
        assert fallida["level"] == "ERROR"
        assert fallida["fuente"] == "boe"
        assert fallida["ventana"] == dias[1]
        assert fallida["motivo"] == "VentanaSinDocumentos"
        assert "error" not in fallida
        (rango,) = eventos.de("proyeccion.rango")
        assert rango["level"] == "WARNING"
        assert rango["fallos"] == 1
        assert rango["ventanas_con_fallo"] == [dias[1]]
        assert "motivos_de_fallo" not in rango

    def test_el_mensaje_de_una_ventana_fallida_se_corta_a_400_caracteres(self, monkeypatch):
        dia = "2025-01-02"
        _plan_de_ventanas(
            monkeypatch, {dia: proyeccion_boe.VentanaSinDocumentos("x" * 1000)}
        )

        with capturado() as eventos:
            resumen = proyeccion_boe.proyectar(
                _ConexionDePapel(), date(2025, 1, 2), date(2025, 1, 2)
            )

        (fallida,) = eventos.de("proyeccion.ventana_fallida")
        assert "error" not in fallida and "x" * 50 not in str(fallida)
        (rango,) = eventos.de("proyeccion.rango")
        assert "motivos_de_fallo" not in rango and "x" * 50 not in str(rango)
        # El mensaje sigue, cortado, en el resumen que devuelve la función.
        mensaje = resumen["motivos_de_fallo"][dia]
        assert len(mensaje) == proyeccion_boe.LARGO_DEL_ERROR
        assert mensaje.endswith("x" * 100)

    def test_un_dia_vacio_por_la_fuente_deja_proyeccion_vacia_en_info_y_ningun_fallo(
        self, monkeypatch
    ):
        domingo, lunes = "2025-01-05", "2025-01-06"
        _plan_de_ventanas(monkeypatch, {
            domingo: proyeccion_boe.VentanaVaciaPorLaFuente(domingo, "sin_edicion"),
            lunes: _resultado(lunes, FORMALIZACIONES_DEL_DIA, 0),
        })

        with capturado() as eventos:
            proyeccion_boe.proyectar(_ConexionDePapel(), date(2025, 1, 5), date(2025, 1, 6))

        (vacia,) = eventos.de("proyeccion.vacia")
        assert vacia["level"] == "INFO"
        assert vacia["fuente"] == "boe"
        assert vacia["ventana"] == domingo
        assert vacia["desenlace"] == "sin_edicion"
        assert [e["ventana"] for e in eventos.de("proyeccion.ventana")] == [lunes]
        assert eventos.de("proyeccion.ventana_fallida") == []
        (rango,) = eventos.de("proyeccion.rango")
        assert rango["level"] == "INFO"
        assert rango["vacias_por_la_fuente"] == {domingo: "sin_edicion"}

    @pytest.mark.db
    def test_un_domingo_sin_edicion_de_la_base_deja_proyeccion_vacia(self, conn):
        _cargar_l0(conn, ventana=VENTANA_ANTERIOR, desplazamiento=100_000)
        _cargar_l0(conn, ventana=VENTANA, desplazamiento=0)
        _observar(conn, VENTANA_INTERMEDIA, "sin_edicion")

        with capturado() as eventos:
            proyeccion_boe.proyectar(conn, RANGO_DESDE, RANGO_HASTA)

        (vacia,) = eventos.de("proyeccion.vacia")
        assert (vacia["ventana"], vacia["desenlace"]) == (VENTANA_INTERMEDIA, "sin_edicion")
        assert [e["ventana"] for e in eventos.de("proyeccion.ventana")] == [
            VENTANA_ANTERIOR,
            VENTANA,
        ]
        assert eventos.de("proyeccion.ventana_fallida") == []

    def test_la_cuota_de_cuarentena_del_rango_deja_proyeccion_parada_en_error(self, monkeypatch):
        dias = _dias(date(2025, 1, 1), date(2025, 1, 31))
        _plan_de_ventanas(
            monkeypatch, {dia: _resultado(dia, FORMALIZACIONES_DEL_DIA, 12) for dia in dias}
        )

        with capturado() as eventos:
            with pytest.raises(proyeccion_boe.CuotaDeCuarentenaDeRangoExcedida) as parado:
                proyeccion_boe.proyectar(
                    _ConexionDePapel(), date(2025, 1, 1), date(2025, 1, 31)
                )

        assert [e["ventana"] for e in eventos.de("proyeccion.ventana")] == dias[:2]
        (parada,) = eventos.de("proyeccion.parada")
        # El evento no lleva los motivos; el resumen de la excepción sí (T2d).
        assert "motivos_de_fallo" not in parada
        assert "motivos_de_fallo" in parado.value.resumen
        assert parada["level"] == "ERROR"
        assert parada["fuente"] == "boe"
        assert parada["motivo"] == "CuotaDeCuarentenaDeRangoExcedida"
        assert parada["ventana"] == "2025-01-02"
        assert parada["ventanas"] == 2
        assert parada["cuarentenados"] == 24
        assert eventos.de("proyeccion.rango") == []
