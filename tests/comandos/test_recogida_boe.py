"""El conductor del BOE: orden de escritura, cobertura y código de salida.

Tres hechos distintos sobre un día, y ninguno puede leerse como otro:

- **sin edición** -- domingo, el BOE no publicó, 404 observado (no supuesto);
- **sin 5A** -- se publicó edición y esa edición no trae anuncios de
  contratación (medido el 2025-01-01: miércoles corriente con secciones `1`,
  `2A`, `2B` y `3`);
- **incompleto** -- el sumario declaró anuncios y alguno no está en disco.

Los dos primeros son días completos y salen 0; el tercero sale 1. Colapsar
los dos primeros en uno es exactamente la conflación que `Seccion5AAusente`
tenía dentro y que se partió en `SinSeccion5A` y `SumarioIlegible`, así que
aquí se fijan por separado en el tipo, en la salida y en el código de salida.

No sale ni un socket: todo va por `httpx.MockTransport`, como
`tests/red/test_cliente_texto.py`.
"""

import json
import sys
from datetime import date

import httpx
import pytest

from boe_agent.comandos import recogida_boe
from boe_agent.db import documentos_integros as docs
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.fuentes.boe import DocumentoInesperado, SumarioIlegible
from boe_agent.red.cliente import AusenciaEsperada, Cliente

pytestmark = pytest.mark.db

ANUNCIO = '<?xml version="1.0"?><documento><metadatos/></documento>'

MIERCOLES = date(2025, 3, 12)
DOMINGO = date(2025, 3, 9)
#: El miércoles medido que publica edición y no trae 5A.
EL_1_DE_ENERO = date(2025, 1, 1)


@pytest.fixture
def conn(conexion_bd):
    """Conexión con las migraciones aplicadas (0001..0009)."""
    aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    return conexion_bd


class ConexionQueNoSeCierra:
    """`_main` cierra en su `finally` la conexión que abre, y el test necesita
    seguir leyendo la base después. Mismo motivo y misma forma que en
    `tests/comandos/test_ingesta_de_un_dia.py`."""

    def __init__(self, conn):
        self._conn = conn

    def __getattr__(self, nombre):
        return getattr(self._conn, nombre)

    def close(self):
        pass


def _sumario_json(ids, *, identificador="BOE-S-2025-61"):
    return json.dumps({"data": {"sumario": {
        "metadatos": {}, "diario": [{
            "numero": "61",
            "sumario_diario": {"identificador": identificador},
            "seccion": [{"codigo": "5A", "departamento": [
                {"item": [{"identificador": i, "titulo": "t"} for i in ids]}]}],
        }]}}})


def _sumario_sin_5a():
    """El 2025-01-01 tal y como se midió: secciones `1`, `2A`, `2B` y `3`.

    No es un sumario roto: es un día publicado sin anuncios de contratación.
    """
    return json.dumps({"data": {"sumario": {
        "metadatos": {}, "diario": [{
            "numero": "1",
            "sumario_diario": {"identificador": "BOE-S-2025-1"},
            "seccion": [
                {"codigo": "1", "departamento": [{"item": {"identificador": "BOE-A-2025-1"}}]},
                {"codigo": "2A", "departamento": [{"item": {"identificador": "BOE-A-2025-2"}}]},
                {"codigo": "2B", "departamento": [{"item": {"identificador": "BOE-A-2025-3"}}]},
                {"codigo": "3", "departamento": [{"item": {"identificador": "BOE-A-2025-4"}}]},
            ],
        }]}}})


def _sumario_con_5a_vacia():
    """Una 5A que existe y no rinde ni un identificador: forma desconocida."""
    return json.dumps({"data": {"sumario": {
        "metadatos": {}, "diario": [{
            "numero": "61",
            "sumario_diario": {"identificador": "BOE-S-2025-61"},
            "seccion": [{"codigo": "5A", "departamento": []}],
        }]}}})


def _sumario_sin_identificador():
    return json.dumps({"data": {"sumario": {
        "metadatos": {}, "diario": [{"numero": "61", "seccion": []}]}}})


def _cliente(handler) -> Cliente:
    """Un Cliente sin pausa, con el transporte simulado que se le pase.

    Se construye con `transport=` directamente: `Cliente(pausa=0.0)` sin
    transporte levanta `ValueError` en `_ritmo`, porque un cliente que va a
    la fuente real no puede bajar el ritmo.
    """
    return Cliente(transport=httpx.MockTransport(handler), reintentos=1)


def _es_sumario(request) -> bool:
    return "sumario" in str(request.url)


def _todo_bien(ids, *, identificador="BOE-S-2025-61"):
    def handler(request):
        if _es_sumario(request):
            return httpx.Response(200, content=_sumario_json(ids, identificador=identificador).encode())
        return httpx.Response(200, content=ANUNCIO.encode())
    return handler


def _solo_sumario(cuerpo: str):
    def handler(request):
        assert _es_sumario(request), f"no debería pedirse {request.url}"
        return httpx.Response(200, content=cuerpo.encode())
    return handler


def _con_cuaderno(ids, *, cuerpo: str = ANUNCIO, fallan: frozenset[str] = frozenset()):
    """`_todo_bien` con un cuaderno: **qué anuncios se pidieron de verdad**.

    Existe porque lo que esta unidad paga por una re-ejecución no está en el
    SQL sino en el cable, y contar INSERT sale verde con la N+1 entera
    encima: el camino «sin cambios» de `guardar_documento` no escribe nada,
    así que un día re-descargado documento a documento no deja ni una
    sentencia. El cuaderno guarda identificadores y no URLs para que el
    aserto diga qué se volvió a pedir, no cuántas veces se pidió algo.
    """
    pedidos: list[str] = []

    def handler(request):
        if _es_sumario(request):
            return httpx.Response(200, content=_sumario_json(ids).encode())
        identificador = str(request.url).rsplit("id=", 1)[-1]
        pedidos.append(identificador)
        if identificador in fallan:
            return httpx.Response(404, content=b"<response/>")
        return httpx.Response(200, content=cuerpo.encode())

    handler.pedidos = pedidos
    return handler


def _observaciones(conn, documento_id: str) -> list[str]:
    """Los `content_hash` de un documento, en orden de llegada.

    L0 no sustituye nunca una fila, así que la longitud de esta lista es el
    número de veces que el documento se **volvió a observar y había
    cambiado**, que es exactamente lo que `--re-observar` existe para poder
    conseguir.
    """
    with conn.cursor() as cur:
        cur.execute(
            "SELECT content_hash FROM l0_documentos"
            " WHERE documento_id = %s ORDER BY id",
            (documento_id,),
        )
        return [f[0] for f in cur.fetchall()]


def _sumarios(conn):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT documento_id FROM l0_documentos"
            " WHERE endpoint = %s ORDER BY id", (docs.ENDPOINT_SUMARIO,)
        )
        return [f[0] for f in cur.fetchall()]


class TestUnDiaCompleto:
    def test_almacena_el_conjunto_declarado_entero(self, conn):
        ids = ["BOE-B-2025-1", "BOE-B-2025-2", "BOE-B-2025-3"]
        with _cliente(_todo_bien(ids)) as c:
            r = recogida_boe.recoger_dia(conn, c, MIERCOLES)
        assert docs.documentos_de(conn, "2025-03-12") == set(ids)
        assert (r.declarados, r.almacenados, r.faltan) == (3, 3, [])
        assert (r.sin_edicion, r.sin_5a) == (False, False)

    def test_el_resultado_devuelve_el_identificador_del_sumario(self, conn):
        """Lo necesita el barrido de la unidad 9 para escribir la fila del
        día: `observaciones_boe_desenlace_coherente` exige `sumario_id` en los
        tres desenlaces que afirman que hubo edición. Se devuelve en vez de
        releerse de L0 porque aquí se conoce de primera mano y sin consulta.
        """
        with _cliente(_todo_bien(["BOE-B-2025-1"])) as c:
            r = recogida_boe.recoger_dia(conn, c, MIERCOLES)
        assert r.sumario_id == "BOE-S-2025-61"

    def test_el_sumario_se_escribe_antes_que_los_anuncios(self, conn):
        # Una caída a mitad deja un día que se describe a sí mismo: el
        # universo declarado está en disco y la diferencia de conjuntos dice
        # exactamente qué falta. Al revés quedan anuncios sin universo.
        ids = ["BOE-B-2025-1"]
        with _cliente(_todo_bien(ids)) as c:
            recogida_boe.recoger_dia(conn, c, MIERCOLES)
        with conn.cursor() as cur:
            cur.execute("SELECT endpoint FROM l0_documentos ORDER BY id")
            assert [f[0] for f in cur.fetchall()] == ["sumario", "anuncio"]


class TestLoQueYaEstaNoSeVuelveAPedir:
    """Re-ejecutar un día ya recogido cuesta **un sumario**, no N+1.

    Estos asertos cuentan **peticiones**, no sentencias. El criterio 7 del
    §4 del diseño cuenta INSERT y sale verde con la N+1 entera encima --
    `guardar_documento` no escribe nada cuando el documento no cambió --,
    así que un día íntegramente re-descargado deja cero SQL y cero rastro.
    La factura que este proyecto le pasa a un servicio público está en el
    transporte, y por eso el transporte es lo que se mide aquí.

    El salto es **por documento y no por día**: un día que se cortó a mitad
    tiene que reanudarse y pedir sólo el resto. Un salto por día -- «esta
    ventana ya tiene anuncios, pásala entera» -- congelaría para siempre el
    día medio recogido, que es justo el que hace falta poder terminar para
    que un barrido de un mes sea reanudable.
    """

    def test_la_segunda_pasada_no_pide_ni_un_anuncio(self, conn):
        ids = ["BOE-B-2025-1", "BOE-B-2025-2", "BOE-B-2025-3"]

        primera = _con_cuaderno(ids)
        with _cliente(primera) as c:
            recogida_boe.recoger_dia(conn, c, MIERCOLES)
        # Control positivo: sin él, un cuaderno que no apuntara nada dejaría
        # el aserto de abajo en verde por no haber mirado.
        assert primera.pedidos == ids

        segunda = _con_cuaderno(ids)
        with _cliente(segunda) as c:
            r = recogida_boe.recoger_dia(conn, c, MIERCOLES)
        assert segunda.pedidos == []
        # Y el día sigue estando completo: omitir no es dejar de cubrir.
        assert (r.declarados, r.almacenados, r.faltan) == (3, 3, [])
        assert r.omitidos == 3

    def test_un_dia_cortado_a_mitad_pide_sólo_el_resto(self, conn):
        """La propiedad que hace reanudable un barrido de un mes.

        Un salto por día pasaría esta ventana entera por tener algo dentro
        y el anuncio que faltó no llegaría nunca.
        """
        ids = ["BOE-B-2025-1", "BOE-B-2025-2", "BOE-B-2025-3"]

        primera = _con_cuaderno(ids, fallan=frozenset({"BOE-B-2025-2"}))
        with _cliente(primera) as c:
            corte = recogida_boe.recoger_dia(conn, c, MIERCOLES)
        assert corte.faltan == ["BOE-B-2025-2"]

        segunda = _con_cuaderno(ids)
        with _cliente(segunda) as c:
            r = recogida_boe.recoger_dia(conn, c, MIERCOLES)
        assert segunda.pedidos == ["BOE-B-2025-2"]
        assert (r.almacenados, r.faltan, r.omitidos) == (3, [], 2)

    def test_re_observar_vuelve_a_pedirlos_todos(self, conn):
        ids = ["BOE-B-2025-1", "BOE-B-2025-2"]

        with _cliente(_con_cuaderno(ids)) as c:
            recogida_boe.recoger_dia(conn, c, MIERCOLES)

        segunda = _con_cuaderno(ids)
        with _cliente(segunda) as c:
            r = recogida_boe.recoger_dia(conn, c, MIERCOLES, re_observar=True)
        assert segunda.pedidos == ids
        # Nada se omitió, así que la cifra lo dice: el operador que fuerza
        # la re-observación tiene que poder comprobar que ocurrió.
        assert r.omitidos == 0

    def test_re_observar_es_la_única_forma_de_ver_una_corrección(self, conn):
        """El precio del salto, dicho en un test y no sólo en un comentario.

        Saltar significa que el documento no se vuelve a observar, así que
        una corrección en origen no se vería. Se acepta para el BOE -- un
        boletín oficial corrige publicando un documento **nuevo**, con su
        propio identificador, que el barrido del día siguiente recoge solo
        -- y por eso hay una puerta explícita para forzarla; no se acepta
        para BDNS, cuyos datos están «sometidos a correcciones» sobre el
        mismo registro y sin marca de modificación.
        """
        ids = ["BOE-B-2025-1"]
        corregido = '<?xml version="1.0"?><documento><metadatos>x</metadatos></documento>'

        with _cliente(_con_cuaderno(ids)) as c:
            recogida_boe.recoger_dia(conn, c, MIERCOLES)
        assert len(_observaciones(conn, "BOE-B-2025-1")) == 1

        # Por defecto la corrección pasa desapercibida: no se vuelve a mirar.
        with _cliente(_con_cuaderno(ids, cuerpo=corregido)) as c:
            recogida_boe.recoger_dia(conn, c, MIERCOLES)
        assert len(_observaciones(conn, "BOE-B-2025-1")) == 1

        # Forzada, `content_hash` sigue haciendo su trabajo: ve el cambio y
        # añade una observación sin tocar la anterior.
        with _cliente(_con_cuaderno(ids, cuerpo=corregido)) as c:
            recogida_boe.recoger_dia(conn, c, MIERCOLES, re_observar=True)
        observaciones = _observaciones(conn, "BOE-B-2025-1")
        assert len(observaciones) == 2
        assert observaciones[0] != observaciones[1]

    def test_el_sumario_se_vuelve_a_pedir_siempre(self, conn):
        """El sumario no se salta, y no es un descuido.

        Es **de donde sale el conjunto declarado**: sin él no hay contra qué
        comparar lo que hay en disco, así que saltárselo convertiría la
        cobertura en una creencia. Es una petición por día, no N.
        """
        ids = ["BOE-B-2025-1"]
        pedidas: list[str] = []

        def handler(request):
            pedidas.append(str(request.url))
            if _es_sumario(request):
                return httpx.Response(200, content=_sumario_json(ids).encode())
            return httpx.Response(200, content=ANUNCIO.encode())

        for _ in range(2):
            with _cliente(handler) as c:
                recogida_boe.recoger_dia(conn, c, MIERCOLES)

        assert len([u for u in pedidas if "sumario" in u]) == 2
        assert len(pedidas) == 3  # dos sumarios y un solo anuncio


class TestUnDiaIncompletoNoSeDaPorBueno:
    """El criterio que la unidad 6 tuvo que añadir como cláusula 4: sin él,
    todos los demás los cumple una ejecución que pierde anuncios y sale 0."""

    def test_un_anuncio_que_falla_deja_el_dia_incompleto(self, conn):
        ids = ["BOE-B-2025-1", "BOE-B-2025-2"]

        def handler(request):
            if _es_sumario(request):
                return httpx.Response(200, content=_sumario_json(ids).encode())
            if "BOE-B-2025-2" in str(request.url):
                return httpx.Response(404, content=b"<response/>")
            return httpx.Response(200, content=ANUNCIO.encode())

        with _cliente(handler) as c:
            r = recogida_boe.recoger_dia(conn, c, MIERCOLES)
        assert r.faltan == ["BOE-B-2025-2"]
        assert (r.declarados, r.almacenados) == (2, 1)

    def test_un_404_de_anuncio_no_es_ausencia_esperada(self, conn):
        # `red/cliente.py` levanta AusenciaEsperada en cualquier 404, así que
        # un manejador escrito para el domingo se comería éste.
        ids = ["BOE-B-2025-1"]

        def handler(request):
            if _es_sumario(request):
                return httpx.Response(200, content=_sumario_json(ids).encode())
            return httpx.Response(404, content=b"<response/>")

        with _cliente(handler) as c:
            r = recogida_boe.recoger_dia(conn, c, MIERCOLES)
        assert r.faltan == ["BOE-B-2025-1"]
        assert (r.sin_edicion, r.sin_5a) == (False, False)


class TestElDomingo:
    def test_se_pide_y_la_ausencia_se_observa(self, conn):
        pedidas = []

        def handler(request):
            pedidas.append(str(request.url))
            return httpx.Response(404, content=b"<response/>")

        with _cliente(handler) as c:
            r = recogida_boe.recoger_dia(conn, c, DOMINGO)
        # La petición se hizo: cerrar el día por calendario cumpliría "los
        # domingos no dan error" sin preguntar, y no vería nunca una edición
        # extraordinaria.
        assert len(pedidas) == 1
        assert r.sin_edicion is True and r.faltan == []
        assert r.sin_5a is False

    def test_un_domingo_con_edicion_se_guarda_como_cualquier_dia(self, conn):
        ids = ["BOE-B-2025-7"]
        with _cliente(_todo_bien(ids)) as c:
            r = recogida_boe.recoger_dia(conn, c, DOMINGO)
        assert r.sin_edicion is False
        assert docs.documentos_de(conn, "2025-03-09") == set(ids)


class TestUn404EntreSemanaEsUnaAnomalia:
    def test_propaga(self, conn):
        def handler(request):
            return httpx.Response(404, content=b"<response/>")

        with _cliente(handler) as c:
            with pytest.raises(AusenciaEsperada):
                recogida_boe.recoger_dia(conn, c, MIERCOLES)


class TestElSobreDeErrorNoSeGuarda:
    def test_un_response_con_200_no_llega_a_disco(self, conn):
        ids = ["BOE-B-2025-1"]

        def handler(request):
            if _es_sumario(request):
                return httpx.Response(200, content=_sumario_json(ids).encode())
            return httpx.Response(200, content=b"<response><status/></response>")

        with _cliente(handler) as c:
            with pytest.raises(DocumentoInesperado):
                recogida_boe.recoger_dia(conn, c, MIERCOLES)
        assert docs.documentos_de(conn, "2025-03-12") == set()


class TestUnDiaPublicadoSinSeccion5A:
    """El 2025-01-01: miércoles corriente, edición corriente, ninguna 5A.

    Es un día **completo con cero anuncios**, no un día sin edición y no un
    día roto. Y el sumario se guarda: es la prueba de que el día no tenía
    nada que contratar.
    """

    def test_el_dia_sale_completo_con_cero_anuncios(self, conn):
        with _cliente(_solo_sumario(_sumario_sin_5a())) as c:
            r = recogida_boe.recoger_dia(conn, c, EL_1_DE_ENERO)
        assert (r.declarados, r.almacenados, r.faltan) == (0, 0, [])
        # Y con su identificador de sumario: el día publicó, así que el libro
        # de la unidad 9 puede --y tiene que-- decir qué edición fue. Sin él,
        # `sin_5a` no sería una fila escribible.
        assert r.sumario_id == "BOE-S-2025-1"

    def test_el_sumario_se_almacena_aunque_no_haya_5a(self, conn):
        # Recorrer antes de escribir tira un sumario válido a la basura: la
        # evidencia de que ese día no tuvo contratación se pierde y el día
        # queda sin describirse a sí mismo.
        with _cliente(_solo_sumario(_sumario_sin_5a())) as c:
            recogida_boe.recoger_dia(conn, c, EL_1_DE_ENERO)
        assert _sumarios(conn) == ["BOE-S-2025-1"]

    def test_no_se_pide_ningun_anuncio(self, conn):
        pedidas = []

        def handler(request):
            pedidas.append(str(request.url))
            return httpx.Response(200, content=_sumario_sin_5a().encode())

        with _cliente(handler) as c:
            recogida_boe.recoger_dia(conn, c, EL_1_DE_ENERO)
        assert len(pedidas) == 1

    def test_no_se_confunde_con_un_domingo(self, conn):
        """Dos hechos distintos sobre un día, dos banderas distintas.

        Un domingo no publicó nada; el 1 de enero publicó y no había nada
        que contratar. Con una sola bandera, el operador que busca días sin
        edición se encuentra dentro un miércoles que sí publicó.
        """
        with _cliente(_solo_sumario(_sumario_sin_5a())) as c:
            sin_5a = recogida_boe.recoger_dia(conn, c, EL_1_DE_ENERO)
        with _cliente(lambda _: httpx.Response(404, content=b"<response/>")) as c:
            domingo = recogida_boe.recoger_dia(conn, c, DOMINGO)

        assert (sin_5a.sin_edicion, sin_5a.sin_5a) == (False, True)
        assert (domingo.sin_edicion, domingo.sin_5a) == (True, False)
        # Y el domingo no dejó sumario en disco, mientras que el 1 de enero sí.
        assert _sumarios(conn) == ["BOE-S-2025-1"]


class TestUnSumarioIlegibleSigueSiendoFatal:
    """`SinSeccion5A` y `SumarioIlegible` son hermanas y ninguna hereda de la
    otra justamente para que capturar la primera no capture la segunda."""

    def test_una_5a_presente_y_vacia_sube(self, conn):
        # Una 5A que existe y no rinde nada no es un día tranquilo: es una
        # forma que no conocemos. Taparla con el mismo `except` que el día
        # sin 5A convierte un recorrido roto en un día completo.
        with _cliente(_solo_sumario(_sumario_con_5a_vacia())) as c:
            with pytest.raises(SumarioIlegible):
                recogida_boe.recoger_dia(conn, c, MIERCOLES)

    def test_un_sumario_sin_identificador_no_se_almacena(self, conn):
        # El identificador se exige **antes** de escribir: sin él no hay
        # clave bajo la que guardar el sumario.
        with _cliente(_solo_sumario(_sumario_sin_identificador())) as c:
            with pytest.raises(SumarioIlegible):
                recogida_boe.recoger_dia(conn, c, MIERCOLES)
        assert _sumarios(conn) == []


@pytest.fixture
def correr(conexion_bd, monkeypatch, capsys):
    """Ejecuta `_main` contra una base **virgen** y un BOE de mentira.

    Virgen a propósito: sobre una base ya migrada, quitar el `aplicar` de
    `_main` dejaría estos tests en verde y la propiedad incumplida.
    """
    def _correr(handler, dia: date, *banderas: str):
        monkeypatch.setattr(
            recogida_boe, "conectar", lambda: ConexionQueNoSeCierra(conexion_bd)
        )
        monkeypatch.setattr(
            recogida_boe, "Cliente",
            lambda: Cliente(transport=httpx.MockTransport(handler), reintentos=1),
        )
        monkeypatch.setattr(
            sys, "argv", ["recogida_boe", *banderas, dia.isoformat()]
        )
        with pytest.raises(SystemExit) as salida:
            recogida_boe._main()
        return salida.value.code, capsys.readouterr()

    return _correr


class TestCodigosDeSalida:
    def test_un_dia_completo_sale_0(self, correr):
        ids = ["BOE-B-2025-1", "BOE-B-2025-2"]
        codigo, salida = correr(_todo_bien(ids), MIERCOLES)
        assert codigo == 0
        assert "2 de 2" in salida.out

    def test_un_domingo_sale_0_y_dice_que_no_hubo_edicion(self, correr):
        codigo, salida = correr(
            lambda _: httpx.Response(404, content=b"<response/>"), DOMINGO
        )
        assert codigo == 0
        assert "sin edición" in salida.out
        # Lo que el operador lee del domingo no puede hablar de la 5A: el
        # BOE no publicó nada, así que no hay sección que echar en falta.
        assert "5A" not in salida.out

    def test_un_dia_sin_5a_sale_0_y_no_se_lee_como_un_domingo(self, correr):
        codigo, salida = correr(
            _solo_sumario(_sumario_sin_5a()), EL_1_DE_ENERO
        )
        assert codigo == 0
        # La frase nombra la sección y el cero, con su denominador implícito
        # (el día sí publicó), y **no** dice "sin edición".
        assert "sin sección 5A" in salida.out
        assert "0 anuncios" in salida.out
        assert "sin edición" not in salida.out

    def test_un_dia_incompleto_sale_1_y_nombra_lo_que_falta(self, correr):
        ids = ["BOE-B-2025-1", "BOE-B-2025-2"]

        def handler(request):
            if _es_sumario(request):
                return httpx.Response(200, content=_sumario_json(ids).encode())
            if "BOE-B-2025-2" in str(request.url):
                return httpx.Response(404, content=b"<response/>")
            return httpx.Response(200, content=ANUNCIO.encode())

        codigo, salida = correr(handler, MIERCOLES)
        assert codigo == 1
        # La cifra va con su denominador **y con los nombres**: un recuento
        # solo deja al operador sin saber qué volver a pedir.
        assert "1 de 2" in salida.err
        assert "BOE-B-2025-2" in salida.err


class TestLaReejecucionNoSeLeeComoUnDiaVacio:
    """La cuarta invariante del proyecto: un resultado vacío es un estado de
    error, no un dato.

    Una re-ejecución que no pide nada es el caso donde eso está más cerca de
    romperse: cero peticiones y cero escrituras se parecen mucho a un día
    del que no se supo nada. El parte tiene que separar **«ya estaba
    entero»** de **«no había nada declarado»**, que es el día sin 5A, y
    ninguna de las dos frases puede leerse como la otra.
    """

    def test_dice_que_ya_estaba_y_no_dice_que_estuviera_vacío(self, correr):
        ids = ["BOE-B-2025-1", "BOE-B-2025-2"]
        correr(_todo_bien(ids), MIERCOLES)
        codigo, salida = correr(_todo_bien(ids), MIERCOLES)

        assert codigo == 0
        # El denominador sigue ahí: el día tiene 2 declarados y 2 en disco.
        assert "2 de 2" in salida.out
        # Y se dice cuántos no se volvieron a pedir, porque si no, la única
        # diferencia entre «ya estaba entero» y «se recogió entero» sería
        # una factura de red que el operador no ve.
        assert "2 ya estaban" in salida.out
        assert "0 anuncios" not in salida.out
        assert "sin sección 5A" not in salida.out
        assert "sin edición" not in salida.out

    def test_un_dia_sin_5a_no_se_lee_como_una_reejecución(self, correr):
        """El contrapeso. Un día que publicó y no traía contratación declara
        cero; una re-ejecución declara 46 y omite 46. Son hechos distintos
        sobre el día y el operador no puede encontrarse uno dentro del otro.
        """
        _, sin_5a = correr(_solo_sumario(_sumario_sin_5a()), EL_1_DE_ENERO)
        assert "ya estaban" not in sin_5a.out
        assert "0 anuncios" in sin_5a.out

    def test_la_bandera_re_observar_llega_desde_la_línea_de_órdenes(self, correr):
        """La puerta explícita, alcanzable desde donde vive el operador.

        Sin esto, la decisión de volver a observar sería un argumento de
        Python que sólo puede usar quien escriba código, y el salto dejaría
        de tener escape en la práctica.
        """
        ids = ["BOE-B-2025-1", "BOE-B-2025-2"]
        correr(_todo_bien(ids), MIERCOLES)

        forzado = _con_cuaderno(ids)
        codigo, salida = correr(forzado, MIERCOLES, "--re-observar")
        assert codigo == 0
        assert forzado.pedidos == ids
        assert "ya estaban" not in salida.out

    def test_una_bandera_desconocida_no_se_toma_por_un_día(self, correr):
        """`date.fromisoformat` sobre `--reobservar` levantaría `ValueError`
        crudo; una bandera mal escrita tiene que enseñar el uso, no una
        traza. Y sobre todo no puede caer en silencio en el camino que sí
        salta, que es el que gasta menos y miente más si nadie lo pidió.
        """
        codigo, _ = correr(_todo_bien(["BOE-B-2025-1"]), MIERCOLES, "--reobservar")
        # `SystemExit` con texto: el código es el mensaje de uso, y el uso
        # nombra la bandera de verdad.
        assert "--re-observar" in str(codigo)
