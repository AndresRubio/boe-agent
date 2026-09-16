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


def _dep_texto(nombre: str, texto):
    """Un departamento que cuelga sus anuncios de `texto` en vez de `item`.

    Medido 2026-09-16 sobre el sumario del 2025-08-15: el único departamento
    de su 5A trae exactamente las claves `['codigo', 'nombre', 'texto']`, y no
    `['codigo', 'item', 'nombre']` como los 29 departamentos de los dos días
    sobre los que se escribió la §1.1.
    """
    return {"codigo": "C", "nombre": nombre, "texto": texto}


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


class TestElDepartamentoPuedeColgarSusItemsDeTexto:
    """Medido 2026-09-16 sobre cuatro sumarios cacheados: el departamento no
    lleva siempre `item`; a veces interpone un nivel `texto`.

    | día | deps 5A | con `texto` | items directos | items bajo `texto` |
    |---|---:|---:|---:|---:|
    | 2025-03-12 | 15 | 0 | 46 | 0 |
    | 2025-06-11 | 14 | 0 | 58 | 0 |
    | 2025-08-15 | 1 | 1 | 0 | 1 |
    | 2025-01-01 | 0 | 0 | 0 | 0 (sin 5A) |

    Los dos días sobre los que se escribió la §1.1 traen **cero** casos de esta
    forma, así que ninguna fixtura construida a partir de ellos podía cazarla.

    Es el mismo fallo silencioso que la §1.1, un nivel más arriba:
    `departamento.get("item")` devuelve `None` en un departamento con `texto`,
    `_como_lista(None)` devuelve `[]`, y ese departamento no aporta nada sin
    levantar nada. El 2025-08-15 se salvó por suerte -- *todos* sus
    departamentos eran de esta forma, el total salió vacío y saltó la guarda de
    5A vacía -- pero en un día mixto el total no sale vacío y los anuncios
    bajo `texto` se pierden sin rastro.
    """

    def test_recoge_el_item_unico_bajo_un_texto_suelto(self):
        # La forma exacta del 2025-08-15: `texto` es un dict pelado cuya única
        # clave es `item`, y ese `item` es a su vez un objeto suelto.
        s = _sumario([{"codigo": "5A",
                       "departamento": _dep_texto("A", {"item": _item("BOE-B-2025-1")})}])
        assert identificadores_5a(s) == ["BOE-B-2025-1"]

    def test_recoge_la_lista_de_items_bajo_texto(self):
        # `item` bajo `texto` también es lista-o-objeto: medido el mismo día
        # sobre la 5C del 2025-06-11, cuyo departamento con `texto` trae el
        # `item` como lista. No es una excepción a la regla del serializador,
        # es la regla otra vez.
        s = _sumario([{"codigo": "5A", "departamento": [
            _dep_texto("A", {"item": [_item("BOE-B-2025-1"), _item("BOE-B-2025-2")]})]}])
        assert identificadores_5a(s) == ["BOE-B-2025-1", "BOE-B-2025-2"]

    def test_texto_tambien_se_normaliza_si_viene_como_lista(self):
        # No se ha observado un `texto` como lista en los cuatro cuerpos
        # cacheados -- siempre dict pelado -- y por eso justamente se
        # normaliza: es el mismo artefacto del serializador que la §1.1
        # documenta, y el día que lo colapse es el que ninguna fixtura tiene.
        s = _sumario([{"codigo": "5A", "departamento": [
            _dep_texto("A", [{"item": _item("BOE-B-2025-1")},
                             {"item": [_item("BOE-B-2025-2")]}])]}])
        assert identificadores_5a(s) == ["BOE-B-2025-1", "BOE-B-2025-2"]

    def test_un_dia_mixto_no_pierde_los_de_texto(self):
        # **El caso que falla en silencio.** Con departamentos directos en la
        # misma 5A el total no sale vacío, la guarda de 5A vacía no salta y
        # los anuncios colgados de `texto` desaparecen sin error ni registro.
        # Ningún test de sólo-`texto` puede cazarlo: aquel salta por la guarda.
        s = _sumario([{"codigo": "5A", "departamento": [
            _dep("A", [_item("BOE-B-2025-1")]),
            _dep_texto("B", {"item": _item("BOE-B-2025-2")}),
            _dep("C", _item("BOE-B-2025-3")),
            _dep_texto("D", {"item": [_item("BOE-B-2025-4"), _item("BOE-B-2025-5")]}),
            _dep("E", [_item("BOE-B-2025-6"), _item("BOE-B-2025-7")])]}])
        assert identificadores_5a(s) == [
            "BOE-B-2025-1", "BOE-B-2025-2", "BOE-B-2025-3", "BOE-B-2025-4",
            "BOE-B-2025-5", "BOE-B-2025-6", "BOE-B-2025-7"]


class TestUnDepartamentoDeFormaDesconocidaNoEsUnCero:
    """La lección entera del defecto: `get("item") or nada` convirtió una
    forma desconocida en un cero. Se enumera lo conocido -- `item` y `texto` --
    y se rechaza lo demás en voz alta, nombrando las claves que traía."""

    def test_un_departamento_sin_item_ni_texto_es_ilegible(self):
        # `epigrafe` existe de verdad en el sumario -- las secciones 1, 2A, 2B
        # y 3 de los cuatro días lo traen -- pero nunca se ha observado en una
        # 5A. Si aparece, tiene que llegar como error y no como cero.
        s = _sumario([{"codigo": "5A", "departamento": [
            {"codigo": "C", "nombre": "A",
             "epigrafe": [{"nombre": "e", "item": [_item("BOE-B-2025-1")]}]}]}])
        with pytest.raises(SumarioIlegible) as exc:
            identificadores_5a(s)
        # Nombra lo que traía: sin las claves, el error no dice qué medir.
        assert "epigrafe" in str(exc.value)

    def test_un_departamento_desconocido_no_se_esconde_tras_los_demas(self):
        # Mismo caso, en un día mixto: la forma desconocida no puede quedar
        # tapada por los departamentos que sí se entienden.
        s = _sumario([{"codigo": "5A", "departamento": [
            _dep("A", [_item("BOE-B-2025-1")]),
            {"codigo": "C", "nombre": "B", "epigrafe": []}]}])
        with pytest.raises(SumarioIlegible):
            identificadores_5a(s)

    def test_un_texto_que_no_trae_item_es_ilegible(self):
        # El mismo razonamiento un nivel más abajo: un `texto` con `epigrafe`
        # dentro es la forma que traen las secciones 1 y 2A del 2025-01-01 y
        # del 2025-08-15. Desconocida aquí, así que se rechaza.
        s = _sumario([{"codigo": "5A", "departamento": [
            _dep_texto("A", {"epigrafe": [{"nombre": "e"}]})]}])
        with pytest.raises(SumarioIlegible) as exc:
            identificadores_5a(s)
        assert "epigrafe" in str(exc.value)

    def test_un_departamento_que_no_rinde_ningun_item_es_ilegible(self):
        # `item` presente y vacío es la misma silenciosa cifra cero por otra
        # puerta. Un departamento existe porque publicó algo.
        s = _sumario([{"codigo": "5A", "departamento": [
            _dep("A", [_item("BOE-B-2025-1")]), _dep("B", [])]}])
        with pytest.raises(SumarioIlegible):
            identificadores_5a(s)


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
