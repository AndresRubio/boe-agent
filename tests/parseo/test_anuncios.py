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
    """`Adjudicatarios` está en 29 de 29 formalizaciones del día capturado; su
    raíz numérica es `12` en 26 y `5` en 3. Y `5` es *Códigos CPV* en otros
    catorce anuncios del mismo día: un número, dos significados (diseño §1).
    S9c añade dos formalizaciones más, las dos de raíz `12`, y S9d una, 385,
    también de raíz `12`."""

    def test_las_32_formalizaciones_rinden_al_menos_un_adjudicatario(self):
        # 29 del día capturado + las dos de S9c (2696 y 1075) + la de S9d (385).
        formalizaciones = [
            (i, t) for i, t in _todas() if "Formalización contrato" in t
        ]
        assert len(formalizaciones) == 32, "la fixtura cambió de población"
        # Entre ellas, los 3 anuncios de plantilla B (raíz `5`): un parser
        # anclado en el número los perdería, que es el 11,4% histórico del §03.
        # 26 + las dos de S9c + la de S9d (385), que son de plantilla A.
        por_raiz = Counter(
            re.search(r"<dt>\s*(\d+)\.\s*Adjudicatarios", t).group(1)
            for _, t in formalizaciones
        )
        assert por_raiz == {"12": 29, "5": 3}, "la fixtura cambió de población"
        for identificador, texto in formalizaciones:
            salida = parsear(texto, identificador)
            assert isinstance(salida, list), f"{identificador}: {salida}"
            # Cuarto invariante: un resultado vacío es un error, no un dato.
            assert salida, f"{identificador}: lista vacía"


class TestLaProfundidadDecideSiHayLotes:
    def test_sin_lotes_el_lote_es_none(self):
        # `12.1) Nombre` -> dos segmentos -> índice de campo, no lote. Y un
        # solo contrato: leer el segundo segmento como número de lote
        # convertiría `13.1/13.2/13.3` --las tres CLASES de valor-- en tres.
        salida = parsear(_anuncio("BOE-B-2025-8960"), "BOE-B-2025-8960")
        assert [c.lote for c in salida] == [None]

    def test_con_lotes_el_segmento_del_medio_es_el_lote(self):
        # `12.1.1` y `12.2.1` -> tres segmentos -> lotes 1 y 2.
        salida = parsear(_anuncio("BOE-B-2025-8986"), "BOE-B-2025-8986")
        assert sorted(c.lote for c in salida) == ["1", "2"]


class TestElImporteEsElDeLaOfertaSeleccionada:
    def test_lee_el_formato_espanol(self):
        # 9001: seleccionada 627.792,00, mayor 32,45, menor 20,00. Si el parser
        # cogiera "el primer importe del bloque" o "el menor", esto lo dice.
        texto = _anuncio("BOE-B-2025-9001")
        # Control positivo: la seleccionada supera a la de mayor coste (precio
        # unitario, `TestL1NoLlevaNadaDeLaPuja`). Un parser que la recortara a
        # la de mayor coste daría 32,45; sin la anomalía en la fixtura, esto
        # ya no lo vería.
        assert "627.792,00 euros" in texto and "32,45 euros" in texto
        salida = parsear(texto, "BOE-B-2025-9001")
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
#:
#: *2026-10-16, A2+A3:* crece en exactamente tres nombres, el CPV de
#: `<materias_cpv>` (códigos y texto) y `es_pyme`. El CPV describe lo que se
#: compró y `es_pyme` al ganador, no a los licitadores (diseño A2+A3, DA-5).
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
    "cpv_codigos",
    "cpv_raw",
    "es_pyme",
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
        # módulo produce podría olvidarse sin que nada lo dijera. El /3 (S7)
        # llegó con los cinco campos del comprador en la tupla hasheada; el /4
        # (S6b), con el procedimiento y el tipo de contrato; el /5 (S9c), con
        # el importe de cada contrato en vez del del lote; el /6 (S9d), con los
        # adjudicatarios de un mismo contrato sin lotes en un solo lote; el /7
        # (A2+A3), con el CPV y `es_pyme` en la tupla hasheada; el /8 (ING-2),
        # con los nombres desescapados. Fijar la vigente descarta cada una de
        # las anteriores.
        assert anuncios.PARSER_VERSION == "anuncios_l1/8"


class TestUnaLicitacionNoEsUnDefecto:
    """La lección de la unidad 7: un documento que legítimamente no trae lo que
    buscamos no puede llegar por la misma puerta que uno que no entendemos."""

    def test_una_licitacion_levanta_su_propia_senal(self):
        licitacion = next(i for i, t in _todas() if "Licitación" in t and "Formalización" not in t)
        with pytest.raises(NoEsUnaFormalizacion):
            parsear(_anuncio(licitacion), licitacion)

    @pytest.mark.parametrize(
        ("etiqueta", "modalidad", "no_adjudica"),
        [
            pytest.param('<modalidad codigo="L">Licitación</modalidad>', "Licitación", True,
                         id="licitacion"),
            pytest.param('<modalidad codigo="O">Otros</modalidad>', "Otros", False, id="otros"),
            pytest.param('<modalidad codigo="A">Adjudicación</modalidad>', "Adjudicación", False,
                         id="adjudicacion"),
            pytest.param('<modalidad codigo="F"></modalidad>', "", False, id="vacia"),
            pytest.param("", None, False, id="sin-etiqueta"),
        ],
    )
    def test_la_senal_dice_que_modalidad_leyo_y_si_dice_que_no_adjudica(
        self, etiqueta, modalidad, no_adjudica
    ):
        # R-9 y RV-2 cierran contratos y cuarentenas sólo si la lectura dice que
        # el anuncio no adjudica. Una etiqueta que falta, vacía o desconocida no
        # lo dice: sólo dice que no se lee como formalización. `Otros` tampoco:
        # en 5433, entre sus 609 anuncios hay una formalización y correcciones
        # de formalizaciones (`hechos-medidos.md`, modalidades del BOE).
        formalizacion = "BOE-B-2025-8960"
        original = _anuncio(formalizacion)
        texto = original.replace(
            '<modalidad codigo="F">Formalización contrato</modalidad>', etiqueta
        )
        assert texto != original
        with pytest.raises(NoEsUnaFormalizacion) as senal:
            parsear(texto, formalizacion)
        assert (senal.value.modalidad, senal.value.dice_que_no_adjudica) == (modalidad, no_adjudica)


class TestLoQueNoSeEntiendeSeCuarentena:
    def test_una_formalizacion_sin_bloque_de_adjudicatarios_se_cuarentena(self):
        texto = _anuncio("BOE-B-2025-8960").replace("Adjudicatarios", "Agraciados")
        salida = parsear(texto, "BOE-B-2025-8960")
        assert isinstance(salida, ContratoEnCuarentena)
        assert salida.invariante == "sin_adjudicatarios"
        assert "Adjudicatarios" in salida.detalle

    def test_una_formalizacion_sin_importe_se_cuarentena(self):
        texto = _anuncio("BOE-B-2025-8960").replace("Valor de las ofertas", "Precio")
        salida = parsear(texto, "BOE-B-2025-8960")
        assert isinstance(salida, ContratoEnCuarentena)

    def test_un_xml_roto_se_cuarentena_y_no_revienta(self):
        salida = parsear("<documento", "BOE-B-2025-0000")
        assert isinstance(salida, ContratoEnCuarentena)
        assert salida.invariante == "xml_ilegible"

    COMPRADOR = "<dd>Dirección Adjunta de Medios Personales"

    def _con_comprador(self, prefijo: str, *, en_cdata: bool) -> str:
        texto = _anuncio("BOE-B-2025-8960")
        assert texto.count(self.COMPRADOR) == texto.count("<texto>") == 1
        texto = texto.replace(self.COMPRADOR, self.COMPRADOR.replace("<dd>", f"<dd>{prefijo}"))
        if en_cdata:
            texto = texto.replace("<texto>", "<texto><![CDATA[").replace("</texto>", "]]></texto>")
        return texto

    @pytest.mark.parametrize("en_cdata", [False, True], ids=["texto", "cdata"])
    @pytest.mark.parametrize(
        "ilegal", ["\x1e", "\x1f", "&#30;", "&#x1F;", "&#0;", "&#xD800;", "&#x110000;"]
    )
    def test_un_caracter_que_xml_no_admite_no_llega_a_ningun_contrato(self, ilegal, en_cdata):
        # `organo_grafia` rechaza U+001E y U+001F, y `text` no admite los demás.
        # En CDATA una referencia es texto para expat, pero `_desescapar` la
        # resuelve.
        texto = self._con_comprador(ilegal, en_cdata=en_cdata)
        salida = parsear(texto, "BOE-B-2025-8960")
        assert isinstance(salida, ContratoEnCuarentena)
        assert salida.invariante == "xml_ilegible"

    def test_una_referencia_legal_en_cdata_no_aparta_el_anuncio(self):
        salida = parsear(self._con_comprador("&#65; ", en_cdata=True), "BOE-B-2025-8960")
        assert isinstance(salida, list), salida
        assert salida[0].organo_raw is not None
        assert salida[0].organo_raw.startswith("A Dirección Adjunta")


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
        # El punto final no entra: `0009` y `0013` no lo admiten.
        salida = parsear(_anuncio("BOE-B-2025-8960"), "BOE-B-2025-8960")
        assert [c.nif_organo for c in salida] == ["S2826007C"]
        # El NIF del comprador no es el del adjudicatario.
        assert salida[0].nif_organo != salida[0].nif_adjudicatario

    def test_el_nombre_y_el_nuts_salen_del_mismo_bloque(self):
        # BOE-B-2025-8960: `1.1) Nombre` y `1.8) Código NUTS` -> ES300, sin el
        # punto final que publica la fuente.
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
        # Medido el 2026-09-25 sobre las 30 filas que dan las 29 formalizaciones;
        # S9c suma 38: 2696 (35, `codigo=""`, Suministros) y 1075 (3, Abierto,
        # Servicios), medido el 2026-10-01. S9d suma 385: 2 filas, `codigo="1"`
        # Abierto y `codigo="2"` Servicios en su `<analisis>`.
        procedimientos, tipos = Counter(), Counter()
        for identificador, texto in _todas():
            try:
                salida = parsear(texto, identificador)
            except NoEsUnaFormalizacion:
                continue
            for c in salida:
                procedimientos[c.procedimiento_codigo] += 1
                tipos[(c.tipo_contrato_codigo, c.tipo_contrato_raw)] += 1
        assert procedimientos == {"1": 29, "3": 3, None: 38}
        assert tipos == {
            ("2", "Servicios"): 28, ("1", "Suministros"): 41, ("3", "Obras"): 1,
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
        primero = parsear(texto, "BOE-B-2025-8960")
        segundo = parsear(texto.replace(viejo, nuevo), "BOE-B-2025-8960")
        assert isinstance(primero, list) and isinstance(segundo, list)
        (antes,) = primero
        (despues,) = segundo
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


#: La clave de un adjudicatario fijado: `(documento_id, lote,
#: adjudicatario_raw, nif_adjudicatario)`; el lote y el NIF pueden faltar.
Clave = tuple[str, str | None, str, str | None]

#: Lo que el parser `anuncios_l1/4` daba de cada fixtura, **antes de S9c**:
#: `(documento_id, lote, adjudicatario_raw, nif_adjudicatario) -> importe`,
#: en el orden en que los devolvía. Calculado el 2026-10-01 con el código de
#: antes del cambio, sobre las fixturas ya comiteadas.
#:
#: Por qué se fija la clave entera: en S9c la clave de un contrato vigente es
#: el anuncio, el lote y el adjudicatario (diseño §2.1). Si el parser cambiara
#: cómo extrae el lote, el nombre o el NIF, cada fila cambiaría de clave y la
#: re-proyección la leería como un adjudicatario nuevo más otro retirado.
#: El importe sólo cambia donde S9c dice que cambie: el lote 1 de 1075.
ANTES_DE_S9C: dict[Clave, Decimal] = {
    ('BOE-B-2025-1075', '1', 'Logística Fabricados Cuatro, S.A', 'B20912408'): Decimal('26255000.00'),
    ('BOE-B-2025-1075', '1', 'Mantenimientos Fabricados Cuatro, S.A', 'A80473424'): Decimal('26255000.00'),
    ('BOE-B-2025-1075', '2', 'Instalaciones Fabricados Cuatro, S.A', None): Decimal('12222000.00'),
    ('BOE-B-2025-2696', '1', 'Construcciones Fabricados Cuatro, S.A', 'A47329180'): Decimal('91200000.00'),
    ('BOE-B-2025-2696', '1', 'Consultoría Fabricados Cuatro, S.A', 'A79842654'): Decimal('91200000.00'),
    ('BOE-B-2025-2696', '1', 'Instalaciones Fabricados Tres, S.A', 'B46066361'): Decimal('91200000.00'),
    ('BOE-B-2025-2696', '1', 'Mantenimientos Fabricados Tres, S.A', 'A28012342'): Decimal('91200000.00'),
    ('BOE-B-2025-2696', '1', 'Servicios Fabricados Cuatro, S.A', 'A60622743'): Decimal('91200000.00'),
    ('BOE-B-2025-2696', '1', 'Suministros Fabricados Cuatro, S.A', 'A79380465'): Decimal('91200000.00'),
    ('BOE-B-2025-2696', '1', 'Tecnologías Fabricados Cuatro, S.A', 'B50629187'): Decimal('91200000.00'),
    ('BOE-B-2025-2696', '2', 'Construcciones Fabricados Cuatro, S.A', 'A47329180'): Decimal('37920000.00'),
    ('BOE-B-2025-2696', '2', 'Consultoría Fabricados Cuatro, S.A', 'A79842654'): Decimal('37920000.00'),
    ('BOE-B-2025-2696', '2', 'Instalaciones Fabricados Tres, S.A', 'B46066361'): Decimal('37920000.00'),
    ('BOE-B-2025-2696', '2', 'Servicios Fabricados Cuatro, S.A', 'A60622743'): Decimal('37920000.00'),
    ('BOE-B-2025-2696', '2', 'Suministros Fabricados Cuatro, S.A', 'A79380465'): Decimal('37920000.00'),
    ('BOE-B-2025-2696', '2', 'Tecnologías Fabricados Cuatro, S.A', 'B50629187'): Decimal('37920000.00'),
    ('BOE-B-2025-2696', '3', 'Construcciones Fabricados Cuatro, S.A', 'A47329180'): Decimal('49440000.00'),
    ('BOE-B-2025-2696', '3', 'Consultoría Fabricados Cuatro, S.A', 'A79842654'): Decimal('49440000.00'),
    ('BOE-B-2025-2696', '3', 'Ingeniería Fabricados Cuatro, S.A', 'B85432805'): Decimal('49440000.00'),
    ('BOE-B-2025-2696', '3', 'Instalaciones Fabricados Tres, S.A', 'B46066361'): Decimal('49440000.00'),
    ('BOE-B-2025-2696', '3', 'Mantenimientos Fabricados Tres, S.A', 'A28012342'): Decimal('49440000.00'),
    ('BOE-B-2025-2696', '3', 'Servicios Fabricados Cuatro, S.A', 'A60622743'): Decimal('49440000.00'),
    ('BOE-B-2025-2696', '3', 'Suministros Fabricados Cuatro, S.A', 'A79380465'): Decimal('49440000.00'),
    ('BOE-B-2025-2696', '3', 'Tecnologías Fabricados Cuatro, S.A', 'B50629187'): Decimal('49440000.00'),
    ('BOE-B-2025-2696', '4', 'Construcciones Fabricados Cuatro, S.A', 'A47329180'): Decimal('28800000.00'),
    ('BOE-B-2025-2696', '4', 'Consultoría Fabricados Cuatro, S.A', 'A79842654'): Decimal('28800000.00'),
    ('BOE-B-2025-2696', '4', 'Ingeniería Fabricados Cuatro, S.A', 'B85432805'): Decimal('28800000.00'),
    ('BOE-B-2025-2696', '4', 'Mantenimientos Fabricados Tres, S.A', 'A28012342'): Decimal('28800000.00'),
    ('BOE-B-2025-2696', '4', 'Montajes Fabricados Cuatro, S.A', 'B61768511'): Decimal('28800000.00'),
    ('BOE-B-2025-2696', '4', 'Servicios Fabricados Cuatro, S.A', 'A60622743'): Decimal('28800000.00'),
    ('BOE-B-2025-2696', '4', 'Suministros Fabricados Cuatro, S.A', 'A79380465'): Decimal('28800000.00'),
    ('BOE-B-2025-2696', '4', 'Tecnologías Fabricados Cuatro, S.A', 'B50629187'): Decimal('28800000.00'),
    ('BOE-B-2025-2696', '5', 'Construcciones Fabricados Cuatro, S.A', 'A47329180'): Decimal('9600000.00'),
    ('BOE-B-2025-2696', '5', 'Consultoría Fabricados Cuatro, S.A', 'A79842654'): Decimal('9600000.00'),
    ('BOE-B-2025-2696', '5', 'Ingeniería Fabricados Cuatro, S.A', 'B85432805'): Decimal('9600000.00'),
    ('BOE-B-2025-2696', '5', 'Instalaciones Fabricados Tres, S.A', 'B46066361'): Decimal('9600000.00'),
    ('BOE-B-2025-2696', '5', 'Montajes Fabricados Cuatro, S.A', 'B61768511'): Decimal('9600000.00'),
    ('BOE-B-2025-2696', '5', 'Suministros Fabricados Cuatro, S.A', 'A79380465'): Decimal('9600000.00'),
    ('BOE-B-2025-8960', None, 'Suministros Fabricados Uno, S.A', 'B29955853'): Decimal('4526.60'),
    ('BOE-B-2025-8961', None, 'Servicios Fabricados Uno, S.A', 'U10775377'): Decimal('937827.44'),
    ('BOE-B-2025-8962', None, 'Construcciones Fabricados Uno, S.A', 'B81480352'): Decimal('537040.00'),
    ('BOE-B-2025-8963', None, 'Tecnologías Fabricados Uno, S.A', 'A11749538'): Decimal('30000.00'),
    ('BOE-B-2025-8964', None, 'Consultoría Fabricados Uno, S.A', 'A08435356'): Decimal('97914.21'),
    ('BOE-B-2025-8965', None, 'Ingeniería Fabricados Uno, S.A', 'A08635500'): Decimal('54950.00'),
    ('BOE-B-2025-8968', None, 'Montajes Fabricados Uno, S.A', 'B64510373'): Decimal('1070281.88'),
    ('BOE-B-2025-8969', None, 'Logística Fabricados Uno, S.A', 'B60768512'): Decimal('15520.00'),
    ('BOE-B-2025-8970', None, 'Mantenimientos Fabricados Uno, S.A', 'B44907095'): Decimal('8515.70'),
    ('BOE-B-2025-8971', None, 'Instalaciones Fabricados Uno, S.A', 'B65794737'): Decimal('8500.00'),
    ('BOE-B-2025-8972', None, 'Suministros Fabricados Dos, S.A', 'B80067408'): Decimal('96000.00'),
    ('BOE-B-2025-8974', None, 'Servicios Fabricados Dos, S.A', 'B08095390'): Decimal('62779.37'),
    ('BOE-B-2025-8975', None, 'Construcciones Fabricados Dos, S.A', 'V48083521'): Decimal('83637.45'),
    ('BOE-B-2025-8976', None, 'Tecnologías Fabricados Dos, S.A', 'B41117078'): Decimal('16955.00'),
    ('BOE-B-2025-8978', None, 'Consultoría Fabricados Dos, S.A', 'B79121612'): Decimal('23340.00'),
    ('BOE-B-2025-8981', None, 'Ingeniería Fabricados Dos, S.A', 'U75839142'): Decimal('269793.95'),
    ('BOE-B-2025-8982', None, 'Montajes Fabricados Dos, S.A', 'B33302696'): Decimal('1008425.00'),
    ('BOE-B-2025-8983', '001', 'Logística Fabricados Dos, S.A', 'B80481591'): Decimal('673015.00'),
    ('BOE-B-2025-8986', '1', 'Mantenimientos Fabricados Dos, S.A', '****6603*'): Decimal('222401.01'),
    ('BOE-B-2025-8986', '2', 'Mantenimientos Fabricados Dos, S.A', '****6603*'): Decimal('201343.23'),
    ('BOE-B-2025-8987', None, 'Instalaciones Fabricados Dos, S.A', 'B87140331'): Decimal('73052.60'),
    ('BOE-B-2025-8988', None, 'Suministros Fabricados Tres, S.A', 'B70598255'): Decimal('116620.00'),
    ('BOE-B-2025-8989', None, 'Mantenimientos Fabricados Dos, S.A', '****6603*'): Decimal('171510.00'),
    ('BOE-B-2025-8990', None, 'Servicios Fabricados Tres, S.A', 'A28472819'): Decimal('70000.00'),
    ('BOE-B-2025-8992', None, 'Construcciones Fabricados Tres, S.A', 'A28002335'): Decimal('364251.21'),
    ('BOE-B-2025-8993', None, 'Tecnologías Fabricados Tres, S.A', 'A48252613'): Decimal('322000.00'),
    ('BOE-B-2025-8994', None, 'Consultoría Fabricados Tres, S.A', '****1945*'): Decimal('1288142.90'),
    ('BOE-B-2025-8995', None, 'Ingeniería Fabricados Tres, S.A', 'A29626009'): Decimal('116188.60'),
    ('BOE-B-2025-8999', None, 'Montajes Fabricados Tres, S.A', 'B02920395'): Decimal('219345.00'),
    ('BOE-B-2025-9001', None, 'Logística Fabricados Tres, S.A', 'B91251082'): Decimal('627792.00'),
}

#: Lo que `anuncios_l1/6` da de `BOE-B-2025-385`, la fixtura que llegó con S9d
#: (2026-10-01), en el orden en que lo devuelve. Aparte de `ANTES_DE_S9C`
#: porque no es lo que `/4` daba: `/4` y `/5` ponían al segundo adjudicatario
#: en el lote `"2"`. Las dos en el lote `"1"` es lo que S9d dice (diseño
#: §2.1): un contrato sin lotes con dos adjudicatarios.
DESDE_S9D: dict[Clave, Decimal] = {
    ('BOE-B-2025-385', '1', 'Servicios Fabricados Cinco, S.A', 'A81608077'): Decimal('2017174.00'),
    ('BOE-B-2025-385', '1', 'Suministros Fabricados Cinco, S.A', 'B78891421'): Decimal('2017174.00'),
}

#: Las claves fijadas de todas las fixturas: las de antes de S9c y las de S9d.
CLAVES_FIJADAS = {**ANTES_DE_S9C, **DESDE_S9D}


def _en_el_orden_de_los_ficheros(claves: dict, documentos: list[str]) -> list[tuple]:
    """Las claves de `claves`, con los anuncios en el orden de `documentos` y,
    dentro de cada anuncio, en el suyo. Un anuncio que no esté en `documentos`
    va al final, para que la comparación lo cante."""
    orden = {d: i for i, d in enumerate(documentos)}
    return sorted(claves, key=lambda k: orden.get(k[0], len(orden)))


class TestCadaAdjudicatarioLlevaElImporteDeSuContrato:
    """S9c, diseño §2.2 (DS9c-6). En un acuerdo marco un lote tiene varios
    contratos numerados («Contrato 01/2025»…), uno por adjudicatario, y el BOE
    publica un «Valor de la oferta seleccionada» por contrato. El grupo del
    adjudicatario (`12.L.C.f`) y el del valor (`13.L.C.f`) se casan por los
    segmentos entre la raíz y el campo (`L.C`): la raíz no se compara (12 contra
    13, y cambia entre plantillas), ni el orden, ni el texto «Contrato NN»."""

    def test_2696_da_35_contratos_y_el_lote_1_siete_a_su_techo(self):
        # 2696: 5 lotes, 35 contratos; el BOE imprime el mismo techo en cada
        # contrato del lote 1 (91.200.000,00 euros, siete veces).
        salida = parsear(_anuncio("BOE-B-2025-2696"), "BOE-B-2025-2696")
        assert isinstance(salida, list), salida
        assert len(salida) == 35
        lote_1 = [c.importe_adjudicacion for c in salida if c.lote == "1"]
        assert lote_1 == [Decimal("91200000.00")] * 7
        assert Counter(c.lote for c in salida) == {"1": 7, "2": 6, "3": 8, "4": 8, "5": 6}

    def test_1075_cada_contrato_del_lote_1_lleva_el_suyo(self):
        # 1075, lote 1: `12.1.1` (B20912408) casa con `13.1.1` (26.174.725,00) y
        # `12.1.2` (A80473424) con `13.1.2` (26.255.000,00). El parser de antes
        # daba a los dos el último. Se comprueba por NIF y no por nombre: los
        # nombres de la fixtura están fabricados (D7-7).
        salida = parsear(_anuncio("BOE-B-2025-1075"), "BOE-B-2025-1075")
        assert isinstance(salida, list), salida
        assert {(c.lote, c.nif_adjudicatario): c.importe_adjudicacion for c in salida} == {
            ("1", "B20912408"): Decimal("26174725.00"),
            ("1", "A80473424"): Decimal("26255000.00"),
            ("2", None): Decimal("12222000.00"),
        }

    def test_el_orden_del_texto_no_decide(self):
        # Los dos contratos del bloque de valores, en orden inverso y con su
        # número intacto: cada adjudicatario sigue llevando el suyo.
        texto = _anuncio("BOE-B-2025-1075")
        bloques = list(re.finditer(
            r"<dt>13\.1\.\d\) Contrato[^<]*</dt>\s*<dd>\s*<dl>.*?</dl>\s*</dd>",
            texto, re.DOTALL,
        ))
        assert len(bloques) == 2
        primero, segundo = bloques
        invertido = (
            texto[: primero.start()] + segundo.group(0)
            + texto[primero.end() : segundo.start()] + primero.group(0)
            + texto[segundo.end() :]
        )
        assert invertido != texto
        salida = parsear(invertido, "BOE-B-2025-1075")
        assert {c.nif_adjudicatario: c.importe_adjudicacion for c in salida if c.lote == "1"} == {
            "B20912408": Decimal("26174725.00"),
            "A80473424": Decimal("26255000.00"),
        }

    def test_un_contrato_sin_valor_entre_contratos_con_valor_se_cuarentena(self):
        # Hay valores por contrato en el lote 1 y el del segundo contrato no
        # trae «seleccionada»: no se le da el del otro contrato ni el del lote.
        texto = _anuncio("BOE-B-2025-1075")
        viejo = "13.1.2.1) Valor de la oferta seleccionada"
        assert texto.count(viejo) == 1
        salida = parsear(texto.replace(viejo, "13.1.2.1) Valor de la oferta"), "BOE-B-2025-1075")
        assert isinstance(salida, ContratoEnCuarentena), salida
        assert salida.invariante == "sin_importe"
        assert salida.parcial["importes_sin_adjudicatario"] == 0

    def test_con_valores_por_contrato_el_del_lote_no_tapa_el_que_falta(self):
        # El caso de arriba con, además, un valor a nivel de lote (`13.1.9)`,
        # índice de campo): el lote trae valores por contrato, así que el
        # contrato que no trae el suyo no hereda el del lote.
        texto = _anuncio("BOE-B-2025-1075")
        viejo = "13.1.2.1) Valor de la oferta seleccionada"
        texto = texto.replace(viejo, "13.1.2.1) Valor de la oferta")
        ancla = "<dt>13.1.1) Contrato"
        assert texto.count(ancla) == 1
        texto = texto.replace(
            ancla,
            "<dt>13.1.9) Valor de la oferta seleccionada: </dt><dd>1,00 euros.</dd>" + ancla,
        )
        salida = parsear(texto, "BOE-B-2025-1075")
        assert isinstance(salida, ContratoEnCuarentena), salida
        assert salida.invariante == "sin_importe"

    def test_un_valor_cuyo_contrato_no_tiene_adjudicatario_va_al_parcial(self):
        # El valor del segundo contrato renumerado a un tercero que no existe:
        # el contrato 2 se queda sin valor (cuarentena) y el valor del 3 no
        # casa con nadie. Por orden, el 3 le habría tocado al 2.
        texto = _anuncio("BOE-B-2025-1075")
        renumerado = re.sub(r"<dt>13\.1\.2\.", "<dt>13.1.3.", texto)
        assert renumerado.count("<dt>13.1.3.") == 3
        salida = parsear(renumerado, "BOE-B-2025-1075")
        assert isinstance(salida, ContratoEnCuarentena), salida
        assert salida.invariante == "sin_importe"
        # Un recuento, nunca el valor: `parcial` no lleva cifras de la puja
        # (decisión 16, `test_contratos_esquema.py`).
        assert salida.parcial["importes_sin_adjudicatario"] == 1
        assert all(isinstance(v, int) for v in salida.parcial.values())

    def test_un_lote_con_solo_valor_de_lote_lo_da_a_cada_adjudicatario(self):
        # El lote 1 de 1075 con un único valor a nivel de lote (`13.1.1)` es
        # índice de campo, como en el lote 2): los dos contratos lo llevan,
        # que es lo que el parser hacía antes de S9c.
        texto = _anuncio("BOE-B-2025-1075")
        lote_1 = re.search(
            r"(<dt>13\.1\) Lote 1: </dt>\s*<dd>\s*<dl>).*?(</dl>\s*</dd>\s*<dt>13\.2\))",
            texto, re.DOTALL,
        )
        assert lote_1 is not None
        de_lote = (
            texto[: lote_1.end(1)]
            + "<dt>13.1.1) Valor de la oferta seleccionada: </dt><dd>30.000.000,00 euros.</dd>"
            + texto[lote_1.start(2) :]
        )
        salida = parsear(de_lote, "BOE-B-2025-1075")
        assert isinstance(salida, list), salida
        assert {(c.lote, c.nif_adjudicatario): c.importe_adjudicacion for c in salida} == {
            ("1", "B20912408"): Decimal("30000000.00"),
            ("1", "A80473424"): Decimal("30000000.00"),
            ("2", None): Decimal("12222000.00"),
        }

    def test_la_clave_de_cada_contrato_no_cambia(self):
        # Para cada fixtura, las mismas claves y en el mismo orden que antes.
        ahora = []
        for identificador, texto in _todas():
            try:
                salida = parsear(texto, identificador)
            except NoEsUnaFormalizacion:
                continue
            assert isinstance(salida, list), (identificador, salida)
            ahora += [
                (c.documento_id, c.lote, c.adjudicatario_raw, c.nif_adjudicatario)
                for c in salida
            ]
        documentos = list(dict.fromkeys(k[0] for k in ahora))
        assert ahora == _en_el_orden_de_los_ficheros(CLAVES_FIJADAS, documentos)

    def test_el_importe_solo_cambia_en_el_lote_1_de_1075(self):
        ahora = {}
        for identificador, texto in _todas():
            try:
                salida = parsear(texto, identificador)
            except NoEsUnaFormalizacion:
                continue
            for c in salida:
                clave = (c.documento_id, c.lote, c.adjudicatario_raw, c.nif_adjudicatario)
                ahora[clave] = c.importe_adjudicacion
        cambiados = {k: (CLAVES_FIJADAS[k], v) for k, v in ahora.items() if CLAVES_FIJADAS[k] != v}
        assert {(k[0], k[1], k[3]): par for k, par in cambiados.items()} == {
            ("BOE-B-2025-1075", "1", "B20912408"): (
                Decimal("26255000.00"), Decimal("26174725.00"),
            ),
        }


#: El acuerdo marco de S9d: un contrato (`esDONES/2024/0001`) sin lotes y con
#: dos adjudicatarios, cada uno en su entrada `12.N` con la cabecera
#: `Contrato esDONES/2024/0001:`, y el mismo valor impreso en `13.1` y `13.2`.
CONTRATO_COMPARTIDO = "BOE-B-2025-385"


def _con_otro_contrato_en_la_segunda_entrada(texto: str) -> str:
    """385 con la segunda entrada nombrando otro contrato (`esDONES/2024/0002`)
    en el bloque de adjudicatarios **y** en el de valores; los importes, sin
    tocar (los dos 2.017.174,00).

    Por qué los importes se quedan iguales: así el único dato que separa las
    dos entradas es el identificador del contrato, y una regla que agrupara
    por importe las fundiría."""
    viejo = "Contrato esDONES/2024/0001: "
    for raiz in ("12", "13"):
        cabecera = f"<dt>{raiz}.2) {viejo}</dt>"
        assert texto.count(cabecera) == 1, cabecera
        texto = texto.replace(cabecera, f"<dt>{raiz}.2) Contrato esDONES/2024/0002: </dt>")
    return texto


class TestLosAdjudicatariosDeUnMismoContratoSinLotesCompartenLote:
    """S9d, diseño §2.1. Cuando las cabeceras de segundo nivel del bloque de
    adjudicatarios son `Contrato <id>` (no `Lote`), las entradas que nombran el
    mismo `<id>` son un contrato: todas llevan como `lote` el `N` más bajo de
    las que lo nombran. Un `<id>` vacío no agrupa: esa entrada conserva su
    `N`. El importe se sigue casando por entrada, con sus propios segmentos
    (`N.f` con `N.f`), nunca con el lote agrupado.

    Medido sobre las 1.238 formalizaciones de enero y febrero de 2025: 4
    anuncios sin lotes con cabeceras `Contrato`, y 385 es el único donde dos
    entradas nombran el mismo; se contaba dos veces (diseño §1). Los
    adjudicatarios se comprueban por NIF: los nombres están fabricados (D7-7).
    """

    def test_385_da_dos_contratos_en_el_lote_1_cada_uno_con_su_importe(self):
        salida = parsear(_anuncio(CONTRATO_COMPARTIDO), CONTRATO_COMPARTIDO)
        assert isinstance(salida, list), salida
        assert sorted((c.nif_adjudicatario, c.lote, c.importe_adjudicacion) for c in salida) == [
            ("A81608077", "1", Decimal("2017174.00")),
            ("B78891421", "1", Decimal("2017174.00")),
        ]

    def test_con_contratos_distintos_cada_uno_conserva_su_lote(self):
        # El mismo anuncio con la segunda entrada nombrando otro contrato: son
        # dos adjudicaciones, como en -11, -417 y -589, y quedan en los lotes
        # `1` y `2`, como antes de S9d.
        salida = parsear(
            _con_otro_contrato_en_la_segunda_entrada(_anuncio(CONTRATO_COMPARTIDO)),
            CONTRATO_COMPARTIDO,
        )
        assert isinstance(salida, list), salida
        assert sorted((c.nif_adjudicatario, c.lote, c.importe_adjudicacion) for c in salida) == [
            ("A81608077", "2", Decimal("2017174.00")),
            ("B78891421", "1", Decimal("2017174.00")),
        ]

    def test_un_contrato_sin_identificador_no_agrupa(self):
        # 385 con las dos cabeceras en blanco (`Contrato :`) en los dos
        # bloques: sin identificador no se sabe si es el mismo contrato, así
        # que cada entrada conserva su lote, como antes de S9d.
        texto = _anuncio(CONTRATO_COMPARTIDO)
        viejo = "Contrato esDONES/2024/0001: "
        # Dos cabeceras en cada bloque, 10 a 13; la que decide es la del 12.
        assert texto.count(viejo) == 8
        salida = parsear(texto.replace(viejo, "Contrato : "), CONTRATO_COMPARTIDO)
        assert isinstance(salida, list), salida
        assert sorted((c.nif_adjudicatario, c.lote, c.importe_adjudicacion) for c in salida) == [
            ("A81608077", "2", Decimal("2017174.00")),
            ("B78891421", "1", Decimal("2017174.00")),
        ]

    def test_con_claves_mas_hondas_cada_uno_conserva_su_valor(self):
        # 385 con los campos de cada entrada un nivel más abajo (`12.N.1.f`) y
        # los valores donde estaban (`13.N.f`), el de la primera a 1,00 euros.
        # Las dos entradas comparten lote, pero el valor de cada una es el de
        # su propio segmento (`N`), no el del lote agrupado: con el lote
        # agrupado, la segunda se llevaría el 1,00 de la primera.
        texto = _anuncio(CONTRATO_COMPARTIDO)
        hondo, cambios = re.subn(r"<dt>12\.(\d)\.(\d+)\)", r"<dt>12.\1.1.\2)", texto)
        assert cambios == 13   # 7 campos de la primera entrada + 6 de la segunda
        valor = "<dt>13.1.1) Valor de la oferta seleccionada: </dt>\n              <dd>2.017.174,00 euros.</dd>"
        assert hondo.count(valor) == 1
        hondo = hondo.replace(valor, valor.replace("2.017.174,00", "1,00"))
        salida = parsear(hondo, CONTRATO_COMPARTIDO)
        assert isinstance(salida, list), salida
        assert sorted((c.nif_adjudicatario, c.lote, c.importe_adjudicacion) for c in salida) == [
            ("A81608077", "1", Decimal("2017174.00")),
            ("B78891421", "1", Decimal("1.00")),
        ]

    def test_con_cabeceras_mezcladas_no_se_agrupa_nada(self):
        # 385 con una tercera entrada, copia de la segunda, bajo `12.3) Lote 3`
        # y con su valor en `13.3`: dos cabeceras `Contrato` con el mismo id y
        # una `Lote`. Ningún anuncio medido las mezcla (diseño §1), y sin saber
        # qué es `N` no se agrupa: cada entrada conserva su lote.
        texto = _anuncio(CONTRATO_COMPARTIDO)
        for raiz, sangria in (("12", "          "), ("13", "          ")):
            segunda = re.search(
                rf"<dt>{raiz}\.2\) Contrato[^<]*</dt>\s*<dd>\s*<dl>.*?</dl>\s*</dd>",
                texto, re.DOTALL,
            )
            assert segunda is not None, raiz
            tercera = re.sub(rf"<dt>{raiz}\.2", f"<dt>{raiz}.3", segunda.group(0))
            tercera = re.sub(r"Contrato esDONES/2024/0001: ", "Lote 3: ", tercera, count=1)
            texto = texto[: segunda.end()] + "\n" + sangria + tercera + texto[segunda.end() :]
        # Otro NIF para la segunda, para que la copia sea otro adjudicatario.
        texto = texto.replace("<dd>A81608077.</dd>", "<dd>B00000000.</dd>", 1)
        salida = parsear(texto, CONTRATO_COMPARTIDO)
        assert isinstance(salida, list), salida
        assert sorted((c.lote, c.nif_adjudicatario) for c in salida) == [
            ("1", "B78891421"), ("2", "B00000000"), ("3", "A81608077"),
        ]

    def test_el_lote_es_el_n_mas_bajo_y_no_el_orden_del_texto(self):
        # Las dos entradas del bloque de adjudicatarios en orden inverso, con su
        # número intacto: el lote sigue siendo el `1` de la entrada `12.1`,
        # aunque ahora vaya segunda en el texto.
        texto = _anuncio(CONTRATO_COMPARTIDO)
        entradas = list(re.finditer(
            r"<dt>12\.\d\) Contrato[^<]*</dt>\s*<dd>\s*<dl>.*?</dl>\s*</dd>",
            texto, re.DOTALL,
        ))
        assert len(entradas) == 2
        primera, segunda = entradas
        invertido = (
            texto[: primera.start()] + segunda.group(0)
            + texto[primera.end() : segunda.start()] + primera.group(0)
            + texto[segunda.end() :]
        )
        assert invertido != texto
        salida = parsear(invertido, CONTRATO_COMPARTIDO)
        assert isinstance(salida, list), salida
        assert {c.lote for c in salida} == {"1"}

    def test_con_cabeceras_de_lote_manda_la_clave_y_no_el_texto(self):
        # 1075 con su segundo lote rotulado `Lote 1` en el bloque de
        # adjudicatarios: con cabeceras `Lote` el lote es el segmento del
        # medio de la clave, nunca el texto de la cabecera, y nada se agrupa.
        texto = _anuncio("BOE-B-2025-1075")
        cabecera = "<dt>12.2) Lote 2: </dt>"
        assert texto.count(cabecera) == 1
        salida = parsear(texto.replace(cabecera, "<dt>12.2) Lote 1: </dt>"), "BOE-B-2025-1075")
        assert isinstance(salida, list), salida
        assert {(c.lote, c.nif_adjudicatario): c.importe_adjudicacion for c in salida} == {
            ("1", "B20912408"): Decimal("26174725.00"),
            ("1", "A80473424"): Decimal("26255000.00"),
            ("2", None): Decimal("12222000.00"),
        }


def _plantilla_b(texto: str) -> str:
    """El anuncio con el bloque de adjudicatarios en la raíz `5` y el de
    valores en la `6`, como la plantilla B; el resto, igual.

    Se renumera cada `<dt>12.` y `<dt>13.`, y se comprueba antes que sólo los
    hay en esos dos bloques."""
    for raiz, nueva, etiqueta in (
        ("12", "5", "Adjudicatarios"), ("13", "6", "Valor de las ofertas"),
    ):
        assert re.search(rf"<dt>{raiz}\. {etiqueta}", texto), etiqueta
        assert len(re.findall(rf"<dt>{raiz}\. ", texto)) == 1, raiz
        texto = texto.replace(f"<dt>{raiz}.", f"<dt>{nueva}.")
    return texto


class TestLoQueS9cDejoSinProbar:
    """Las pruebas que la revisión final de S9c dejó fuera y el dueño pidió
    (diseño S9d §2.3)."""

    def test_un_adjudicatario_a_nivel_de_lote_entre_valores_por_contrato_se_cuarentena(self):
        # 1075, lote 1: el adjudicatario pasa a colgar del lote (`12.1.f`) y el
        # bloque de valores sigue trayendo sólo valores por contrato
        # (`13.1.1.f`, `13.1.2.f`). No hay valor del lote ni de un contrato
        # suyo: darle uno de los dos sería inventarlo.
        texto = _anuncio("BOE-B-2025-1075")
        lote_1 = re.search(
            r"(<dt>12\.1\) Lote 1: </dt>\s*<dd>\s*<dl>).*?(</dl>\s*</dd>\s*<dt>12\.2\))",
            texto, re.DOTALL,
        )
        assert lote_1 is not None
        de_lote = (
            texto[: lote_1.end(1)]
            + "<dt>12.1.1) Nombre: </dt><dd>Logística Fabricados Cuatro, S.A.</dd>"
            + "<dt>12.1.2) Número de identificación fiscal: </dt><dd>B20912408.</dd>"
            + texto[lote_1.start(2) :]
        )
        assert "<dt>13.1.1.1) Valor de la oferta seleccionada" in de_lote
        salida = parsear(de_lote, "BOE-B-2025-1075")
        assert isinstance(salida, ContratoEnCuarentena), salida
        assert salida.invariante == "sin_importe"
        # El grupo del adjudicatario es el del lote (`12.1`), no uno de sus
        # contratos: por eso no casa con ningún valor.
        assert "contrato '12.1'" in salida.detalle

    @pytest.mark.parametrize("identificador", ["BOE-B-2025-1075", CONTRATO_COMPARTIDO])
    def test_la_plantilla_b_da_los_mismos_contratos(self, identificador):
        # Raíces `5` y `6` en vez de `12` y `13`: `_segmentos` quita la raíz,
        # así que los grupos casan igual. 1075 lleva valores por contrato
        # dentro de un lote (`L.C`); 385, cabeceras `Contrato` sin lotes.
        original = parsear(_anuncio(identificador), identificador)
        assert isinstance(original, list), original
        salida = parsear(_plantilla_b(_anuncio(identificador)), identificador)
        assert salida == original


#: El `<materias_cpv>` de BOE-B-2025-8960, tal cual: una línea.
CPV_8960 = "90000000 Servicios de alcantarillado, basura, limpieza y medio ambiente"


def _con_cpv(texto: str, cpv: str) -> str:
    """El anuncio con otro `<materias_cpv>` (o ninguno si `cpv` es `""` y se
    quiere el elemento vacío). Se comprueba antes que hay uno solo."""
    elemento = re.search(r"<materias_cpv>[^<]*</materias_cpv>", texto)
    assert elemento is not None and texto.count("<materias_cpv>") == 1
    return texto[: elemento.start()] + cpv + texto[elemento.end() :]


class TestElCpvSaleDeMateriasCpv:
    """A2 (diseño A2+A3, DA2-1 y DA2-2). El CPV es el de
    `<analisis>/<materias_cpv>`, una línea `NNNNNNNN etiqueta` por código.
    Se guardan el texto tal cual y el código de cada línea, en su orden; una
    lista a medias no pasa nunca por la entera.

    Medido en la fixtura el 2026-10-16: las 32 formalizaciones traen el
    elemento; 30 con una línea y 2 con dos (385 y 8983); ninguna línea sin
    sus ocho cifras y su espacio."""

    def test_una_linea_da_un_codigo_y_el_texto_tal_cual(self):
        (contrato,) = parsear(_anuncio("BOE-B-2025-8960"), "BOE-B-2025-8960")
        assert contrato.cpv_codigos == ("90000000",)
        assert contrato.cpv_raw == CPV_8960

    def test_varias_lineas_dan_sus_codigos_en_orden_y_en_cada_fila(self):
        # 385: dos líneas y dos adjudicatarios; el CPV es del anuncio y se
        # repite en las dos filas (DA2-3).
        salida = parsear(_anuncio(CONTRATO_COMPARTIDO), CONTRATO_COMPARTIDO)
        assert [c.cpv_codigos for c in salida] == [("48000000", "72000000")] * 2
        assert {c.cpv_raw for c in salida} == {
            "48000000 Paquetes de software y sistemas de información\n"
            "72000000 Servicios TI: consultoría, desarrollo de software, "
            "Internet y apoyo"
        }

    def test_un_codigo_repetido_se_conserva(self):
        texto = _con_cpv(
            _anuncio("BOE-B-2025-8960"),
            f"<materias_cpv>{CPV_8960}\n45000000 Obras\n{CPV_8960}</materias_cpv>",
        )
        (contrato,) = parsear(texto, "BOE-B-2025-8960")
        assert contrato.cpv_codigos == ("90000000", "45000000", "90000000")

    def test_sin_el_elemento_los_dos_son_none_y_no_es_una_cuarentena(self):
        salida = parsear(_con_cpv(_anuncio("BOE-B-2025-8960"), ""), "BOE-B-2025-8960")
        assert isinstance(salida, list), salida
        assert [(c.cpv_codigos, c.cpv_raw) for c in salida] == [(None, None)]

    @pytest.mark.parametrize(
        "vacio",
        ["<materias_cpv/>", "<materias_cpv></materias_cpv>", "<materias_cpv>  \n  </materias_cpv>"],
    )
    def test_un_elemento_vacio_es_none_y_nunca_la_cadena_vacia(self, vacio):
        # `0034` rechaza `''` y la lista vacía. Sólo blancos también es vacío
        # (DA2-2, revisión de la unidad): no hay nada publicado que guardar.
        salida = parsear(_con_cpv(_anuncio("BOE-B-2025-8960"), vacio), "BOE-B-2025-8960")
        assert isinstance(salida, list), salida
        assert [(c.cpv_codigos, c.cpv_raw) for c in salida] == [(None, None)]

    @pytest.mark.parametrize(
        "linea",
        [
            "Trabajos de construcción",
            "4500000 Siete cifras",
            "45000000",
            " 45000000 Con blanco",
            # Cifras arábigo-índicas: `\d` las admite y `[0-9]` no.
            "\u0664\u0665\u0660\u0660\u0660\u0660\u0660\u0660 Otras cifras",
        ],
    )
    def test_una_linea_ilegible_deja_los_codigos_a_none_y_el_texto(self, linea):
        cpv = f"{CPV_8960}\n{linea}"
        texto = _con_cpv(_anuncio("BOE-B-2025-8960"), f"<materias_cpv>{cpv}</materias_cpv>")
        (contrato,) = parsear(texto, "BOE-B-2025-8960")
        assert contrato.cpv_codigos is None
        assert contrato.cpv_raw == cpv

    def test_una_linea_en_blanco_no_es_una_linea_ilegible(self):
        cpv = f"{CPV_8960}\n\n45000000 Trabajos de construcción\n"
        texto = _con_cpv(_anuncio("BOE-B-2025-8960"), f"<materias_cpv>{cpv}</materias_cpv>")
        (contrato,) = parsear(texto, "BOE-B-2025-8960")
        assert contrato.cpv_codigos == ("90000000", "45000000")
        assert contrato.cpv_raw == cpv

    def test_un_hijo_dentro_del_elemento_no_corta_la_lista(self):
        # Medido: ningún `<materias_cpv>` trae hijos (1.764 de 1.764). Si uno
        # los trajera, `.text` se quedaría con lo de antes del primero y una
        # lista a medias pasaría por la entera; se lee el texto entero.
        texto = _con_cpv(
            _anuncio("BOE-B-2025-8960"),
            "<materias_cpv>90000000 A<b>x</b>\n45000000 B</materias_cpv>",
        )
        (contrato,) = parsear(texto, "BOE-B-2025-8960")
        assert contrato.cpv_codigos == ("90000000", "45000000")
        assert contrato.cpv_raw == "90000000 Ax\n45000000 B"

    def test_se_lee_del_bloque_analisis_y_de_ningun_otro_sitio(self):
        texto = (
            _anuncio("BOE-B-2025-8960")
            .replace("<analisis>", "<otro>")
            .replace("</analisis>", "</otro>")
        )
        (contrato,) = parsear(texto, "BOE-B-2025-8960")
        assert (contrato.cpv_codigos, contrato.cpv_raw) == (None, None)

    def test_la_fixtura_entera(self):
        # 70 filas: 67 con un código y las 3 de 385 y 8983 con dos.
        por_numero = Counter()
        for identificador, texto in _todas():
            try:
                salida = parsear(texto, identificador)
            except NoEsUnaFormalizacion:
                continue
            for c in salida:
                assert c.cpv_codigos is not None, identificador
                por_numero[len(c.cpv_codigos)] += 1
        assert por_numero == {1: 67, 2: 3}


#: La frase con la que el BOE marca a un adjudicatario PYME, como la publica.
FRASE_PYME_PUBLICADA = "<dd>El adjudicatario es una PYME.</dd>"


class TestEsPymeSaleDeLaFraseDelAdjudicatario:
    """A3 (diseño A2+A3, DA3-1). `es_pyme` nunca es un campo con etiqueta:
    es un par sin etiqueta dentro del grupo del adjudicatario
    (`<dt>12.1.13) </dt><dd>El adjudicatario es una PYME.</dd>`). `True`
    si el grupo de ESE adjudicatario la imprime; `None` si no, que quiere
    decir «el anuncio no lo dice». Nunca `False`: la fuente no imprime un no
    (decisión del dueño, 2026-10-16).

    Medido en la fixtura el 2026-10-16: 20 frases en 19 de las 32
    formalizaciones (8986 la imprime en sus dos lotes); las tres de plantilla
    B (raíz `5`: 8963, 8987, 8988) la traen."""

    def test_en_un_anuncio_por_lotes_solo_la_lleva_su_adjudicatario(self):
        # 1075: el lote 1 tiene dos contratos y la frase sólo en el grupo del
        # primero (`12.1.1.13`); el lote 2 no la trae.
        salida = parsear(_anuncio("BOE-B-2025-1075"), "BOE-B-2025-1075")
        assert {(c.lote, c.nif_adjudicatario): c.es_pyme for c in salida} == {
            ("1", "B20912408"): True,
            ("1", "A80473424"): None,
            ("2", None): None,
        }

    def test_en_un_contrato_sin_lotes_solo_la_lleva_su_adjudicatario(self):
        # 385: dos adjudicatarios del mismo contrato, que comparten lote (S9d);
        # la frase está en el grupo `12.1`, el de B78891421.
        salida = parsear(_anuncio(CONTRATO_COMPARTIDO), CONTRATO_COMPARTIDO)
        assert {c.nif_adjudicatario: c.es_pyme for c in salida} == {
            "B78891421": True,
            "A81608077": None,
        }

    @pytest.mark.parametrize(
        "identificador", ["BOE-B-2025-8963", "BOE-B-2025-8987", "BOE-B-2025-8988"]
    )
    def test_la_plantilla_b_tambien_la_trae(self, identificador):
        texto = _anuncio(identificador)
        assert "<dt>5.13) </dt>" in texto and texto.count(FRASE_PYME_PUBLICADA) == 1
        (contrato,) = parsear(texto, identificador)
        assert contrato.es_pyme is True

    def test_sin_la_frase_es_none_y_nunca_false(self):
        texto = _anuncio("BOE-B-2025-8961")
        assert "PYME" not in texto.replace("PYMEs", "")
        (contrato,) = parsear(texto, "BOE-B-2025-8961")
        assert contrato.es_pyme is None

    def test_otro_par_sin_etiqueta_no_es_la_frase(self):
        # Ni siquiera una negación: la fuente no la publica, y si la
        # publicara no sería esta frase. `None`, no `False`.
        texto = _anuncio("BOE-B-2025-8960")
        assert texto.count(FRASE_PYME_PUBLICADA) == 1
        (contrato,) = parsear(
            texto.replace(FRASE_PYME_PUBLICADA, "<dd>El adjudicatario no es una PYME.</dd>"),
            "BOE-B-2025-8960",
        )
        assert contrato.es_pyme is None

    def test_la_frase_antes_del_nombre_tambien_cuenta(self):
        # Toda la fixtura la imprime después del `Nombre`, y el orden no se
        # midió en 5433: la frase marca el grupo, esté donde esté dentro de él.
        texto = _anuncio("BOE-B-2025-8960")
        par = re.search(r"<dt>12\.13\) </dt>\s*" + re.escape(FRASE_PYME_PUBLICADA), texto)
        assert par is not None and texto.count("<dt>12.1) Nombre: </dt>") == 1
        sin_frase = texto[: par.start()] + texto[par.end() :]
        antes = sin_frase.replace(
            "<dt>12.1) Nombre: </dt>", par.group(0) + "<dt>12.1) Nombre: </dt>"
        )
        assert antes.index(FRASE_PYME_PUBLICADA) < antes.index("<dt>12.1) Nombre: </dt>")
        (contrato,) = parsear(antes, "BOE-B-2025-8960")
        assert contrato.es_pyme is True

    def test_la_frase_en_un_par_con_etiqueta_no_es_la_marca(self):
        # La marca es un par SIN etiqueta; con una, es el valor de otro campo.
        texto = _anuncio("BOE-B-2025-8960")
        assert texto.count("<dt>12.13) </dt>") == 1
        (contrato,) = parsear(
            texto.replace("<dt>12.13) </dt>", "<dt>12.13) Observaciones: </dt>"),
            "BOE-B-2025-8960",
        )
        assert contrato.es_pyme is None

    def test_la_frase_fuera_del_bloque_de_adjudicatarios_no_cuenta(self):
        # La misma frase en el bloque del comprador (`1.`) no es del
        # adjudicatario: se mueve allí y el adjudicatario se queda sin ella.
        texto = _anuncio("BOE-B-2025-8960")
        par = re.search(r"<dt>12\.13\) </dt>\s*" + re.escape(FRASE_PYME_PUBLICADA), texto)
        assert par is not None
        sin_frase = texto[: par.start()] + texto[par.end() :]
        movida = sin_frase.replace(
            "<dt>1. Poder adjudicador: </dt>\n      <dd>\n        <dl>",
            "<dt>1. Poder adjudicador: </dt>\n      <dd>\n        <dl>"
            f"<dt>1.13) </dt>{FRASE_PYME_PUBLICADA}",
        )
        assert movida.count(FRASE_PYME_PUBLICADA) == 1
        (contrato,) = parsear(movida, "BOE-B-2025-8960")
        assert contrato.es_pyme is None

    def test_la_fixtura_entera(self):
        # Una fila marcada por cada frase, contada FUERA del parser, por regex
        # sobre el texto: 20 de 70, y las otras 50 `None`.
        marcadas = Counter()
        for identificador, texto in _todas():
            try:
                salida = parsear(texto, identificador)
            except NoEsUnaFormalizacion:
                continue
            frases = texto.count(FRASE_PYME_PUBLICADA)
            assert sum(c.es_pyme is True for c in salida) == frases, identificador
            for c in salida:
                marcadas[c.es_pyme] += 1
        assert marcadas == {True: 20, None: 50}


class TestElCpvYEsPymeEntranEnFilaHash:
    """Los mismos bytes con otro CPV u otra marca PYME son otro contrato:
    `fila_hash` cubre los tres campos (A2+A3). Sin eso, una corrección de la
    fuente pasaría por `sin_cambios` y se quedaría fuera de L1."""

    def _par(self, viejo: str, nuevo: str) -> tuple[Contrato, Contrato]:
        texto = _anuncio("BOE-B-2025-8960")
        assert texto.count(viejo) == 1, viejo
        primero = parsear(texto, "BOE-B-2025-8960")
        segundo = parsear(texto.replace(viejo, nuevo), "BOE-B-2025-8960")
        assert isinstance(primero, list) and isinstance(segundo, list)
        (antes,) = primero
        (despues,) = segundo
        return antes, despues

    def test_cambiar_solo_es_pyme_mueve_el_hash(self):
        antes, despues = self._par(FRASE_PYME_PUBLICADA, "<dd>Otra cosa.</dd>")
        assert (antes.es_pyme, despues.es_pyme) == (True, None)
        vaciar = dict(es_pyme=None, fila_hash="")
        assert antes._replace(**vaciar) == despues._replace(**vaciar)
        assert antes.fila_hash != despues.fila_hash

    def test_cambiar_solo_el_texto_del_cpv_mueve_el_hash(self):
        # El código no cambia; sólo la etiqueta.
        antes, despues = self._par(CPV_8960, "90000000 Otra etiqueta")
        assert antes.cpv_codigos == despues.cpv_codigos == ("90000000",)
        vaciar = dict(cpv_raw=None, fila_hash="")
        assert antes._replace(**vaciar) == despues._replace(**vaciar)
        assert antes.fila_hash != despues.fila_hash


class TestLosNombresSalenSinLosEscapesDelXml:
    """`_PAR` lee los nombres del XML en crudo y lo que publica la fuente es
    `A & B`, que el XML transporta como `A &amp; B`. `*_raw` es lo que se
    publicó, no su transporte (ING-2). Se desescapa lo que desescaparía un
    parser de XML, una sola vez: las cinco entidades predefinidas y las
    referencias numéricas."""

    ADJUDICATARIO = "<dd>Suministros Fabricados Uno, S.A.</dd>"
    COMPRADOR = (
        "<dd>Dirección Adjunta de Medios Personales y Materiales de la "
        "Abogacía General del Estado.</dd>"
    )
    DEPARTAMENTO = "Ministerio de la Presidencia, Justicia y Relaciones con las Cortes"

    def _con(self, viejo: str, nuevo: str) -> list[Contrato]:
        texto = _anuncio("BOE-B-2025-8960")
        assert texto.count(viejo) == 1, viejo
        salida = parsear(texto.replace(viejo, nuevo), "BOE-B-2025-8960")
        assert isinstance(salida, list), salida
        return salida

    @pytest.mark.parametrize(
        ("publicado", "esperado"),
        [
            ("A &amp; B, S.L.", "A & B, S.L"),
            ("A &#38; B, S.L.", "A & B, S.L"),
            ("A &#x26; B, S.L.", "A & B, S.L"),
            # Una sola vez: `&amp;amp;` es el texto `&amp;`, no `&`.
            ("A &amp;amp; B, S.L.", "A &amp; B, S.L"),
            ("&lt;A&gt; &quot;B&quot; &apos;C&apos;, S.L.", "<A> \"B\" 'C', S.L"),
        ],
    )
    def test_el_adjudicatario_se_guarda_como_se_publico(self, publicado, esperado):
        salida = self._con(self.ADJUDICATARIO, f"<dd>{publicado}</dd>")
        assert [c.adjudicatario_raw for c in salida] == [esperado]

    @pytest.mark.parametrize(
        ("publicado", "esperado"),
        [
            ("Medios &amp; Materiales", "Medios & Materiales"),
            ("Medios &#38; Materiales", "Medios & Materiales"),
            ("Medios &amp;amp; Materiales", "Medios &amp; Materiales"),
        ],
    )
    def test_el_comprador_y_el_departamento_tambien(self, publicado, esperado):
        texto = _anuncio("BOE-B-2025-8960")
        assert texto.count(self.COMPRADOR) == 1
        assert texto.count(self.DEPARTAMENTO) == 1
        texto = texto.replace(self.COMPRADOR, f"<dd>{publicado}.</dd>")
        texto = texto.replace(self.DEPARTAMENTO, publicado)
        salida = parsear(texto, "BOE-B-2025-8960")
        assert isinstance(salida, list), salida
        assert [(c.organo_raw, c.departamento_raw) for c in salida] == [(esperado, esperado)]

    def test_un_nombre_sin_entidades_no_cambia(self):
        # La fixtura no trae ningún `&`: ninguno de sus campos debe moverse.
        salida = self._con(self.ADJUDICATARIO, self.ADJUDICATARIO)
        assert [c.adjudicatario_raw for c in salida] == ["Suministros Fabricados Uno, S.A"]
        assert "&" not in salida[0].organo_raw

    def test_dos_transportes_del_mismo_nombre_dan_la_misma_fila(self):
        # `&amp;` y `&#38;` son el mismo `&` publicado: misma fila, mismo hash.
        (con_amp,) = self._con(self.ADJUDICATARIO, "<dd>A &amp; B, S.L.</dd>")
        (con_num,) = self._con(self.ADJUDICATARIO, "<dd>A &#38; B, S.L.</dd>")
        assert con_amp == con_num


class TestUnImporteQueNoEsUnaCifraEntera:
    """El valor del BOE es una cifra con puntos de millar, dos decimales y
    `euros`. Los 23.850 de la copia de la demo del 2026-12-24 tienen esa forma."""

    IDENTIFICADOR = "BOE-B-2025-8960"

    def _con(self, valor: str):
        texto = _anuncio(self.IDENTIFICADOR)
        (publicado,) = re.findall(r"seleccionada: </dt>\s*<dd>([^<]*)</dd>", texto)
        return parsear(texto.replace(f"<dd>{publicado}</dd>", f"<dd>{valor}</dd>"),
                       self.IDENTIFICADOR)

    @pytest.mark.parametrize("valor", [
        "4 526,60 euros.",
        "4\u00a0526,60 euros.",
        "-4.526,60 euros.",
        "Entre 1,00 y 4.526,60 euros.",
        "4.526,60 euros. IVA no incluido",
        "4.526,60 euros por unidad",
        "4.526,60 dólares",
        "",
    ])
    def test_va_a_cuarentena_y_no_a_otra_cifra(self, valor):
        salida = self._con(valor)
        assert isinstance(salida, ContratoEnCuarentena), salida
        assert salida.invariante == "sin_importe"

    @pytest.mark.parametrize("valor", [
        "4.526,60 euros.", "4.526,60 euros", "\n  4.526,60  euros. \n", "4526,60 euros.",
    ])
    def test_la_forma_del_boe_se_lee(self, valor):
        (contrato,) = self._con(valor)
        assert contrato.importe_adjudicacion == Decimal("4526.60")

    def test_el_detalle_dice_si_el_valor_falta_o_no_se_lee(self):
        ilegible = self._con("4 526,60 euros.")
        assert isinstance(ilegible, ContratoEnCuarentena)
        assert ilegible.detalle == (
            "el lote None trae un valor 'seleccionada' que no se lee para el contrato '12'")
        texto, veces = re.subn(r"<dt>[^<]*seleccionada: </dt>\s*<dd>[^<]*</dd>", "",
                               _anuncio(self.IDENTIFICADOR))
        assert veces == 1
        falta = parsear(texto, self.IDENTIFICADOR)
        assert isinstance(falta, ContratoEnCuarentena)
        assert falta.detalle == (
            "el lote None no trae un valor 'seleccionada' para el contrato '12'")

    def test_un_valor_de_contrato_ilegible_no_hereda_el_del_lote(self):
        """El contrato trae su valor, aunque no se lea: darle el del lote es
        inventarle un importe."""
        texto = _anuncio("BOE-B-2025-1075")
        ancla = "<dt>13.1.1) Contrato"
        assert texto.count(ancla) == 1
        texto = texto.replace(
            ancla, "<dt>13.1.9) Valor de la oferta seleccionada: </dt><dd>1,00 euros.</dd>" + ancla)
        roto, veces = re.subn(
            r"(<dt>13\.1\.[0-9]\.1\) Valor de la oferta seleccionada: </dt>\s*<dd>)", r"\1-", texto)
        assert veces == 2
        salida = parsear(roto, "BOE-B-2025-1075")
        assert isinstance(salida, ContratoEnCuarentena), salida
        assert salida.invariante == "sin_importe"
