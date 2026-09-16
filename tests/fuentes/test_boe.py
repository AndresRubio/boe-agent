"""El recorrido del sumario. Puro: recibe un dict, devuelve identificadores."""

from datetime import date

import pytest

from boe_agent.fuentes.boe import (
    DocumentoInesperado,
    SinSeccion5A,
    SumarioIlegible,
    es_ausencia_de_edicion,
    exigir_documento,
    identificador_del_sumario,
    identificadores_5a,
    url_anuncio,
    url_sumario,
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
        with pytest.raises(SinSeccion5A):
            identificadores_5a(s)

    def test_el_1_de_enero_de_2025_publica_sin_5a_y_no_es_un_sumario_ilegible(self):
        """El día real, medido 2026-09-16: el 2025-01-01 es un miércoles
        corriente que publica edición corriente (`BOE-S-2025-1`, HTTP 200) con
        las secciones `1`, `2A`, `2B` y `3` y **ninguna 5A**.

        No es un domingo, no hay 404 que lo excuse y el sumario es válido: es
        un día legítimo sin anuncios de contratación, y el conductor lo dará
        por completo con cero anuncios. Por eso tiene que llegarle
        `SinSeccion5A` y no `SumarioIlegible`: si las dos cosas fueran la
        misma excepción, un día que se repite cada año sería indistinguible
        del defecto que la excepción existe para cazar.

        La captura no se commitea -- la `2A` del día es *Nombramientos* y
        lleva nombres de personas físicas (D7-7) -- así que la forma se fija
        sintéticamente. Lo medido que se reproduce aquí es la **lista de
        secciones**; los metadatos son los del ayudante `_sumario`.
        """
        s = _sumario([
            {"codigo": "1", "departamento": [_dep("X", [_item("BOE-A-2025-1")])]},
            {"codigo": "2A", "departamento": [_dep("Y", _item("BOE-A-2025-2"))]},
            {"codigo": "2B", "departamento": [_dep("Y", [_item("BOE-A-2025-3")])]},
            {"codigo": "3", "departamento": [_dep("Z", [_item("BOE-A-2025-4")])]},
        ])
        with pytest.raises(SinSeccion5A) as exc:
            identificadores_5a(s)
        # Hermanas, no una subclase de la otra: el conductor distingue por la
        # clase, y esta aserción es la que muere si alguien las funde.
        assert not isinstance(exc.value, SumarioIlegible)


class TestUnaFormaQueNoConocemos:
    """La otra mitad del reparto: `SumarioIlegible` es "nuestro recorrido no
    entiende esto", nunca "el día no publicó contratos". Un sumario ilegible
    no se puede dar por día completo, y por eso no comparte excepción con el
    1 de enero."""

    def test_una_5a_presente_pero_sin_identificadores_es_ilegible(self):
        # Una 5A que existe y no rinde nada no es un día tranquilo: es una
        # forma que no entendemos. Contarla como cero anuncios publicaría la
        # cifra silenciosamente falsa de siempre.
        s = _sumario([{"codigo": "5A", "departamento": []}])
        with pytest.raises(SumarioIlegible):
            identificadores_5a(s)

    def test_un_sumario_sin_diario_utilizable_es_ilegible(self):
        with pytest.raises(SumarioIlegible):
            identificadores_5a({"data": {"sumario": {"metadatos": {}}}})

    def test_un_diario_vacio_es_ilegible(self):
        # Sin ninguna edición dentro, el sumario no declara nada: no hay día
        # sobre el que afirmar que no hubo contratos.
        with pytest.raises(SumarioIlegible):
            identificadores_5a({"data": {"sumario": {"diario": []}}})


class TestNoInventaIdentificadores:
    def test_un_item_sin_identificador_es_un_error(self):
        s = _sumario([{"codigo": "5A", "departamento": [
            _dep("A", [{"titulo": "sin identificador"}])]}])
        with pytest.raises(SumarioIlegible):
            identificadores_5a(s)


class TestIdentificadorDelSumario:
    """`identificador_del_sumario` no tenía prueba en el plan (Paso 1 nunca
    lo ejercita aunque el Paso 3 lo implementa): añadidas aquí para no
    enviar una función sin probar. Mismo estilo que el resto del fichero."""

    def test_el_camino_feliz_devuelve_el_identificador_del_dia(self):
        s = _sumario([{"codigo": "5A", "departamento": [
            _dep("A", [_item("BOE-B-2025-1")])]}])
        assert identificador_del_sumario(s) == "BOE-S-2025-61"

    def test_un_sumario_que_no_declara_su_identificador_es_ilegible(self):
        # No KeyError ni IndexError crudos: el mismo cuarto invariante que
        # protege a `identificadores_5a` -- un fallo de forma es un
        # ErrorIngesta nombrado, no una excepción interna del intérprete. Y es
        # `SumarioIlegible`, no `SinSeccion5A`: un sumario que no dice cómo se
        # llama no es un día sin contratos, es una forma desconocida.
        with pytest.raises(SumarioIlegible):
            identificador_del_sumario({"data": {"sumario": {"diario": []}}})


class TestLasUrls:
    def test_el_sumario_lleva_la_fecha_compacta(self):
        assert url_sumario(date(2025, 3, 12)).endswith("/sumario/20250312")

    def test_el_sumario_toma_un_date_no_una_cadena(self):
        # La quinta forma de mentir de BDNS -- 32/13/2025 devuelve 200 con
        # registros de otro día -- enseñó que una fecha montada a mano es una
        # fuente de fallo silencioso. Aquí se aplica la misma regla.
        with pytest.raises((AttributeError, TypeError)):
            url_sumario("20250312")

    def test_el_anuncio_va_por_id(self):
        assert url_anuncio("BOE-B-2025-8957").endswith("xml.php?id=BOE-B-2025-8957")


class TestElDomingoSeObserva:
    """El predicado, dicho entero: la petición se hace siempre; un 404 sólo
    es ausencia esperada en domingo; un domingo que conteste 200 se guarda
    como cualquier día."""

    def test_el_domingo_admite_la_ausencia(self):
        assert es_ausencia_de_edicion(date(2025, 3, 9)) is True

    def test_el_miercoles_no(self):
        assert es_ausencia_de_edicion(date(2025, 3, 12)) is False

    def test_un_festivo_entre_semana_tampoco(self):
        # 1 de enero publica con normalidad (03-api-boe.md), así que no hace
        # falta calendario de festivos y no se construye ninguno.
        assert es_ausencia_de_edicion(date(2025, 1, 1)) is False


class TestElSobreDeErrorNoEsUnAnuncio:
    """El sobre de error del BOE es XML bien formado. Con un 200 pasaría
    entera la escalera de `red/cliente.py`, que después del peldaño 2 no mira
    la forma de un cuerpo de texto."""

    def test_un_documento_de_verdad_pasa(self):
        exigir_documento('<?xml version="1.0"?><documento><metadatos/></documento>',
                         "BOE-B-2025-8957")

    def test_el_sobre_de_error_no(self):
        with pytest.raises(DocumentoInesperado):
            exigir_documento(
                '<?xml version="1.0"?><response><status><code>404</code>'
                "</status><data/></response>",
                "BOE-B-2025-8957",
            )

    def test_un_xml_roto_no(self):
        with pytest.raises(DocumentoInesperado):
            exigir_documento("<documento", "BOE-B-2025-8957")
