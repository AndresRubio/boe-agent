"""`grandesbeneficiarios`: el agregado por (entidad, ejercicio) de BDNS,
offline y con un servidor de mentira.

Fichero aparte de `tests/fuentes/test_bdns.py` a propósito: mientras esto se
escribía, otra tarea de la unidad 6 estaba reescribiendo `recorrer_dia` y
sus tests. Dos ficheros no se pisan; uno sí.

**Qué población hay detrás de las cifras de este fichero.** Las que
aparecen como esperadas son del servidor de mentira de aquí, no de la
fuente. Lo medido en vivo el 2026-09-13 (`_medido.md` §4) está en la
prueba diferencial de `tests/fuentes/test_filtros_diferenciales.py`, que es donde
tiene que estar: aquí no se afirma ninguna cifra de la API real, porque
una cifra de una fuente que se mueve no es una aserción, es una fecha de
caducidad.
"""

import json

import httpx
import pytest

from boe_agent.fuentes.bdns import (
    BASE,
    ENDPOINT_GRANDES_BENEFICIARIOS,
    FiltroDeNifIgnorado,
    PaginacionIncompleta,
    VentanaVacia,
    contar_grandes_beneficiarios,
    recorrer_grandes_beneficiarios,
    url_grandes_beneficiarios,
)
from boe_agent.red.cliente import Cliente

#: Una población de mentira de nueve filas, tres entidades por tres
#: ejercicios, con la forma exacta que la fuente publica: cuatro campos y
#: el NIF como primer token de `beneficiario`. Los NIF son reales en su
#: *forma* (CIF de organización) y los nombres son inventados: un fichero
#: de test es persistencia igual que una fixtura.
POBLACION = [
    {
        "idPersona": 1000 + i,
        "ejercicio": ejercicio,
        "beneficiario": f"{nif} ENTIDAD DE MENTIRA {i}",
        "ayudaETotal": 1000.0 * (i + 1),
    }
    for i, (nif, ejercicio) in enumerate(
        [
            ("G11111111", 2024),
            ("G11111111", 2025),
            ("A22222222", 2024),
            ("A22222222", 2025),
            ("P33333333", 2025),
            ("B44444444", 2025),
            ("Q55555555", 2025),
            ("F66666666", 2026),
            ("E77777777", 2026),
        ]
    )
]


def _sobre(contenido: list[dict], total: int) -> bytes:
    """El sobre paginado tal cual lo devuelve la fuente, con las doce
    claves medidas. Sólo `content`, `totalElements` y `advertencia`
    importan al código; las otras van porque un sobre recortado no
    probaría que el lector se queda con lo que necesita."""
    return json.dumps(
        {
            "advertencia": "Los datos ofrecidos están sometidos a correcciones",
            "content": contenido,
            "empty": not contenido,
            "first": True,
            "last": False,
            "number": 0,
            "numberOfElements": len(contenido),
            "pageable": {},
            "size": len(contenido),
            "sort": {},
            "totalElements": total,
            "totalPages": 1,
        }
    ).encode("utf-8")


def _servidor(paginas: list[list[dict]], total: int, pedidas: list | None = None):
    """Devuelve `paginas[n]` para `page=n`, declarando siempre `total`."""

    def handler(request: httpx.Request) -> httpx.Response:
        numero = int(request.url.params["page"])
        if pedidas is not None:
            pedidas.append((numero, int(request.url.params["pageSize"])))
        contenido = paginas[numero] if numero < len(paginas) else []
        return httpx.Response(
            200, content=_sobre(contenido, total), headers={"content-type": "application/json"}
        )

    return handler


def _cliente(handler) -> Cliente:
    return Cliente(transport=httpx.MockTransport(handler), reintentos=1)


def _recorrer(cliente, *, page_size=4, **filtros) -> tuple[list[dict], dict]:
    recibidos: list[dict] = []
    resumen = recorrer_grandes_beneficiarios(
        cliente,
        page_size=page_size,
        al_recibir=recibidos.extend,
        **filtros,
    )
    return recibidos, resumen


class TestLaUrlYLosCampos:
    def test_la_url_es_la_del_endpoint_agregado(self):
        assert url_grandes_beneficiarios() == f"{BASE}{ENDPOINT_GRANDES_BENEFICIARIOS}"
        assert ENDPOINT_GRANDES_BENEFICIARIOS == "grandesbeneficiarios/busqueda"


class TestRecorrido:
    def test_el_recorrido_completo_pide_cada_pagina_una_vez_y_en_orden(self):
        pedidas: list = []
        paginas = [POBLACION[0:4], POBLACION[4:8], POBLACION[8:9]]
        with _cliente(_servidor(paginas, len(POBLACION), pedidas)) as c:
            recibidos, resumen = _recorrer(c, page_size=4)

        assert pedidas == [(0, 4), (1, 4), (2, 4)]
        assert recibidos == POBLACION
        assert resumen == {
            "paginas": 3,
            "recibidos": len(POBLACION),
            "total_elements": len(POBLACION),
        }

    def test_los_filtros_viajan_tal_cual_junto_a_page_y_pagesize(self):
        """No se inventan ni se traducen nombres de parámetro, igual que
        en `contar_concesiones`: uno mal escrito no da error en esta API,
        da la tabla entera sin filtrar."""
        vistos: dict = {}

        def handler(request):
            vistos.update(dict(request.url.params))
            return httpx.Response(
                200,
                content=_sobre(POBLACION[:1], 1),
                headers={"content-type": "application/json"},
            )

        with _cliente(handler) as c:
            _recorrer(c, page_size=7, nifCif="G11111111")

        assert vistos["nifCif"] == "G11111111"
        assert vistos["page"] == "0"
        assert vistos["pageSize"] == "7"

    def test_una_poblacion_declarada_vacia_se_rechaza(self):
        """`totalElements: 0` con 200 es el gemelo natural del modo de
        fallo que devuelve la tabla entera, y este endpoint no está
        legítimamente vacío: son 148.916 filas.

        La comprobación tiene que estar **antes** que la de
        `recibidos >= total`, o con total 0 esa condición se cumple en la
        primera vuelta y el recorrido devuelve un resumen de ceros con
        aspecto sano. Es literalmente lo que le pasó a `recorrer_dia`
        antes de `VentanaVacia`."""
        with _cliente(_servidor([[]], 0)) as c:
            with pytest.raises(VentanaVacia):
                _recorrer(c)

    def test_un_total_que_cambia_a_mitad_del_recorrido_aborta(self):
        """La suma dejaría de significar nada: compararía el recorrido de
        un estado contra el tamaño de otro."""
        paginas = [POBLACION[0:4], POBLACION[4:8]]

        def handler(request):
            numero = int(request.url.params["page"])
            total = 9 if numero == 0 else 8
            contenido = paginas[numero] if numero < len(paginas) else []
            return httpx.Response(
                200,
                content=_sobre(contenido, total),
                headers={"content-type": "application/json"},
            )

        with _cliente(handler) as c:
            with pytest.raises(PaginacionIncompleta) as exc:
                _recorrer(c)
        assert "8" in str(exc.value) and "9" in str(exc.value)

    def test_la_misma_pagina_una_y_otra_vez_no_pasa_por_recorrido_completo(self):
        """**El test que más importa de este fichero.** Es la forma que
        toma un `page` descartado en silencio: el servidor devuelve tres
        veces la página 0, la suma de longitudes da exactamente
        `totalElements` y un recorrido que sólo mire la suma declara el
        agregado completo **con dos tercios sin ver**.

        La clave de cada registro es la fila entera, porque este endpoint
        no trae `id`: una página repetida trae las mismas filas, byte a
        byte."""
        pagina_0 = POBLACION[0:3]

        def handler(request):
            return httpx.Response(
                200,
                content=_sobre(pagina_0, 9),
                headers={"content-type": "application/json"},
            )

        with _cliente(handler) as c:
            with pytest.raises(PaginacionIncompleta) as exc:
                _recorrer(c, page_size=3)
        assert "misma" in str(exc.value).lower() or "repet" in str(exc.value).lower()
        # Sin la huella: la página está sin filtrar y su primera fila puede
        # ser de una persona física, cuyo `idPersona` la señala en BDNS (la
        # misma regla que la página repetida de `_recorrer`, revisión de
        # código del 2026-10-15).
        assert str(pagina_0[0]["idPersona"]) not in str(exc.value)

    def test_un_agregado_que_se_desplaza_una_posicion_no_pasa_por_completo(self):
        """ING-1 de la revisión local del 2026-11-13, en este endpoint. Seis
        filas a tres por página; entre la página 0 y la 1 el servidor añade
        una fila al principio y retira otra más abajo, y el total sigue en 6.
        La página 1 empieza por la última fila de la 0: la huella del primer
        registro no se repite y las longitudes suman 6 de 6, pero una entidad
        quedaría dos veces y otra sin ver."""
        antes = POBLACION[0:6]
        nueva = {**POBLACION[8], "idPersona": 2000}
        despues = [nueva, *POBLACION[0:3], *POBLACION[4:6]]  # sin POBLACION[3]
        estados = {0: antes, 1: despues}

        def handler(request):
            numero = int(request.url.params["page"])
            tamano = int(request.url.params["pageSize"])
            fuente = estados[min(numero, 1)]
            return httpx.Response(
                200,
                content=_sobre(fuente[numero * tamano : (numero + 1) * tamano], 6),
                headers={"content-type": "application/json"},
            )

        entregadas: list[list[dict]] = []
        with _cliente(handler) as c:
            with pytest.raises(PaginacionIncompleta) as exc:
                recorrer_grandes_beneficiarios(
                    c, page_size=3, al_recibir=entregadas.append
                )
        assert "mismo registro" in str(exc.value)
        # La página que repite no se entrega: sólo llegó la 0.
        assert entregadas == [POBLACION[0:3]]
        # Sin la clave de la fila repetida (una entidad a la que su
        # `idPersona` señala en BDNS).
        assert str(POBLACION[2]["idPersona"]) not in str(exc.value)

    def test_dos_filas_de_la_misma_entidad_y_ejercicio_no_son_un_repetido(self):
        """Revisión de la PR 15: que `(idPersona, ejercicio)` sea único sólo se
        midió dentro de 2025 (`08-measurements.md`), y el recorrido pagina los
        cinco ejercicios. Dos filas que comparten el par y difieren en algo
        (aquí, la grafía de `beneficiario`) no son el mismo registro: si lo
        fueran, `conciliacion` fallaría en cada corrida."""
        a = POBLACION[1]
        b = {**a, "beneficiario": a["beneficiario"] + " SL"}
        with _cliente(_servidor([[a], [b]], 2)) as c:
            recibidos, resumen = _recorrer(c, page_size=1)
        assert recibidos == [a, b] and resumen["recibidos"] == 2

    def test_una_fila_sin_idpersona_entero_no_tumba_el_recorrido(self):
        """La clave es la fila entera, así que no hace falta exigirle un
        `idPersona` entero a cada fila: la conciliación ya trata la que no lo
        trae (`comandos/conciliacion.py`)."""
        rara = {**POBLACION[2], "idPersona": None}
        with _cliente(_servidor([[POBLACION[0], rara]], 2)) as c:
            recibidos, _ = _recorrer(c, page_size=2)
        assert recibidos == [POBLACION[0], rara]

    def test_la_misma_entidad_en_ejercicios_distintos_no_es_un_repetido(self):
        """La entidad con dos ejercicios es legítima y no puede dar un falso
        positivo."""
        mismas = [
            {**POBLACION[0], "ejercicio": 2024},
            {**POBLACION[0], "ejercicio": 2025},
            {**POBLACION[0], "ejercicio": 2026},
        ]
        with _cliente(_servidor([mismas[:2], mismas[2:]], 3)) as c:
            _, resumen = _recorrer(c, page_size=2)
        assert resumen["recibidos"] == 3

    def test_una_pagina_vacia_faltando_registros_aborta(self):
        """No puede ser la señal de parada: daría el agregado por
        completo con menos filas de las que el sobre declara."""
        with _cliente(_servidor([POBLACION[0:4], []], 9)) as c:
            with pytest.raises(PaginacionIncompleta) as exc:
                _recorrer(c)
        assert "vacía" in str(exc.value)

    def test_recibir_mas_de_lo_declarado_tambien_aborta(self):
        """**La rama que la primera versión de este fichero no tocaba.**
        La comprobación final es `recibidos != total`, no `<`, y el bucle
        sale en cuanto `recibidos >= total`: por tanto la única forma de
        llegar a ella es que una página traiga **más** filas de las que el
        sobre declara. Sin este test, quitar la comprobación entera no
        ponía nada en rojo -- lo cazó la ronda de mutación, que es la cara
        4 del defecto de la casa: una rama a la que no llega población lo
        pasa todo sin existir.

        Y no es teórica: `pageSize` es una petición, no un contrato, y un
        servidor que devolviera la tabla entera ignorando `pageSize`
        entregaría exactamente esto."""
        with _cliente(_servidor([POBLACION], 5)) as c:
            with pytest.raises(PaginacionIncompleta) as exc:
                _recorrer(c, page_size=5)
        assert "9" in str(exc.value) and "5" in str(exc.value)


class TestElNifPedidoSeVerificaEnCadaFila:
    """La versión en tiempo de ejecución de «nada es un filtro hasta que
    una prueba diferencial lo demuestre». La prueba diferencial corre en
    `-m red`; esto corre en cada página de cada descarga, que es lo que
    hace confiable una fixtura capturada con `nifCif`."""

    def test_una_fila_con_otro_nif_aborta_el_recorrido(self):
        ajena = dict(POBLACION[2])  # A22222222, no G11111111
        with _cliente(_servidor([[POBLACION[0], ajena]], 2)) as c:
            with pytest.raises(FiltroDeNifIgnorado) as exc:
                _recorrer(c, nifCif="G11111111")
        assert "G11111111" in str(exc.value)

    def test_con_el_nif_pedido_en_todas_las_filas_el_recorrido_pasa(self):
        """Control positivo: la guarda de arriba tiene que poder no
        dispararse, o estaría prohibiendo el caso bueno."""
        filas = [POBLACION[0], POBLACION[1]]
        with _cliente(_servidor([filas], 2)) as c:
            recibidos, _ = _recorrer(c, nifCif="G11111111")
        assert recibidos == filas


class TestContar:
    def test_cuenta_con_pagesize_1_y_devuelve_total_elements(self):
        vistos: dict = {}

        def handler(request):
            vistos.update(dict(request.url.params))
            return httpx.Response(
                200,
                content=_sobre([POBLACION[0]], 148916),
                headers={"content-type": "application/json"},
            )

        with _cliente(handler) as c:
            assert contar_grandes_beneficiarios(c, nifCif="G11111111") == 148916
        assert vistos["pageSize"] == "1"
        assert vistos["nifCif"] == "G11111111"

    def test_un_cero_es_un_resultado_legitimo_al_contar(self):
        """A diferencia del recorrido. Es la asimetría que hace posible la
        prueba diferencial: `nifCif=ZZZZZZZZZ` tiene que poder devolver 0
        sin lanzar, porque ese 0 **es** la evidencia."""

        def handler(request):
            return httpx.Response(
                200,
                content=_sobre([], 0),
                headers={"content-type": "application/json"},
            )

        with _cliente(handler) as c:
            assert contar_grandes_beneficiarios(c, nifCif="ZZZZZZZZZ") == 0
