"""El recorrido del sumario. Puro: recibe un dict, devuelve identificadores."""

import pytest

from boe_agent.fuentes.boe import (
    Seccion5AAusente,
    identificador_del_sumario,
    identificadores_5a,
)


def _sumario(secciones: list[dict]) -> dict:
    return {"data": {"sumario": {
        "metadatos": {"publicacion": "BOE", "fecha_publicacion": "20250312"},
        "diario": [{"numero": "61",
                    "sumario_diario": {"identificador": "BOE-S-2025-61"},
                    "seccion": secciones}],
    }}}


def _dep(nombre: str, items):
    return {"codigo": "C", "nombre": nombre, "item": items}


def _item(ident: str) -> dict:
    return {"identificador": ident, "titulo": "t", "url_xml": {"texto": "u"}}


class TestElItemPuedeSerListaOObjetoSuelto:
    """Medido 2026-09-16: 7 de 15 departamentos del 2025-03-12 traen `item`
    como objeto suelto, y un recorrido con `isinstance(it, dict)` pierde el
    15,2 % del día sin levantar nada."""

    def test_recoge_los_de_una_lista(self):
        s = _sumario([{"codigo": "5A", "departamento": [
            _dep("A", [_item("BOE-B-2025-1"), _item("BOE-B-2025-2")])]}])
        assert identificadores_5a(s) == ["BOE-B-2025-1", "BOE-B-2025-2"]

    def test_recoge_tambien_el_objeto_suelto(self):
        s = _sumario([{"codigo": "5A", "departamento": [
            _dep("A", _item("BOE-B-2025-1"))]}])
        assert identificadores_5a(s) == ["BOE-B-2025-1"]

    def test_los_mezcla_en_el_orden_del_sumario(self):
        s = _sumario([{"codigo": "5A", "departamento": [
            _dep("A", [_item("BOE-B-2025-1")]),
            _dep("B", _item("BOE-B-2025-2")),
            _dep("C", [_item("BOE-B-2025-3"), _item("BOE-B-2025-4")])]}])
        assert identificadores_5a(s) == [
            "BOE-B-2025-1", "BOE-B-2025-2", "BOE-B-2025-3", "BOE-B-2025-4"]


class TestLaNormalizacionEsDeTodoslosNiveles:
    """`departamento` y `seccion` son el mismo artefacto del serializador un
    nivel más arriba. No se ha observado un día así -- los dos medidos traen
    14 y 15 departamentos -- y por eso justamente se normalizan: el día ligero
    que los colapsaría es el que ninguna fixtura contiene."""

    def test_un_solo_departamento_suelto(self):
        s = _sumario([{"codigo": "5A",
                       "departamento": _dep("A", [_item("BOE-B-2025-1")])}])
        assert identificadores_5a(s) == ["BOE-B-2025-1"]

    def test_una_sola_seccion_suelta(self):
        s = {"data": {"sumario": {
            "metadatos": {},
            "diario": [{"numero": "1",
                        "sumario_diario": {"identificador": "BOE-S-2025-1"},
                        "seccion": {"codigo": "5A", "departamento": [
                            _dep("A", [_item("BOE-B-2025-1")])]}}],
        }}}
        assert identificadores_5a(s) == ["BOE-B-2025-1"]


class TestSoloLa5A:
    def test_ignora_las_demas_secciones(self):
        s = _sumario([
            {"codigo": "1", "departamento": [_dep("X", [_item("BOE-A-2025-9")])]},
            {"codigo": "5A", "departamento": [_dep("A", [_item("BOE-B-2025-1")])]},
            {"codigo": "5B", "departamento": [_dep("Z", [_item("BOE-B-2025-8")])]},
        ])
        assert identificadores_5a(s) == ["BOE-B-2025-1"]

    def test_sin_seccion_5a_es_un_error_no_una_lista_vacia(self):
        # Cuarto invariante: un resultado vacío es un estado de error, no un
        # dato. Una lista vacía aquí se sumaría como "día sin contratos".
        s = _sumario([{"codigo": "1", "departamento": [_dep("X", [_item("BOE-A-2025-9")])]}])
        with pytest.raises(Seccion5AAusente):
            identificadores_5a(s)


class TestNoInventaIdentificadores:
    def test_un_item_sin_identificador_es_un_error(self):
        s = _sumario([{"codigo": "5A", "departamento": [
            _dep("A", [{"titulo": "sin identificador"}])]}])
        with pytest.raises(Seccion5AAusente):
            identificadores_5a(s)


class TestIdentificadorDelSumario:
    """`identificador_del_sumario` no tenía prueba en el plan (Paso 1 nunca
    lo ejercita aunque el Paso 3 lo implementa): añadidas aquí para no
    enviar una función sin probar. Mismo estilo que el resto del fichero."""

    def test_el_camino_feliz_devuelve_el_identificador_del_dia(self):
        s = _sumario([{"codigo": "5A", "departamento": [
            _dep("A", [_item("BOE-B-2025-1")])]}])
        assert identificador_del_sumario(s) == "BOE-S-2025-61"

    def test_un_sumario_malformado_levanta_seccion_5a_ausente(self):
        # No KeyError ni IndexError crudos: el mismo cuarto invariante que
        # protege a `identificadores_5a` -- un fallo de forma es un
        # ErrorIngesta nombrado, no una excepción interna del intérprete.
        with pytest.raises(Seccion5AAusente):
            identificador_del_sumario({"data": {"sumario": {"diario": []}}})
