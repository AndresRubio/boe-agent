"""El parser de anuncios del BOE. Puro: recibe XML, devuelve contratos.

Corre sobre la fixtura comiteada (`tests/fixtures/boe/`), que es real salvo por
los nombres de persona, fabricados por la D7-7. Ningún test sale a la red.
"""

from __future__ import annotations

import re
from collections import Counter
from decimal import Decimal
from pathlib import Path

import pytest

from boe_agent.parseo import anuncios
from boe_agent.parseo.anuncios import (
    Contrato,
    ContratoEnCuarentena,
    NoEsUnaFormalizacion,
    parsear,
)

FIXTURA = Path(__file__).parents[1] / "fixtures" / "boe" / "anuncios"


def _anuncio(identificador: str) -> str:
    return (FIXTURA / f"{identificador}.xml").read_text(encoding="utf-8")


def _todas() -> list[tuple[str, str]]:
    return [(p.stem, p.read_text(encoding="utf-8")) for p in sorted(FIXTURA.glob("*.xml"))]


class TestLaReglaEsLaEtiqueta:
    """`Adjudicatarios` está en 29 de 29 formalizaciones; su raíz numérica es
    `12` en 26 y `5` en 3. Y `5` es *Códigos CPV* en otros catorce anuncios del
    mismo día: un número, dos significados (diseño §1)."""

    def test_las_29_formalizaciones_rinden_al_menos_un_adjudicatario(self):
        formalizaciones = [
            (i, t) for i, t in _todas() if "Formalización contrato" in t
        ]
        assert len(formalizaciones) == 29, "la fixtura cambió de población"
        for identificador, texto in formalizaciones:
            salida = parsear(texto, identificador)
            assert isinstance(salida, list), f"{identificador}: {salida}"
            assert salida, f"{identificador}: lista vacía"

    def test_la_raiz_5_se_lee_igual_que_la_12(self):
        # Los 3 anuncios de plantilla B. Un parser anclado en el número los
        # perdería, que es el 11,4% histórico del §03.
        por_raiz = {"12": 0, "5": 0}
        for identificador, texto in _todas():
            m = re.search(r"<dt>\s*(\d+)\.\s*Adjudicatarios", texto)
            if not m:
                continue
            por_raiz[m.group(1)] = por_raiz.get(m.group(1), 0) + 1
            assert isinstance(parsear(texto, identificador), list)
        assert por_raiz == {"12": 26, "5": 3}


class TestLaProfundidadDecideSiHayLotes:
    def test_sin_lotes_el_lote_es_none(self):
        # `12.1) Nombre` -> dos segmentos -> índice de campo, no lote.
        salida = parsear(_anuncio("BOE-B-2025-8960"), "BOE-B-2025-8960")
        assert [c.lote for c in salida] == [None]

    def test_con_lotes_el_segmento_del_medio_es_el_lote(self):
        # `12.1.1` y `12.2.1` -> tres segmentos -> lotes 1 y 2.
        salida = parsear(_anuncio("BOE-B-2025-8986"), "BOE-B-2025-8986")
        assert sorted(c.lote for c in salida) == ["1", "2"]

    def test_un_anuncio_de_un_lote_no_se_convierte_en_tres(self):
        # El defecto exacto que la regla evita: leer el segundo segmento como
        # número de lote convierte `13.1/13.2/13.3` --que son las tres CLASES
        # de valor-- en tres lotes.
        salida = parsear(_anuncio("BOE-B-2025-8960"), "BOE-B-2025-8960")
        assert len(salida) == 1


class TestElImporteEsElDeLaOfertaSeleccionada:
    def test_lee_el_formato_espanol(self):
        salida = parsear(_anuncio("BOE-B-2025-9001"), "BOE-B-2025-9001")
        assert salida[0].importe_adjudicacion == Decimal("627792.00")

    def test_cada_lote_lleva_el_suyo(self):
        salida = parsear(_anuncio("BOE-B-2025-8986"), "BOE-B-2025-8986")
        por_lote = {c.lote: c.importe_adjudicacion for c in salida}
        assert por_lote == {"1": Decimal("222401.01"), "2": Decimal("201343.23")}


#: Lo único que L1 lleva de un anuncio, **enumerado y cerrado**.
#:
#: La decisión 16 (`specs/storage/00-decisions.md`) se llama *«winners and
#: final amounts only»* y nombra lo que se descarta: `valor_oferta_mayor_coste`,
#: `valor_oferta_menor_coste`, `numero_ofertas_recibidas` y
#: `numero_ofertas_pymes`. El propietario la reafirmó el 2026-09-17 en sus
#: propios términos: *«sólo el ganador final o las asignaciones consolidadas;
#: saber a cuánto y a quién se asigna el dinero, no cómo evolucionan las
#: pujas»*.
#:
#: Se escribe como lista blanca y no como lista negra porque una lista negra
#: sólo prohíbe los nombres que alguien previó. `ofertas_pymes` no lleva
#: *mayor*, ni *menor*, ni se llama *importe*, y la versión anterior de este
#: test lo habría dejado entrar.
#:
#: *2026-09-25, S6b:* crece en exactamente cuatro nombres, el procedimiento y el
#: tipo de contrato (código y texto). Describen cómo contrató el comprador, no
#: a los licitadores: nota fechada en `00-decisions.md`, decisión 16.
CAMPOS_DE_L1 = (
    "documento_id",
    "lote",
    "adjudicatario_raw",
    "nif_adjudicatario",
    "importe_adjudicacion",
    "nif_organo",
    "organo_raw",
    "nuts_organo",
    "departamento_codigo",
    "departamento_raw",
    "procedimiento_codigo",
    "procedimiento_raw",
    "tipo_contrato_codigo",
    "tipo_contrato_raw",
    "fila_hash",
)


class TestL1NoLlevaNadaDeLaPuja:
    """Dos razones independientes, y basta con la segunda.

    **Medida:** en 4 de 29 (13,8%) la seleccionada supera a la de *mayor*
    coste, dos veces por órdenes de magnitud --627.792,00 € contra 32,45 €--.
    Son contratos a precio unitario: las ofertas son tarifas y la seleccionada
    es la adjudicación, así que sumarlas entre anuncios suma euros-por-hora
    con euros-por-contrato.

    **De alcance:** la decisión 16. Aunque las tres cifras fueran comparables,
    seguirían fuera. La medida por sí sola dejaría la regla a merced de un
    corpus más limpio; la decisión no.

    L0 conserva los bytes exactos, así que no traerlas aquí no pierde nada:
    vuelve la cifra falsa **imposible** en vez de dejarla desaconsejada.
    """

    def test_el_conjunto_de_campos_esta_cerrado(self):
        assert Contrato._fields == CAMPOS_DE_L1

    def test_la_version_del_parser_esta_fijada(self):
        # Como `test_concesiones.py` fija `concesiones_l1/1`. El `/2` se puso
        # al salir `ofertas_recibidas`, porque los mismos bytes pasaron a dar
        # otro `fila_hash`; sin fijarlo, el siguiente cambio de lo que este
        # módulo produce podría olvidarse sin que nada lo dijera. El /4 (S6b)
        # llegó con el procedimiento y el tipo de contrato en la tupla hasheada.
        assert anuncios.PARSER_VERSION == "anuncios_l1/4"

    def test_el_importe_guardado_es_el_de_la_adjudicacion_y_no_el_menor(self):
        # 9001: seleccionada 627.792,00, mayor 32,45, menor 20,00. Si el parser
        # cogiera "el primer importe del bloque" o "el menor", este test lo dice.
        salida = parsear(_anuncio("BOE-B-2025-9001"), "BOE-B-2025-9001")
        assert salida[0].importe_adjudicacion == Decimal("627792.00")
        assert salida[0].importe_adjudicacion != Decimal("32.45")
        assert salida[0].importe_adjudicacion != Decimal("20.00")


class TestUnaLicitacionNoEsUnDefecto:
    """La lección de la unidad 7: un documento que legítimamente no trae lo que
    buscamos no puede llegar por la misma puerta que uno que no entendemos."""

    def test_una_licitacion_levanta_su_propia_senal(self):
        licitacion = next(i for i, t in _todas() if "Licitación" in t and "Formalización" not in t)
        with pytest.raises(NoEsUnaFormalizacion):
            parsear(_anuncio(licitacion), licitacion)

    def test_y_no_devuelve_lista_vacia(self):
        # Cuarto invariante: un resultado vacío es un error, no un dato.
        for identificador, texto in _todas():
            try:
                salida = parsear(texto, identificador)
            except NoEsUnaFormalizacion:
                continue
            if isinstance(salida, list):
                assert salida, f"{identificador} devolvió []"


class TestLoQueNoSeEntiendeSeCuarentena:
    def test_una_formalizacion_sin_bloque_de_adjudicatarios_se_cuarentena(self):
        texto = _anuncio("BOE-B-2025-8960").replace("Adjudicatarios", "Agraciados")
        salida = parsear(texto, "BOE-B-2025-8960")
        assert isinstance(salida, ContratoEnCuarentena)
        assert "Adjudicatarios" in salida.detalle

    def test_una_formalizacion_sin_importe_se_cuarentena(self):
        texto = _anuncio("BOE-B-2025-8960").replace("Valor de las ofertas", "Precio")
        salida = parsear(texto, "BOE-B-2025-8960")
        assert isinstance(salida, ContratoEnCuarentena)

    def test_la_cuarentena_dice_que_invariante_se_rompio(self):
        texto = _anuncio("BOE-B-2025-8960").replace("Adjudicatarios", "Agraciados")
        salida = parsear(texto, "BOE-B-2025-8960")
        assert salida.invariante in {"sin_adjudicatarios", "sin_importe", "xml_ilegible"}

    def test_un_xml_roto_se_cuarentena_y_no_revienta(self):
        salida = parsear("<documento", "BOE-B-2025-0000")
        assert isinstance(salida, ContratoEnCuarentena)
        assert salida.invariante == "xml_ilegible"


class TestNoInventaNada:
    def test_el_numero_de_contratos_es_el_de_adjudicatarios_declarados(self):
        # El criterio del §8: "awardee count equals value count". Se compara
        # contra un recuento hecho **fuera** del parser, por regex sobre el
        # texto, para que un defecto del recorrido no se esconda a sí mismo.
        for identificador, texto in _todas():
            if "Formalización contrato" not in texto:
                continue
            m = re.search(r"<dt>\s*(\d+)\.\s*Adjudicatarios[^<]*</dt>\s*<dd>", texto)
            raiz = m.group(1)
            declarados = len(
                re.findall(rf"<dt>\s*{raiz}(?:\.\d+)+\)?\s*Nombre:?\s*</dt>", texto)
            )
            salida = parsear(texto, identificador)
            assert len(salida) == declarados, identificador

    def test_cada_contrato_lleva_su_documento(self):
        salida = parsear(_anuncio("BOE-B-2025-8986"), "BOE-B-2025-8986")
        assert {c.documento_id for c in salida} == {"BOE-B-2025-8986"}


class TestElCompradorSaleDelAnuncio:
    """El comprador está en dos sitios del XML, y ninguno es el texto libre:
    el bloque `1. Poder adjudicador` y el `<departamento codigo>` de los
    metadatos. Los valores de cada test salen del fichero que nombra."""

    def test_el_nif_del_organo_sale_del_bloque_1_2(self):
        # BOE-B-2025-8960: `1.2) Número de identificación fiscal: S2826007C.`
        salida = parsear(_anuncio("BOE-B-2025-8960"), "BOE-B-2025-8960")
        assert [c.nif_organo for c in salida] == ["S2826007C"]
        # El NIF del comprador no es el del adjudicatario.
        assert salida[0].nif_organo != salida[0].nif_adjudicatario

    def test_el_nombre_y_el_nuts_salen_del_mismo_bloque(self):
        # BOE-B-2025-8960: `1.1) Nombre` y `1.8) Código NUTS` -> ES300.
        salida = parsear(_anuncio("BOE-B-2025-8960"), "BOE-B-2025-8960")
        assert salida[0].organo_raw == (
            "Dirección Adjunta de Medios Personales y Materiales de la "
            "Abogacía General del Estado"
        )
        assert salida[0].nuts_organo == "ES300"
        # No se cuela la dirección ni el teléfono del mismo bloque.
        assert salida[0].organo_raw != "Marqués de la Ensenada 8"

    def test_el_departamento_sale_de_los_metadatos_no_del_texto(self):
        # BOE-B-2025-8960: `<departamento codigo="9585">`. Es el único sitio
        # donde está: el bloque `1.` no trae ningún departamento.
        salida = parsear(_anuncio("BOE-B-2025-8960"), "BOE-B-2025-8960")
        assert salida[0].departamento_codigo == "9585"
        assert salida[0].departamento_raw == (
            "Ministerio de la Presidencia, Justicia y Relaciones con las Cortes"
        )
        # Y no es el NIF ni el nombre del órgano, que es el error fácil.
        assert salida[0].departamento_raw != salida[0].organo_raw

    def test_la_etiqueta_manda_aunque_la_raiz_cambie(self):
        # La raíz del bloque es `1` en los 43 que lo traen, así que sobre esta
        # fixtura un lector anclado en el número acierta por casualidad. Se
        # renumera el bloque para que la regla del módulo --etiqueta, nunca
        # número-- quede comprobada y no supuesta.
        texto = _anuncio("BOE-B-2025-8960").replace(
            "<dt>1. Poder adjudicador: </dt>", "<dt>7. Poder adjudicador: </dt>"
        )
        salida = parsear(texto, "BOE-B-2025-8960")
        assert [c.nif_organo for c in salida] == ["S2826007C"]

    def test_un_anuncio_sin_bloque_de_poder_adjudicador_no_es_una_cuarentena(self):
        # 4 de los 47 no traen el bloque --29615, 8980, 8984 y 9002-- y
        # ninguno de los 4 es una formalización, así que el caso se comprueba
        # además quitándoselo a una que sí lo es. Un comprador ausente es un
        # `None`, no un error.
        sin_bloque = [
            i
            for i, t in _todas()
            if not re.search(r"<dt>\s*\d+\.\s*Poder adjudicador", t)
        ]
        assert sorted(sin_bloque) == [
            "BOE-B-2025-29615",
            "BOE-B-2025-8980",
            "BOE-B-2025-8984",
            "BOE-B-2025-9002",
        ]
        for identificador in sin_bloque:
            with pytest.raises(NoEsUnaFormalizacion):
                parsear(_anuncio(identificador), identificador)

        texto = _anuncio("BOE-B-2025-8960").replace("Poder adjudicador", "Quien compra")
        salida = parsear(texto, "BOE-B-2025-8960")
        assert isinstance(salida, list), salida
        assert salida[0].nif_organo is None
        assert salida[0].organo_raw is None
        assert salida[0].nuts_organo is None
        # Ausencia no es cadena vacía: `0013` rechaza `''`.
        assert salida[0].nif_organo != ""
        assert salida[0].organo_raw != ""
        assert salida[0].nuts_organo != ""
        # Y el departamento, que vive fuera del bloque, sigue ahí.
        assert salida[0].departamento_codigo == "9585"

    def test_el_punto_final_no_entra_en_el_nif(self):
        # La fuente escribe `S2826007C.`; `0009` y `0013` no admiten el punto.
        salida = parsear(_anuncio("BOE-B-2025-8960"), "BOE-B-2025-8960")
        assert salida[0].nif_organo == "S2826007C"
        assert salida[0].nif_organo != "S2826007C."
        assert salida[0].nuts_organo != "ES300."

    def test_el_espacio_final_de_un_nombre_se_conserva(self):
        # BOE-B-2025-8996 publica `… Servicios Sociales .`: el punto se va, el
        # espacio no. `organo_raw` es lo que la fuente publicó
        # (`05-scope-rules.md`), y esa fixtura es una licitación, así que el
        # caso sólo se ve llamando al lector del bloque.
        _, nombre, _, _, _ = anuncios._poder_adjudicador(_anuncio("BOE-B-2025-8996"))
        assert nombre == (
            "Subdirección General de Análisis Presupuestario y Gestión "
            "Financiera del Instituto de Mayores y Servicios Sociales "
        )
        assert nombre != nombre.strip()


class TestLaVersionDelParserSeMueveCuandoLoQueProduceCambia:
    def test_la_version_no_es_la_anterior(self):
        # Cinco campos más en la tupla hasheada: los mismos bytes dan otro
        # `fila_hash`, y sin mover la versión un reproceso sería
        # indistinguible de una reobservación.
        assert anuncios.PARSER_VERSION != "anuncios_l1/2"

    def test_la_version_no_es_la_de_s7(self):
        # S6b: cuatro campos más en la tupla hasheada. Sin mover la versión, la
        # re-proyección de cada contrato vigente sería indistinguible de una
        # corrección del BOE.
        assert anuncios.PARSER_VERSION != "anuncios_l1/3"


class TestElProcedimientoYElTipoSalenDelAnalisis:
    """S6b. El procedimiento de adjudicación y el tipo de contrato están en el
    bloque `<analisis>` de los metadatos, con código y texto. Cada cifra sale
    del fichero que el test nombra."""

    def test_el_negociado_sin_publicidad_sale_con_su_codigo_y_su_texto(self):
        # BOE-B-2025-8995: `<procedimiento codigo="3">Negociado sin publicidad`,
        # `<tipo codigo="2">Servicios`.
        salida = parsear(_anuncio("BOE-B-2025-8995"), "BOE-B-2025-8995")
        assert [
            (c.procedimiento_codigo, c.procedimiento_raw,
             c.tipo_contrato_codigo, c.tipo_contrato_raw)
            for c in salida
        ] == [("3", "Negociado sin publicidad", "2", "Servicios")]

    def test_un_codigo_vacio_es_none_y_nunca_la_cadena_vacia(self):
        # BOE-B-2025-8987 publica `<procedimiento codigo=""/>`: ni código ni
        # texto. `0026` rechaza `''`.
        (contrato,) = parsear(_anuncio("BOE-B-2025-8987"), "BOE-B-2025-8987")
        assert contrato.procedimiento_codigo is None
        assert contrato.procedimiento_raw is None
        # El tipo del mismo anuncio sí está.
        assert (contrato.tipo_contrato_codigo, contrato.tipo_contrato_raw) == (
            "2", "Servicios",
        )

    def test_cada_lote_lleva_el_procedimiento_de_su_anuncio(self):
        # El procedimiento es del anuncio y la fila es del lote: los dos lotes
        # de BOE-B-2025-8986 lo repiten.
        salida = parsear(_anuncio("BOE-B-2025-8986"), "BOE-B-2025-8986")
        assert {(c.lote, c.procedimiento_codigo, c.procedimiento_raw) for c in salida} == {
            ("1", "1", "Abierto"),
            ("2", "1", "Abierto"),
        }

    def test_la_fixtura_entera(self):
        # Medido el 2026-09-25 sobre las 30 filas que dan las 29 formalizaciones.
        procedimientos, tipos = Counter(), Counter()
        for identificador, texto in _todas():
            try:
                salida = parsear(texto, identificador)
            except NoEsUnaFormalizacion:
                continue
            for c in salida:
                procedimientos[c.procedimiento_codigo] += 1
                tipos[(c.tipo_contrato_codigo, c.tipo_contrato_raw)] += 1
        assert procedimientos == {"1": 24, "3": 3, None: 3}
        assert tipos == {
            ("2", "Servicios"): 23, ("1", "Suministros"): 6, ("3", "Obras"): 1,
        }

    def test_se_lee_del_bloque_analisis_y_de_ningun_otro_sitio(self):
        # Sin `<analisis>` los cuatro son `None` y el anuncio NO se cuarentena:
        # un procedimiento ausente es un dato legítimo, como un comprador
        # ausente (`0013` (b)).
        texto = (
            _anuncio("BOE-B-2025-8995")
            .replace("<analisis>", "<otro>")
            .replace("</analisis>", "</otro>")
        )
        salida = parsear(texto, "BOE-B-2025-8995")
        assert isinstance(salida, list), salida
        assert [
            (c.procedimiento_codigo, c.procedimiento_raw,
             c.tipo_contrato_codigo, c.tipo_contrato_raw)
            for c in salida
        ] == [(None, None, None, None)]


class TestElProcedimientoEntraEnFilaHash:
    """Los mismos bytes con otro procedimiento son otro contrato: `fila_hash`
    cubre los cuatro campos (S6b). Sin eso, una corrección del procedimiento
    por la fuente pasaría por `sin_cambios` y se quedaría fuera de L1."""

    PROCEDIMIENTO = '<procedimiento codigo="1">Abierto</procedimiento>'
    TIPO = '<tipo codigo="2">Servicios</tipo>'

    def _par(self, viejo: str, nuevo: str) -> tuple[Contrato, Contrato]:
        texto = _anuncio("BOE-B-2025-8960")
        assert texto.count(viejo) == 1, viejo
        (antes,) = parsear(texto, "BOE-B-2025-8960")
        (despues,) = parsear(texto.replace(viejo, nuevo), "BOE-B-2025-8960")
        return antes, despues

    def test_cambiar_solo_el_procedimiento_mueve_el_hash(self):
        antes, despues = self._par(
            self.PROCEDIMIENTO,
            '<procedimiento codigo="3">Negociado sin publicidad</procedimiento>',
        )
        assert (despues.procedimiento_codigo, despues.procedimiento_raw) == (
            "3", "Negociado sin publicidad",
        )
        # Nada más se ha movido...
        vaciar = dict(procedimiento_codigo=None, procedimiento_raw=None, fila_hash="")
        assert antes._replace(**vaciar) == despues._replace(**vaciar)
        # ...y el hash sí.
        assert antes.fila_hash != despues.fila_hash

    def test_cambiar_solo_el_tipo_mueve_el_hash(self):
        antes, despues = self._par(self.TIPO, '<tipo codigo="1">Suministros</tipo>')
        vaciar = dict(tipo_contrato_codigo=None, tipo_contrato_raw=None, fila_hash="")
        assert antes._replace(**vaciar) == despues._replace(**vaciar)
        assert antes.fila_hash != despues.fila_hash
