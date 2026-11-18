"""Fuente BDNS: taxonomías y conteo de concesiones (offline, con fixtures).

Ver docs/superpowers/specs/ingestion/02-api-bdns.md
"""

import json
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest

from tests.apoyo import servidor_concesiones
# El cuerpo medido vive en un solo sitio, junto a la escalera que lo para.
from tests.red.test_cliente import CUERPO_MANTENIMIENTO
from boe_agent.dominio.canonico import hash_canonico, serializar_canonico
from boe_agent.fuentes.bdns import (
    BASE,
    BeneficiarioAusente,
    PaginacionIncompleta,
    Reanudacion,
    VentanaVacia,
    aplanar_regiones,
    contar_concesiones,
    contar_dia,
    es_persona_fisica,
    filtrar_personas_fisicas,
    id_de_concesion,
    recorrer_dia,
    traer_taxonomia,
    url_concesiones,
    url_taxonomia,
)
from boe_agent.red.cliente import Cliente, RespuestaInvalida

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def cargar_fixture(nombre: str):
    return json.loads((FIXTURES / f"{nombre}.json").read_bytes().decode("utf-8"))


@contextmanager
def cliente_con(handler):
    """Cliente de prueba sobre un MockTransport, cerrado siempre al salir
    del bloque `with` -- mismo protocolo de gestor de contexto que usa
    Cliente en producción (http.py), aunque bajo MockTransport no libera
    conexiones reales."""
    cliente = Cliente(transport=httpx.MockTransport(handler), reintentos=1)
    try:
        yield cliente
    finally:
        cliente.cerrar()


def _recolectar_ids_esperados(arbol: list[dict]) -> set:
    """Recorre el árbol crudo de forma independiente a `aplanar_regiones`,
    para tener con qué comparar su salida sin usar la propia función bajo
    prueba como oráculo."""
    esperados: set = set()

    def recorrer(nodos: list[dict]) -> None:
        for nodo in nodos:
            esperados.add(nodo["id"])
            recorrer(nodo.get("children", []))

    recorrer(arbol)
    return esperados


class TestUrlTaxonomia:
    def test_url_de_taxonomia_conocida(self):
        assert url_taxonomia("finalidades") == f"{BASE}finalidades"
        assert url_taxonomia("regiones") == f"{BASE}regiones"

    def test_taxonomia_inventada_lanza_value_error(self):
        with pytest.raises(ValueError):
            url_taxonomia("inventada")


class TestTraerTaxonomia:
    """Las ocho taxonomías reales, enteras y servidas por ruta, pasan por
    `traer_taxonomia` en `tests/db/test_taxonomias.py::TestCargarTodas`."""

    def test_devuelve_la_url_efectiva_realmente_solicitada(self):
        """La procedencia que se guarda debe reproducir la descarga.
        `url_taxonomia` omite `vpd=GE` a propósito (elegir la vertical es
        de quien pide), así que registrar *esa* URL como `source_url`
        describe una petición distinta de la que se hizo. Medido el
        2026-09-12: no porque seleccione otra vertical -- `vpd=GE` y
        `vpd=` devuelven los mismos bytes exactos, el valor no selecciona
        nada -- sino porque sin `vpd` la petición a /finalidades responde
        400. Una URL de procedencia que al repetirla da 400 es
        exactamente el control inservible del que advierte 06-validation.
        Por eso la URL efectiva viaja junto a los datos."""
        cuerpo = b'[{"id":1,"descripcion":"X"}]'
        with cliente_con(lambda r: httpx.Response(200, content=cuerpo)) as c:
            datos, url = traer_taxonomia(c, "finalidades")

        assert datos == [{"id": 1, "descripcion": "X"}]
        assert url.startswith(url_taxonomia("finalidades"))
        assert "vpd=GE" in url

    def test_pide_vpd_ge_como_parametro(self):
        """El endpoint sirve varias verticales (vpd); GE es subvenciones."""
        vistos = {}

        def handler(request):
            vistos["params"] = dict(request.url.params)
            return httpx.Response(200, content=b'[{"id":1,"descripcion":"X"}]')

        with cliente_con(handler) as c:
            traer_taxonomia(c, "finalidades")
        assert vistos["params"] == {"vpd": "GE"}

    def test_array_vacio_lanza_respuesta_invalida(self):
        """Ninguna de las ocho taxonomías está legítimamente vacía. Un
        `200` con `[]` es un modo de fallo más de una fuente que ya tiene
        tres que devuelven 200, no una observación de que la dimensión se
        haya quedado sin registros. Se rompe aquí, arriba del todo, además
        de en `cargar`."""
        with cliente_con(lambda r: httpx.Response(200, content=b"[]")) as c:
            with pytest.raises(RespuestaInvalida):
                traer_taxonomia(c, "finalidades")

    def test_sobre_paginado_en_url_de_taxonomia_lanza_respuesta_invalida(self):
        """Si el endpoint cambiara de forma y devolviera el sobre paginado
        en vez del array desnudo, debe romper alto, no interpretarse como
        una lista vacía ni admitirse en silencio."""
        cuerpo = b'{"content":[],"totalElements":0}'
        with cliente_con(lambda r: httpx.Response(200, content=cuerpo)) as c:
            with pytest.raises(RespuestaInvalida):
                traer_taxonomia(c, "finalidades")


class TestAplanarRegiones:
    def test_arbol_de_dos_niveles_hecho_a_mano(self):
        arbol = [
            {
                "id": 1,
                "descripcion": "ES - ESPAÑA",
                "children": [
                    {"id": 2, "descripcion": "NORTE", "children": []},
                    {"id": 3, "descripcion": "SUR", "children": []},
                ],
            }
        ]
        assert aplanar_regiones(arbol) == [
            {"id": 1, "descripcion": "ES - ESPAÑA", "id_padre": None, "nivel": 0},
            {"id": 2, "descripcion": "NORTE", "id_padre": 1, "nivel": 1},
            {"id": 3, "descripcion": "SUR", "id_padre": 1, "nivel": 1},
        ]

    def test_arbol_real_produce_cada_nodo_una_vez(self):
        """Un flattener que se detiene antes de tiempo -- que no recurre,
        o que recurre solo un nivel -- puede seguir pareciendo correcto si
        solo se comprueba "sin duplicados" y "todo padre está presente":
        ambas propiedades las cumple igual de bien un subconjunto que el
        árbol completo. Por eso aquí se cuenta el árbol crudo de forma
        independiente (`_recolectar_ids_esperados`, que no usa
        `aplanar_regiones`) y se compara contra ese recuento, en vez de
        solo comprobar propiedades internas de la propia salida."""
        arbol = cargar_fixture("regiones")
        planos = aplanar_regiones(arbol)

        esperados = _recolectar_ids_esperados(arbol)
        ids = [n["id"] for n in planos]

        # No basta con "sin duplicados": hace falta el recuento exacto y
        # el conjunto exacto, contra un oráculo que no pasa por la función
        # bajo prueba.
        assert len(planos) == 153
        assert len(ids) == len(set(ids)), "cada id debe aparecer una sola vez"
        assert set(ids) == esperados, "el conjunto de ids debe coincidir con el del árbol crudo"

        ids_presentes = set(ids)
        for nodo in planos:
            if nodo["id_padre"] is not None:
                assert nodo["id_padre"] in ids_presentes

        raices = [n for n in planos if n["id_padre"] is None]
        assert len(raices) == 30, "España y las demás raíces de nivel país"
        assert all(r["nivel"] == 0 for r in raices)

        # La profundidad real debe alcanzarse -- un flattener que se
        # detiene en nivel 1 pasaría todo lo anterior sobre un árbol de
        # solo dos niveles, pero no sobre el árbol real de 4.
        assert max(n["nivel"] for n in planos) == 3

        # Parentesco verificado por debajo de nivel 1, con un id conocido
        # de antemano, no solo "algún id que aparece en la salida":
        # ES211 - Araba/Álava es hija de ES21 - PAIS VASCO (id 13).
        por_id = {n["id"]: n for n in planos}
        assert por_id[14]["descripcion"] == "ES211 - Araba/Álava"
        assert por_id[14]["id_padre"] == 13
        assert por_id[13]["descripcion"] == "ES21 - PAIS VASCO"
        assert por_id[13]["nivel"] == 2

    def test_id_repetido_en_ramas_distintas_lanza(self):
        arbol = [
            {
                "id": 1,
                "descripcion": "A",
                "children": [{"id": 2, "descripcion": "B", "children": []}],
            },
            {"id": 2, "descripcion": "B duplicado", "children": []},
        ]
        with pytest.raises(ValueError):
            aplanar_regiones(arbol)

    def test_ciclo_lanza_en_vez_de_colgarse(self):
        nodo_a: dict = {"id": 1, "descripcion": "A", "children": []}
        nodo_b = {"id": 2, "descripcion": "B", "children": [nodo_a]}
        nodo_a["children"].append(nodo_b)  # ciclo: A -> B -> A
        with pytest.raises(ValueError):
            aplanar_regiones([nodo_a])


class TestContarConcesiones:
    def test_pide_page_0_pagesize_1_y_reenvia_filtros_verbatim(self):
        vistos = {}

        def handler(request):
            vistos["path"] = request.url.path
            vistos["params"] = dict(request.url.params)
            cuerpo = b'{"content":[],"totalElements":42,"advertencia":"x"}'
            return httpx.Response(200, content=cuerpo)

        with cliente_con(handler) as c:
            total = contar_concesiones(
                c, finalidad=12, fechaDesde="01/01/2025", fechaHasta="31/12/2025"
            )

        assert total == 42
        assert vistos["path"] == "/bdnstrans/api/concesiones/busqueda"
        assert vistos["params"]["page"] == "0"
        assert vistos["params"]["pageSize"] == "1"
        assert vistos["params"]["finalidad"] == "12"
        assert vistos["params"]["fechaDesde"] == "01/01/2025"
        assert vistos["params"]["fechaHasta"] == "31/12/2025"

    def test_sin_filtros_solo_pide_page_y_pagesize(self):
        vistos = {}

        def handler(request):
            vistos["params"] = dict(request.url.params)
            cuerpo = b'{"content":[],"totalElements":100,"advertencia":"x"}'
            return httpx.Response(200, content=cuerpo)

        with cliente_con(handler) as c:
            contar_concesiones(c)
        assert vistos["params"] == {"page": "0", "pageSize": "1"}

    def test_page_y_pagesize_no_los_puede_sobreescribir_un_filtro(self):
        """`contar_concesiones` solo necesita `totalElements`: si un
        llamante pasara `pageSize=100` (p. ej. por confundirlo con un
        filtro), no debe pedirse en silencio una página de 100 filas."""
        vistos = {}

        def handler(request):
            vistos["params"] = dict(request.url.params)
            cuerpo = b'{"content":[],"totalElements":1,"advertencia":"x"}'
            return httpx.Response(200, content=cuerpo)

        with cliente_con(handler) as c:
            contar_concesiones(c, pageSize=100, page=5)

        assert vistos["params"]["page"] == "0"
        assert vistos["params"]["pageSize"] == "1"


class TestContarDia:
    """`contar_dia` colapsa en una sola las dos rutas por las que este
    módulo llega a `concesiones/busqueda`: la de `contar_concesiones`, que
    reenvía cadenas tal cual, y la de `recorrer_dia`, que formatea por
    `_fecha_bdns`. Unidad 3 es la primera parte del proyecto que genera
    fechas por aritmética, así que es la primera que puede llegar a
    construir una fecha imposible; medido en vivo, BDNS no la rechaza:
    `fechaDesde=32/13/2025` responde 200 con 7 registros para 2026-02-01,
    mes y día desbordados hacia adelante en silencio. Un conteo tomado por
    esa vía sería real y verosímil -- y del día equivocado."""

    def test_pide_el_dia_en_dd_mm_yyyy_como_ventana_cerrada(self):
        """Se comprueba la petición que sale, no lo que el transporte
        simulado decida devolver: lo que hay que fijar es que la fecha
        viaja en el formato que exige BDNS y que la ventana es un único
        día cerrado (`fechaDesde == fechaHasta`), no un rango."""
        vistos = {}

        def handler(request):
            vistos["params"] = dict(request.url.params)
            cuerpo = b'{"content":[],"totalElements":7,"advertencia":"x"}'
            return httpx.Response(200, content=cuerpo)

        with cliente_con(handler) as c:
            total = contar_dia(c, servidor_concesiones.DIA)

        assert total == 7
        assert vistos["params"]["fechaDesde"] == servidor_concesiones.DIA_BDNS
        assert vistos["params"]["fechaHasta"] == servidor_concesiones.DIA_BDNS
        assert vistos["params"]["fechaDesde"] == vistos["params"]["fechaHasta"]
        # Delega en `contar_concesiones`: misma página única de tamaño 1.
        assert vistos["params"]["page"] == "0"
        assert vistos["params"]["pageSize"] == "1"


class TestEsPersonaFisica:
    """La regla de alcance **de BDNS**: `beneficiario` que empieza por `*` es
    una persona física y no se persiste en ninguna capa de esta fuente
    (docs/superpowers/specs/ingestion/05-scope-rules.md). La regla del BOE es
    la contraria --se quedan todos los adjudicatarios-- y no pasa por aquí;
    que exista no ensancha ni un caso de los de abajo. Es la parte
    crítica para el RGPD de toda la unidad, así que falla cerrado: ante
    cualquier duda sobre el campo, se rompe en vez de conservar."""

    def test_beneficiario_enmascarado_es_persona_fisica(self):
        assert es_persona_fisica({"beneficiario": "****0347* FELIPE X"})

    def test_beneficiario_con_nif_de_organizacion_no_lo_es(self):
        assert not es_persona_fisica({"beneficiario": "J44511038 AGROGANADERIA SCP"})

    def test_un_espacio_delante_de_la_mascara_no_la_esconde(self):
        """Medido el 2026-09-12: hoy ninguno de los 600 registros del día
        trae espacio antes de la máscara, así que esto no parchea nada
        observado -- es la dirección segura en la que equivocarse. BDNS
        rellena con espacios otros campos ("ES - ESPAÑA ", el `instrumento`
        de la fixture), de modo que un espacio a la izquierda de la máscara
        es plausible; y si apareciera, un `startswith` pelado convertiría a
        esa persona en organización y la escribiría a disco."""
        assert es_persona_fisica({"beneficiario": "  ****0347* FELIPE X"})

    def test_sin_la_clave_beneficiario_lanza_en_vez_de_conservar(self):
        """El fallo que no puede ocurrir: si la API renombra el campo,
        `registro.get("beneficiario", "")` no empezaría por `*` y **todas**
        las personas físicas del día pasarían el filtro y acabarían en
        disco. Una restricción del RGPD no puede depender de que una clave
        siga llamándose igual, así que la ausencia se trata como error."""
        with pytest.raises(BeneficiarioAusente):
            es_persona_fisica({"id": 1, "importe": 10.0})

    def test_beneficiario_nulo_o_no_textual_lanza(self):
        with pytest.raises(BeneficiarioAusente):
            es_persona_fisica({"beneficiario": None})
        with pytest.raises(BeneficiarioAusente):
            es_persona_fisica({"beneficiario": 12345})


class TestFiltrarPersonasFisicas:
    def test_devuelve_supervivientes_y_cuenta_descartes_conservando_el_orden(self):
        registros = [
            {"beneficiario": "A1 ORG UNO"},
            {"beneficiario": "*** PERSONA"},
            {"beneficiario": "B2 ORG DOS"},
            {"beneficiario": "*** OTRA PERSONA"},
        ]

        supervivientes, descartados = filtrar_personas_fisicas(registros)

        assert descartados == 2
        assert supervivientes == [
            {"beneficiario": "A1 ORG UNO"},
            {"beneficiario": "B2 ORG DOS"},
        ]

    def test_la_suma_cuadra_siempre(self):
        registros = servidor_concesiones.registros_del_dia()
        supervivientes, descartados = filtrar_personas_fisicas(registros)
        assert len(supervivientes) == servidor_concesiones.ORGANIZACIONES
        assert descartados == servidor_concesiones.PERSONAS_FISICAS
        assert len(supervivientes) + descartados == len(registros)


def _recorrer(cliente, *, page_size, dia=None, reanudacion=None):
    """Recoge las páginas que `recorrer_dia` entrega y devuelve además su
    resumen. `recorrer_dia` no es un generador a propósito -- ver su
    docstring --, así que los tests consumen por callback igual que el
    cargador."""
    paginas: list = []
    resumen = recorrer_dia(
        cliente,
        dia=dia if dia is not None else servidor_concesiones.DIA,
        page_size=page_size,
        al_recibir=paginas.append,
        reanudacion=reanudacion,
    )
    return paginas, resumen


class TestRecorrerDia:
    """Criterio 1 de la unidad 2: la paginación es completa -- la suma de
    las longitudes de `content` de todas las páginas es `totalElements`.

    Tres rechazos del recorrido viven desde la Decisión B (2026-10-14) sólo
    en `tests/bdd/features/unidades/unidad-2-el-dia-pedido-es-el-dia-recibido.feature`,
    que además exige que no se entregue ninguna página al almacén y cuenta
    las peticiones que salen: un registro de otro día, un registro sin
    `fechaConcesion` (los dos `FiltroDeFechaIgnorado`) y un servidor que
    ignora `page` (`PaginacionIncompleta`, brazo 4)."""

    def test_el_dia_completo_en_tres_paginas_de_200(self):
        pedidas: list = []
        with cliente_con(servidor_concesiones.servidor(pedidas=pedidas)) as c:
            paginas, resumen = _recorrer(c, page_size=200)

        # Cada página una sola vez y en orden: un bucle que repitiera la 0
        # sumaría 600 igualmente.
        assert pedidas == [(0, 200), (1, 200), (2, 200)]
        assert [p.numero for p in paginas] == [0, 1, 2]
        assert [p.recibidos for p in paginas] == [200, 200, 200]
        assert sum(p.recibidos for p in paginas) == servidor_concesiones.TOTAL
        assert all(p.total_elements == servidor_concesiones.TOTAL for p in paginas)
        assert tuple(p.descartados for p in paginas) == (
            servidor_concesiones.DESCARTES_POR_PAGINA_200
        )
        assert tuple(len(p.registros) for p in paginas) == (
            servidor_concesiones.SUPERVIVIENTES_POR_PAGINA_200
        )
        assert resumen == {
            "paginas": 3,
            # Sin nada almacenado que reanudar, el recorrido empieza en la 0
            # y lo dice: el resumen no deja esa pregunta sin contestar.
            "desde_pagina": 0,
            "recibidos": servidor_concesiones.TOTAL,
            "registros": servidor_concesiones.ORGANIZACIONES,
            "descartados": servidor_concesiones.PERSONAS_FISICAS,
            "total_elements": servidor_concesiones.TOTAL,
        }

    def test_un_page_size_que_no_divide_al_total_deja_la_ultima_pagina_corta(self):
        """600 = 250 + 250 + 100. El caso de 200 es un múltiplo exacto y
        deja sin ejercitar la última página parcial, que es donde vive el
        off-by-one clásico."""
        with cliente_con(servidor_concesiones.servidor()) as c:
            paginas, resumen = _recorrer(c, page_size=250)

        assert [p.recibidos for p in paginas] == [250, 250, 100]
        assert resumen["recibidos"] == servidor_concesiones.TOTAL
        assert resumen["registros"] == servidor_concesiones.ORGANIZACIONES
        assert resumen["descartados"] == servidor_concesiones.PERSONAS_FISICAS

    def test_pide_el_dia_en_dd_mm_yyyy_y_exige_la_advertencia(self):
        """Medido el 2026-09-12 contra la API real: `fechaDesde=2026-09-03`
        (ISO) devuelve **400**, pero `09/03/2026` -- el mismo día con el
        día y el mes intercambiados -- devuelve **124.471 registros sin
        error**. El formato equivocado que importa no falla: responde otro
        día. Por eso `recorrer_dia` recibe un `datetime.date` y lo formatea
        en un único sitio."""
        vistos = {}

        # Un día de un solo registro: basta para que el recorrido se
        # complete, y una ventana declarada vacía se rechaza (ver
        # `test_el_rechazo_del_dia_vacio_corre_antes_de_la_parada`).
        uno = servidor_concesiones.registros_del_dia()[:1]

        def handler(request):
            vistos["params"] = dict(request.url.params)
            return httpx.Response(
                200,
                content=json.dumps(
                    servidor_concesiones.sobre(uno, pagina=0, page_size=200)
                ).encode("utf-8"),
            )

        with cliente_con(handler) as c:
            _recorrer(c, page_size=200)

        assert vistos["params"]["fechaDesde"] == servidor_concesiones.DIA_BDNS
        assert vistos["params"]["fechaHasta"] == servidor_concesiones.DIA_BDNS
        assert vistos["params"]["pageSize"] == "200"
        assert vistos["params"]["page"] == "0"

    def test_un_sobre_sin_advertencia_se_rechaza(self):
        """`advertencia` es la comprobación de forma del sobre paginado
        (06-validation.md). Se pide `exige_advertencia=True`, así que un
        sobre sin ella no es dato."""

        def handler(request):
            cuerpo = servidor_concesiones.sobre([], pagina=0, page_size=200)
            del cuerpo["advertencia"]
            return httpx.Response(200, content=json.dumps(cuerpo).encode("utf-8"))

        with cliente_con(handler) as c:
            with pytest.raises(RespuestaInvalida):
                _recorrer(c, page_size=200)

    def test_un_sobre_sin_content_se_rechaza(self):
        """Sin `content` no hay página: debe salir un ErrorIngesta con
        nombre, no un KeyError que el orquestador no sabe capturar."""

        def handler(request):
            cuerpo = servidor_concesiones.sobre([], pagina=0, page_size=200)
            del cuerpo["content"]
            return httpx.Response(200, content=json.dumps(cuerpo).encode("utf-8"))

        with cliente_con(handler) as c:
            with pytest.raises(RespuestaInvalida):
                _recorrer(c, page_size=200)

    def test_la_url_de_cada_pagina_reproduce_su_peticion(self):
        """Procedencia: `source_url` tiene que poder repetirse. Una URL sin
        `page` describe otra petición y al repetirla devuelve otra página."""
        with cliente_con(servidor_concesiones.servidor()) as c:
            paginas, _resumen = _recorrer(c, page_size=250)

        for p in paginas:
            assert p.url.startswith(url_concesiones())
            assert f"page={p.numero}" in p.url
            assert "pageSize=250" in p.url
            assert "03%2F09%2F2026" in p.url

    def test_una_pagina_vacia_antes_de_completar_lanza_en_vez_de_girar(self):
        """Un `content` vacío con páginas pendientes no puede ser la señal
        de parada -- si lo fuera, el día se daría por completo con menos
        registros de los que la propia respuesta dice --, ni puede dejar el
        bucle pidiendo páginas vacías indefinidamente."""

        def alterar(numero, cuerpo):
            if numero == 1:
                cuerpo["content"] = []
            return cuerpo

        with cliente_con(servidor_concesiones.servidor(alterar=alterar)) as c:
            with pytest.raises(PaginacionIncompleta):
                _recorrer(c, page_size=200)

    def test_un_total_elements_que_cambia_a_mitad_lanza(self):
        """Si el día crece o mengua mientras se pagina, la suma contra
        `totalElements` deja de significar nada: se compararía un recorrido
        de un estado contra el tamaño de otro. Medido: este mismo día pasó
        de 527 a 600 registros en 24 horas, así que no es hipotético."""

        def alterar(numero, cuerpo):
            if numero == 2:
                cuerpo["totalElements"] = 700
            return cuerpo

        with cliente_con(servidor_concesiones.servidor(alterar=alterar)) as c:
            with pytest.raises(PaginacionIncompleta):
                _recorrer(c, page_size=200)

    def test_el_rechazo_del_dia_vacio_corre_antes_de_la_parada(self):
        """La comprobación tiene que ir *antes* de `recibidos >= total`.
        Con `total = 0`, esa condición se cumple en la primera vuelta
        (`0 >= 0`) y rompe el bucle antes de que nada más pueda mirar: la
        guarda de "página vacía faltando registros" quedaba inalcanzable
        para la única página que existe, y la comparación final era
        `0 != 0`. Una guarda colocada después no se ejecutaría nunca, y el
        test que la acompañase pasaría igualmente."""
        paginas: list = []

        def handler(request):
            cuerpo = servidor_concesiones.sobre([], pagina=0, page_size=200)
            paginas.append(cuerpo["number"])
            return httpx.Response(200, content=json.dumps(cuerpo).encode("utf-8"))

        with cliente_con(handler) as c:
            with pytest.raises(VentanaVacia):
                _recorrer(c, page_size=200)

        # Una sola petición: no se sigue paginando una ventana rechazada.
        assert paginas == [0]

    def test_page_size_invalido_lanza_value_error(self):
        with cliente_con(servidor_concesiones.servidor()) as c:
            with pytest.raises(ValueError):
                _recorrer(c, page_size=0)

    def test_mas_registros_de_los_declarados_lanza(self):
        """El otro lado de la comprobación final: un servidor que entrega
        más de lo que dice tener. La comprobación de "página vacía" no
        puede cazar esto -- ninguna página llega vacía --, así que sin la
        comparación final del recorrido se guardaría un día con más
        registros de los que su propio sobre declara, y la cifra de
        cobertura que se publicase sería mayor que el universo medido."""

        def alterar(numero, cuerpo):
            cuerpo["totalElements"] = 500
            return cuerpo

        with cliente_con(servidor_concesiones.servidor(alterar=alterar)) as c:
            with pytest.raises(PaginacionIncompleta, match="600"):
                _recorrer(c, page_size=200)


class TestReanudarElRecorrido:
    """`recorrer_dia` reanudable, sin que `fuentes/` sepa que existe una
    base de datos.

    `Reanudacion` son cinco valores desnudos -- dos enteros, un entero
    más, un hash y un contador --: los calcula quien sí habla con L0
    (`db.l0`), y aquí sólo se comparan. Esa es toda la costura: el
    recorrido sigue siendo dueño de su bucle y de sus comprobaciones, que
    es lo que su propio docstring exige ("con el callback el bucle es de
    esta función y las comprobaciones no se pueden esquivar").
    """

    @staticmethod
    def _control(registros, *, pagina, page_size, recibidos_antes, total=None):
        """La `Reanudacion` que describiría a L0 tras haber guardado las
        páginas 0..`pagina` de `registros`."""
        contenido = servidor_concesiones.sobre(
            registros, pagina=pagina, page_size=page_size
        )["content"]
        supervivientes, descartados = filtrar_personas_fisicas(contenido)
        return Reanudacion(
            pagina_control=pagina,
            recibidos_antes=recibidos_antes,
            total_elements=servidor_concesiones.TOTAL if total is None else total,
            content_hash=hash_canonico(serializar_canonico(supervivientes)),
            descartados=descartados,
        )

    def test_arranca_en_la_pagina_de_control_y_no_en_la_cero(self):
        registros = servidor_concesiones.registros_del_dia()
        pedidas: list = []
        with cliente_con(
            servidor_concesiones.servidor(registros, pedidas=pedidas)
        ) as c:
            paginas, resumen = _recorrer(
                c,
                page_size=200,
                reanudacion=self._control(
                    registros, pagina=1, page_size=200, recibidos_antes=200
                ),
            )

        assert pedidas == [(1, 200), (2, 200)]
        assert [p.numero for p in paginas] == [1, 2]
        assert resumen["desde_pagina"] == 1
        # `recibidos`, `registros` y `descartados` siguen siendo los de
        # ESTA pasada -- lo que se trajo ahora --, no la cobertura del día:
        # eso lo contesta `paginas_redactadas.cobertura`, y confundirlos es exactamente
        # cómo un resumen de aspecto sano acaba describiendo otra cosa.
        assert resumen["paginas"] == 2
        assert resumen["recibidos"] == 400
        assert resumen["total_elements"] == servidor_concesiones.TOTAL

    def test_un_total_distinto_al_almacenado_abandona_la_reanudacion(self):
        """Y no lanza: **vuelve a recorrer el día entero**. Lanzar sería
        no converger -- el barrido re-paginaría, volvería a reanudar,
        volvería a lanzar --, y no converger sobre el mega-día es el modo
        de fallo que esta tarea existe para cerrar."""
        registros = servidor_concesiones.registros_del_dia()
        pedidas: list = []
        with cliente_con(
            servidor_concesiones.servidor(registros, pedidas=pedidas)
        ) as c:
            paginas, resumen = _recorrer(
                c,
                page_size=200,
                reanudacion=self._control(
                    registros,
                    pagina=1,
                    page_size=200,
                    recibidos_antes=200,
                    total=527,
                ),
            )

        assert pedidas == [(1, 200), (0, 200), (1, 200), (2, 200)]
        assert [p.numero for p in paginas] == [0, 1, 2]
        assert resumen["desde_pagina"] == 0
        assert resumen["recibidos"] == servidor_concesiones.TOTAL

    def test_un_contenido_distinto_en_la_pagina_de_control_la_abandona(self):
        """El total no se mueve; lo que cambia es qué registros trae la
        página de control. Es la mezcla que ninguna suma delata."""
        registros = servidor_concesiones.registros_del_dia()
        control = self._control(
            registros, pagina=1, page_size=200, recibidos_antes=200
        )
        mentiroso = control._replace(content_hash=hash_canonico("[]"))

        pedidas: list = []
        with cliente_con(
            servidor_concesiones.servidor(registros, pedidas=pedidas)
        ) as c:
            _, resumen = _recorrer(c, page_size=200, reanudacion=mentiroso)

        assert pedidas == [(1, 200), (0, 200), (1, 200), (2, 200)]
        assert resumen["desde_pagina"] == 0

    def test_un_descarte_distinto_en_la_pagina_de_control_tambien_la_abandona(
        self,
    ):
        """Las personas físicas no llegan a L0, así que el hash de
        contenido no las ve: una página cuyas organizaciones no se mueven
        pero a la que le llegan personas físicas nuevas tiene el mismo
        `content_hash` y **no es la misma página**. Es la corrección 1 de
        la unidad 2 en `guardar_pagina`, aquí arriba: sin comparar también
        el descarte, la reanudación se apoyaría en una igualdad que no
        mira el 96 % del mega-día."""
        registros = servidor_concesiones.registros_del_dia()
        control = self._control(
            registros, pagina=1, page_size=200, recibidos_antes=200
        )
        mentiroso = control._replace(descartados=control.descartados + 1)

        pedidas: list = []
        with cliente_con(
            servidor_concesiones.servidor(registros, pedidas=pedidas)
        ) as c:
            _, resumen = _recorrer(c, page_size=200, reanudacion=mentiroso)

        assert pedidas == [(1, 200), (0, 200), (1, 200), (2, 200)]
        assert resumen["desde_pagina"] == 0

    def test_la_comprobacion_final_del_recorrido_cuenta_tambien_el_prefijo(self):
        """La guarda que hace falsificable "el día está completo" sólo
        puede comprobarse al terminar, y una reanudación es exactamente
        cómo se pierde: si la suma final sólo mirase lo traído en esta
        pasada, un recorrido que empieza en la página 1 declararía 400 de
        600 y se daría por bueno.

        Aquí la reanudación miente sobre lo ya recibido (0 en vez de 200) y
        el recorrido tiene que negarse en vez de cerrar el día."""
        registros = servidor_concesiones.registros_del_dia()
        control = self._control(
            registros, pagina=1, page_size=200, recibidos_antes=0
        )
        with cliente_con(servidor_concesiones.servidor(registros)) as c:
            with pytest.raises(PaginacionIncompleta):
                _recorrer(c, page_size=200, reanudacion=control)

    def test_un_servidor_que_ignora_page_no_se_cuela_por_la_reanudacion(self):
        """La guarda 4 de `PaginacionIncompleta` -- dos páginas que
        empiezan por el mismo registro -- vive en un diccionario que el
        recorrido construye sobre la marcha, así que una pasada reanudada
        arranca con él casi vacío. Se comprueba que sigue mordiendo: un
        servidor que descarta `page` devuelve la página 0 una y otra vez,
        la página de control no coincide con la almacenada, se abandona la
        reanudación, y el recorrido entero acaba negándose."""
        registros = servidor_concesiones.registros_del_dia()
        control = self._control(
            registros, pagina=1, page_size=200, recibidos_antes=200
        )

        def handler(request):
            page_size = int(request.url.params.get("pageSize", 20))
            cuerpo = servidor_concesiones.sobre(registros, pagina=0, page_size=page_size)
            return httpx.Response(200, content=json.dumps(cuerpo).encode("utf-8"))

        with cliente_con(handler) as c:
            with pytest.raises(PaginacionIncompleta, match="misma") as excinfo:
                _recorrer(c, page_size=200, reanudacion=control)
        # El mensaje acaba en `conteos_dia.error_accion` y la página está sin
        # filtrar: su primer registro puede ser de una persona física, y su
        # `id` señala su concesión (revisión adversaria del 2026-10-15).
        assert str(registros[0]["id"]) not in str(excinfo.value)


class TestUnaPaginaQueSeSolapaConLasAnteriores:
    """ING-1 de la revisión local del 2026-11-13: la guarda 4 sólo comparaba
    el primer id de cada página con los primeros de las anteriores, así que un
    día que se desplaza una posición a mitad de pasada --un alta con el id más
    alto delante y una baja más abajo, con `totalElements` intacto-- pasaba por
    completo con un registro dos veces y otro sin ver."""

    DIA = servidor_concesiones.DIA

    def _registro(self, id_: int) -> dict:
        return {
            "id": id_,
            "fechaConcesion": self.DIA.isoformat(),
            "beneficiario": f"A1111111{id_ % 10} ENTIDAD {id_}",
        }

    def _servidor_que_se_desplaza(self, antes: list[int], despues: list[int]):
        """Sirve la página 0 con el día como era y todas las demás con el día
        como queda tras el alta y la baja: una sola pasada ve los dos
        estados."""
        estados = {
            0: [self._registro(i) for i in antes],
            1: [self._registro(i) for i in despues],
        }

        def handler(request):
            pagina = int(request.url.params["page"])
            page_size = int(request.url.params["pageSize"])
            registros = estados[min(pagina, 1)]
            return httpx.Response(
                200,
                content=json.dumps(
                    servidor_concesiones.sobre(registros, pagina=pagina, page_size=page_size)
                ).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )

        return handler

    def test_un_dia_que_se_desplaza_una_posicion_no_pasa_por_completo(self):
        """Seis registros a tres por página. Entre la página 0 y la 1 el
        servidor da de alta el 2000 (el id más alto, delante) y retira el 996.
        La página 1 empieza por el 998, el último de la 0: no es un primer id
        repetido y las longitudes suman 6 de 6."""
        handler = self._servidor_que_se_desplaza(
            antes=[1000, 999, 998, 997, 996, 995],
            despues=[2000, 1000, 999, 998, 997, 995],
        )
        entregadas: list = []
        with cliente_con(handler) as c:
            with pytest.raises(PaginacionIncompleta, match="mismo registro"):
                recorrer_dia(
                    c, dia=self.DIA, page_size=3, al_recibir=entregadas.append
                )
        # La repetida no se escribe: sólo la página 0 llegó a `al_recibir`.
        assert [p.numero for p in entregadas] == [0]

    def test_el_mensaje_no_nombra_el_id_repetido(self):
        """Mismo motivo que la guarda del primer registro: la página está sin
        filtrar y el mensaje acaba en `conteos_dia.error_accion`."""
        handler = self._servidor_que_se_desplaza(
            antes=[1000, 999, 998, 997, 996, 995],
            despues=[2000, 1000, 999, 998, 997, 995],
        )
        with cliente_con(handler) as c:
            with pytest.raises(PaginacionIncompleta) as excinfo:
                recorrer_dia(c, dia=self.DIA, page_size=3, al_recibir=lambda _: None)
        assert "998" not in str(excinfo.value)

    def test_un_id_repetido_dentro_de_una_misma_pagina_tambien_se_rechaza(self):
        """El grano es el registro, no la frontera entre páginas: el mismo id
        dos veces en una página es el mismo fallo."""
        pagina = [self._registro(i) for i in (1000, 999, 999)]
        handler = servidor_concesiones.servidor(pagina)
        with cliente_con(handler) as c:
            with pytest.raises(PaginacionIncompleta, match="mismo registro"):
                recorrer_dia(c, dia=self.DIA, page_size=3, al_recibir=lambda _: None)

    def test_un_registro_sin_id_entero_llega_a_l0_y_no_tumba_el_dia(self):
        """Revisión de la PR 15: exigir un `id` entero a cada registro hacía
        de un registro malo un día entero en `dead_letter`. Ese registro va a
        L0 con los demás, y la proyección lo pone en cuarentena él solo
        (`INVARIANTE_TIPO`, `parseo/concesiones.py`)."""
        registros = [self._registro(i) for i in (1000, 999, 998)]
        registros[0]["id"] = None
        del registros[1]["id"]
        handler = servidor_concesiones.servidor(registros)
        entregadas: list = []
        with cliente_con(handler) as c:
            resumen = recorrer_dia(
                c, dia=self.DIA, page_size=3, al_recibir=entregadas.append
            )
        assert resumen["recibidos"] == 3
        assert [r.get("id", "falta") for r in entregadas[0].registros] == [None, "falta", 998]

    def test_un_registro_sin_id_que_llega_dos_veces_se_rechaza(self):
        """Sin `id`, la clave es el registro entero: el desplazamiento repite
        el mismo registro, byte a byte, en la página siguiente."""
        sin_id = self._registro(999)
        del sin_id["id"]
        registros = [self._registro(1000), sin_id, dict(sin_id), self._registro(998)]
        handler = servidor_concesiones.servidor(registros)
        entregadas: list = []
        with cliente_con(handler) as c:
            with pytest.raises(PaginacionIncompleta, match="mismo registro"):
                recorrer_dia(c, dia=self.DIA, page_size=2, al_recibir=entregadas.append)
        assert [p.numero for p in entregadas] == [0]

    def test_dos_registros_distintos_sin_id_no_son_un_repetido(self):
        """Contra el falso positivo: sin `id` no se confunden dos registros
        que difieren en algo."""
        a, b = self._registro(999), self._registro(997)
        del a["id"], b["id"]
        handler = servidor_concesiones.servidor([self._registro(1000), a, b])
        with cliente_con(handler) as c:
            resumen = recorrer_dia(c, dia=self.DIA, page_size=3, al_recibir=lambda _: None)
        assert resumen["recibidos"] == 3

    def test_un_dia_sin_solapes_sigue_pasando_aunque_las_paginas_se_toquen(self):
        """Contra el falso positivo: el último id de una página y el primero
        de la siguiente son vecinos, no iguales."""
        ids = [1000, 999, 998, 997, 996, 995]
        handler = servidor_concesiones.servidor([self._registro(i) for i in ids])
        with cliente_con(handler) as c:
            resumen = recorrer_dia(
                c, dia=self.DIA, page_size=3, al_recibir=lambda _: None
            )
        assert resumen["recibidos"] == 6 and resumen["paginas"] == 2


class TestElCuerpoDeMantenimiento:
    """El sexto modo de fallo, `ERR_MANTENIMIENTO_BBDD` (HTTP 200 y JSON
    válido), por los dos caminos del barrido del año que pueden recibirlo:
    la sonda de `contar_dia` y el recorrido de `recorrer_dia`. Ninguno lo
    lee como una cifra ni como una página.

    Hoy lo para el peldaño 8 del cliente, `exige_advertencia=True`, que los
    dos piden; por eso los asertos miran el mensaje y no sólo el tipo. El
    cuerpo medido y el porqué están en
    `tests/red/test_cliente.py::TestElCuerpoDeMantenimiento`.

    Fija el comportamiento de hoy y nada más: si merece peldaño propio o si
    debe dejar de reintentarse son decisiones abiertas del propietario
    (D6-6)."""

    @staticmethod
    def _cliente_en_mantenimiento(peticiones: list):
        """Un `Cliente` con los reintentos de producción (3, los de su
        valor por defecto) y sin dormir entre ellos, contra una fuente que
        contesta siempre el cuerpo de mantenimiento."""

        def handler(request):
            peticiones.append(dict(request.url.params))
            return httpx.Response(
                200,
                content=CUERPO_MANTENIMIENTO,
                headers={"content-type": "application/json"},
            )

        return Cliente(transport=httpx.MockTransport(handler), espera_base=0)

    def test_la_sonda_del_dia_no_lo_lee_como_un_conteo(self):
        peticiones: list = []
        with self._cliente_en_mantenimiento(peticiones) as c:
            with pytest.raises(RespuestaInvalida, match="advertencia"):
                contar_dia(c, servidor_concesiones.DIA)

        # Se reintenta como cualquier forma inválida: en vivo cada intento
        # tarda ~60 s, así que un día así cuesta ~180 s antes de fallar.
        assert len(peticiones) == 3
        assert all(p["pageSize"] == "1" for p in peticiones)

    def test_el_recorrido_del_dia_no_lo_lee_como_una_pagina(self):
        peticiones: list = []
        paginas: list = []
        with self._cliente_en_mantenimiento(peticiones) as c:
            with pytest.raises(RespuestaInvalida, match="advertencia"):
                recorrer_dia(
                    c,
                    dia=servidor_concesiones.DIA,
                    page_size=200,
                    al_recibir=paginas.append,
                )

        # Ninguna página llegó a quien escribe en L0.
        assert paginas == []
        # Tres intentos sobre la página 0, y ni una página más.
        assert [p["page"] for p in peticiones] == ["0", "0", "0"]


@pytest.mark.parametrize("valor", [True, False, 2.0, "2", [2], {"a": 2}, None])
def test_un_id_que_no_es_un_entero_no_es_el_de_una_concesion(valor):
    """`True == 1` y `2.0 == 2` para Python, pero la proyección pone esos
    registros en cuarentena: ninguno es el `id` de una concesión de L1."""
    assert id_de_concesion({"id": valor}) is None


def test_el_id_entero_de_un_registro_es_el_de_su_concesion():
    assert id_de_concesion({"id": 2}) == 2
    assert id_de_concesion({"id": 0}) == 0
    assert id_de_concesion({}) is None
