"""Fuente BDNS: taxonomías y conteo de concesiones (offline, con fixtures).

Ver docs/superpowers/specs/ingestion/02-api-bdns.md
"""

import json
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest

from boe_agent.fuentes.bdns import (
    BASE,
    aplanar_regiones,
    contar_concesiones,
    traer_taxonomia,
    url_taxonomia,
)
from boe_agent.http import Cliente, RespuestaInvalida

FIXTURES = Path(__file__).parent / "fixtures"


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
    def test_finalidades_tiene_21_entradas(self):
        cuerpo = (FIXTURES / "finalidades.json").read_bytes()
        with cliente_con(lambda r: httpx.Response(200, content=cuerpo)) as c:
            datos, _url = traer_taxonomia(c, "finalidades")
        assert len(datos) == 21

    def test_instrumentos_tiene_6_entradas(self):
        cuerpo = (FIXTURES / "instrumentos.json").read_bytes()
        with cliente_con(lambda r: httpx.Response(200, content=cuerpo)) as c:
            datos, _url = traer_taxonomia(c, "instrumentos")
        assert len(datos) == 6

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
