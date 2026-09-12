"""Prueba diferencial de filtros: el único mecanismo que detecta un
parámetro que ha dejado de filtrar en silencio. BDNS descarta los
parámetros que no reconoce y devuelve HTTP 200 con la tabla completa sin
filtrar -- no un error. Toca la API real, por eso está marcada `red` y no
corre en la suite offline.

Ver docs/superpowers/specs/ingestion/02-api-bdns.md y
docs/superpowers/specs/ingestion/06-validation.md
"""

import pytest

from boe_agent.fuentes.bdns import contar_concesiones, url_taxonomia
from boe_agent.http import Cliente, RespuestaInvalida

#: Un solo día, no el año. `finalidad=15` sobre 2025 completo falló cinco
#: intentos seguidos a un timeout de 300s (docs/superpowers/specs/ingestion/
#: 08-measurements.md:133); el mismo conteo funciona mes a mes, y
#: 04-sync.md:63 fija la regla general: "Day-scoped only". Un conteo que
#: se cuelga se acaba silenciando, y entonces nadie vigila el invariante.
#:
#: 2025-07-15 se eligió porque ya es un día "maduro" -- 08-measurements.md
#: lo usa para medir el lag de publicación asentado de 2025, así que no es
#: un día que siga recibiendo altas tardías en volumen -- y porque se
#: probó en vivo (2026-09-12) que `finalidad=12` da un resultado no vacío
#: ese día: total del día sin filtro 26.143, `finalidad=12` 447. De los
#: días candidatos del enunciado (2026-03-12, 2025-07-15, 2026-06-04,
#: 2026-09-03) los cuatro cumplían esa condición; este es el único además
#: ya asentado y no en riesgo de truncamiento por publicación tardía.
DIA = "15/07/2025"

#: Ventana más amplia que SI contiene a DIA, ensanchada por `fechaHasta`,
#: para comprobar que ESE extremo de la ventana filtra de verdad: si
#: `fechaHasta` se ignorase en silencio, un día y dos días devolverían el
#: mismo total. Se usa un día extra, no un mes ni un año -- mantener todo
#: acotado a la escala de un día es precisamente lo que evita el timeout
#: de la versión anterior de este test.
DIA_SIGUIENTE = "16/07/2025"

#: Ventana más amplia que SI contiene a DIA, ensanchada por `fechaDesde`
#: en vez de por `fechaHasta` -- el extremo que DIA_SIGUIENTE no toca.
#: Necesaria porque comparar solo DIA contra DIA..DIA_SIGUIENTE deja un
#: punto ciego: si `fechaDesde` dejase de filtrar en silencio mientras
#: `fechaHasta` siguiera funcionando, `base` pasaría a significar "todo
#: hasta DIA" y `dos_dias` "todo hasta DIA_SIGUIENTE" -- seguiría siendo
#: `dos_dias > base` por la razón equivocada, y la comparación no
#: detectaría que `fechaDesde` murió. Variar `fechaDesde` mientras
#: `fechaHasta` se mantiene fijo en DIA cierra ese hueco: si `fechaDesde`
#: se ignorase, `dos_dias_atras` también significaría "todo hasta DIA" y
#: sería igual a `base`, no estrictamente mayor. `fechaDesde` es el
#: parámetro que hace posible todo el barrido día a día del proyecto
#: (unidades 2-6), así que un hueco justo ahí no es cosmético.
#:
#: Se probó en vivo (2026-09-12) que 2025-07-14 tiene registros propios
#: (15.151, ventana 14-15/07/2025 = 41.294 frente a 26.143 de DIA solo),
#: para no depender de un día vacío que haría pasar la aserción por el
#: motivo equivocado.
DIA_ANTERIOR = "14/07/2025"


@pytest.mark.red
def test_finalidad_y_ventana_de_fechas_filtran_de_verdad():
    """`finalidad` y la ventana de fechas (`fechaDesde`/`fechaHasta`) son
    filtros reales, no de los que BDNS ignora en silencio.

    finalidad: un id inexistente (999) debe dar exactamente 0, y uno real
    (12, AGRICULTURA/PESCA/ALIMENTACIÓN) debe quedar estrictamente entre 0
    y la base sin filtrar -- ambos conteos acotados a DIA, nunca al año
    completo (ver el comentario de DIA arriba: un conteo filtrado sobre
    2025 entero no es respondible, no solo lento).

    Ventana de fechas: si `fechaDesde`/`fechaHasta` se ignorasen en
    silencio, todas las llamadas de este test devolverían el mismo total
    histórico y las aserciones de `finalidad` de arriba seguirían en
    verde sin que nada lo notase. Se comprueban los dos extremos por
    separado, no solo uno, porque cada uno puede morir sin el otro:

    - `dos_dias` ensancha por `fechaHasta` (DIA..DIA_SIGUIENTE) con
      `fechaDesde` fijo: si `fechaHasta` no filtrase, sería igual a
      `base`.
    - `dos_dias_atras` ensancha por `fechaDesde` (DIA_ANTERIOR..DIA) con
      `fechaHasta` fijo: si `fechaDesde` no filtrase, ambas llamadas
      significarían "todo hasta DIA" y también sería igual a `base`.

    Comprobar solo uno de los dos deja ciego al otro: si únicamente se
    variara `fechaHasta`, un `fechaDesde` muerto pasaría inadvertido,
    porque `dos_dias` seguiría siendo mayor que `base` por la razón
    correcta en apariencia (más días) pero por el motivo equivocado en la
    práctica (todo-hasta-fecha, no un rango). Ver el comentario de
    DIA_ANTERIOR arriba: `fechaDesde` es el parámetro del que depende todo
    el barrido día a día del proyecto, así que un hueco ahí no es
    cosmético.

    Si cualquiera de los conteos falla, el test debe fallar: nunca se
    trata un conteo fallido como cero (Global Constraint 4). No se
    envuelve ninguna llamada en try/except -- `total_elements` ya lanza en
    vez de devolver 0, así que basta con no capturar esa excepción."""
    with Cliente(reintentos=3, timeout=60.0) as cliente:
        base = contar_concesiones(cliente, fechaDesde=DIA, fechaHasta=DIA)
        bogus = contar_concesiones(
            cliente, finalidad=999, fechaDesde=DIA, fechaHasta=DIA
        )
        real = contar_concesiones(
            cliente, finalidad=12, fechaDesde=DIA, fechaHasta=DIA
        )
        dos_dias = contar_concesiones(
            cliente, fechaDesde=DIA, fechaHasta=DIA_SIGUIENTE
        )
        dos_dias_atras = contar_concesiones(
            cliente, fechaDesde=DIA_ANTERIOR, fechaHasta=DIA
        )

    print(f"\nbase (sin filtro, {DIA}) = {base}")
    print(f"finalidad=999 (inexistente) = {bogus}")
    print(f"finalidad=12 (real) = {real}")
    print(f"{DIA}..{DIA_SIGUIENTE} (dos días, fechaHasta ensanchado) = {dos_dias}")
    print(
        f"{DIA_ANTERIOR}..{DIA} (dos días, fechaDesde ensanchado) = {dos_dias_atras}"
    )

    assert bogus == 0, "un id de finalidad inexistente debe dar 0, no la base sin filtrar"
    assert real > 0, "finalidad=12 es un id real, debe haber concesiones ese día"
    assert real < base, "un filtro real debe reducir el recuento frente a la base"
    assert dos_dias > base, (
        "dos días deben contar estrictamente más que uno solo, "
        "o fechaHasta no estaría filtrando de verdad"
    )
    assert dos_dias_atras > base, (
        "dos días deben contar estrictamente más que uno solo, "
        "o fechaDesde no estaría filtrando de verdad"
    )


@pytest.mark.red
def test_vpd_invalido_no_devuelve_una_respuesta_utilizable():
    """`vpd` no es de los parámetros que esta suite existe para vigilar:
    no es un filtro que BDNS pueda ponerse a ignorar en silencio (no
    filtra contenido en absoluto), ni tampoco es la ausencia sin más de un
    parámetro. Es una puerta obligatoria cuyo valor no cambia qué se
    devuelve, mientras sea un valor aceptado.

    Medido en vivo el 2026-09-12 sobre `finalidades`, `instrumentos` y
    `beneficiarios`:

    - `vpd=GE` y `vpd=` (vacío) devuelven cuerpos byte a byte idénticos
    - `vpd=ZZZ` devuelve HTTP 204 con cuerpo vacío
    - omitir `vpd` da 400 en `finalidades` y `beneficiarios`, pero 200
      (con los mismos datos que `vpd=GE`) en `instrumentos`

    Por qué importa: `bdns.py` envía `vpd=GE` en las ocho peticiones de
    taxonomía, y `06-validation.md:88` apoya un argumento de procedencia
    en ese envío -- que la URL guardada como `source_url` describe la
    vertical realmente pedida. Si `vpd` empezase alguna vez a ignorarse en
    silencio en vez de rechazar un valor erróneo, una petición con
    `vpd=ZZZ` devolvería datos tan poblados como una con `vpd=GE`, y las
    URLs de procedencia ya guardadas (que sí llevan `vpd=GE`) seguirían
    pareciendo reproducibles cuando en realidad el parámetro habría dejado
    de tener efecto: no se podría distinguir, solo mirando la URL, una
    petición cuyo `vpd` importó de una en la que daba igual.

    Por eso se afirma la propiedad -- la petición no entrega datos
    utilizables -- y no el código de estado exacto: si BDNS cambiase el
    204 de hoy por un 400 (o viceversa), `Cliente` debe seguir rompiendo
    en ambos casos, porque los dos fallan la validación de forma de
    `http.py` antes de llegar a devolver una lista (paso 4 para un status
    de error, paso 5 para un cuerpo vacío que no decodifica como JSON).
    `reintentos=1` porque este fallo es determinista, no transitorio, y no
    hay motivo para insistir tres veces contra la misma API pública."""
    with Cliente(reintentos=1) as cliente:
        for nombre in ("finalidades", "instrumentos", "beneficiarios"):
            url = url_taxonomia(nombre)
            with pytest.raises(RespuestaInvalida):
                cliente.get_json(url, params={"vpd": "ZZZ"})
