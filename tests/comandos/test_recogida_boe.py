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
    def _correr(handler, dia: date):
        monkeypatch.setattr(
            recogida_boe, "conectar", lambda: ConexionQueNoSeCierra(conexion_bd)
        )
        monkeypatch.setattr(
            recogida_boe, "Cliente",
            lambda: Cliente(transport=httpx.MockTransport(handler), reintentos=1),
        )
        monkeypatch.setattr(sys, "argv", ["recogida_boe", dia.isoformat()])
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
