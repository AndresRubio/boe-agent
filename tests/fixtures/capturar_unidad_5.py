"""Captura y construye las tres fixturas de poblaciones de la unidad 5.

**Existe porque una fixture sin procedencia reproducible es un número
mágico con formato JSON.** La cabecera de cada fichero declara su
composición en prosa; esto es lo que la produce, y por tanto lo único que
permite comprobar que la prosa dice la verdad. Sin este fichero,
`concesiones_nif_Q2866001G.json` no se podría rehacer desde el
repositorio: su URL devuelve 5.867 registros y el fichero tiene 1.925.

No se ejecuta al importarse y `pytest` no lo recoge (no se llama
`test_*.py`). Dos fases, a propósito:

```
uv run python tests/fixtures/capturar_unidad_5.py capturar <dir_crudo>
uv run python tests/fixtures/capturar_unidad_5.py construir <dir_crudo>
```

**Por qué dos fases y no una.** `capturar` es lo único que toca la red —
diez peticiones secuenciales con pausa contra un servicio público de una
administración— y `construir` es determinista. Separarlas permite rehacer
la fixture, cambiar el adelgazamiento o volver a pasar la guarda **sin
volver a descargar 23.246 registros**. El directorio crudo es material de
trabajo y no se comitea: puede contener personas físicas que todavía no
han pasado por la guarda.

`construir` **aborta sin escribir nada** si la guarda señala un solo
registro. Y sobre un día nuevo señalará **todos** los registros sin NIF,
porque `ENTIDADES_SIN_NIF_REVISADAS` es la adjudicación de un día concreto:
eso no es un fallo, es la guarda diciendo «esto no lo ha revisado nadie».

Lo que hay que hacer con cada sospecha está en `tests/fixtures/README.md`,
y **es mirarla antes de fabricar nada**: si es una organización, se
adjudica —se añade su `idPersona` a la lista con su primer token, su huella
y la forma jurídica observada—; si es o puede ser una persona, se sustituye
por un registro fabricado de la misma forma (mismas claves, misma posición,
mismo recuento) y se declara en `_LEEME` y en `registros_sinteticos`.
Fabricar por inercia lo que sólo había que adjudicar convierte una
organización real en un registro inventado. **En la duda, persona. Y nunca
bajar la guarda para que pase.**

Ver `tests/fixtures/README.md` para la procedencia y el porqué de cada
fichero, y `guarda_persona_fisica.py` para los tres cortes.
"""

from __future__ import annotations

import collections
import json
import sys
import time
from datetime import date
from pathlib import Path

from boe_agent.fuentes.bdns import (
    filtrar_personas_fisicas,
    recorrer_dia,
    url_concesiones,
)
from boe_agent.red.cliente import Cliente

from tests.fixtures.guarda_persona_fisica import revisar

DESTINO = Path(__file__).resolve().parent

#: Pausa entre páginas. Es un servicio público de una administración: sin
#: bucles apretados y sin paralelizar.
PAUSA = 2.0

#: De cada 11 registros de la grafía dominante de F1 se conserva uno. Ver
#: `_LEEME` del fichero y el README: el paso conserva las 133 grafías, el
#: ganador estricto por frecuencia (395 frente a 191) y el span de fechas
#: de la dominante. Un techo plano las habría empatado.
PASO_DOMINANTE = 11

NIF_CRUZ_ROJA = "Q2866001G"
NIF_UTE = "U02560001"
DIA_SIN_NIF = date(2025, 11, 20)


# --------------------------------------------------------------- capturar

def _recorrer_nif(cliente: Cliente, nif: str, page_size: int) -> dict:
    """Pagina `concesiones/busqueda?nifCif=<nif>` con las mismas guardas
    que `bdns.recorrer_dia` aplica a un día —`totalElements` estable,
    ninguna página que repita el primer `id` de otra, suma recibida igual
    al total— más la equivalente a `bdns._verificar_dia`: **todo registro
    devuelto tiene que traer el NIF pedido como primer token**.

    Esa última no es ceremonia. En esta API un parámetro que el servidor no
    reconoce se descarta en silencio y devuelve la tabla entera con status
    200, así que una respuesta con 29,6 M de registros de todo BDNS sería
    indistinguible de una respuesta buena mirando sólo el sobre."""
    numero, total, recibidos, descartados = 0, None, 0, 0
    primeros: dict[int, int] = {}
    registros: list[dict] = []
    paginas: list[dict] = []

    while True:
        sobre, url = cliente.get_json_con_url(
            url_concesiones(),
            params={"page": numero, "pageSize": page_size, "nifCif": nif},
            exige_advertencia=True,
        )
        assert isinstance(sobre, dict), type(sobre)
        contenido, total_declarado = sobre["content"], sobre["totalElements"]
        if total_declarado == 0:
            raise SystemExit(f"la fuente declara 0 registros para nifCif={nif}")
        if total is None:
            total = total_declarado
        elif total_declarado != total:
            raise SystemExit(
                f"nifCif={nif} declaraba {total} al empezar y {total_declarado} "
                f"en la página {numero}: cambió mientras se paginaba"
            )
        if contenido:
            primero = contenido[0]["id"]
            if primero in primeros:
                raise SystemExit(
                    f"la página {numero} empieza por el mismo registro (id "
                    f"{primero}) que la {primeros[primero]}"
                )
            primeros[primero] = numero
            for registro in contenido:
                token = (registro.get("beneficiario") or "").split()
                if not token or token[0].upper() != nif:
                    raise SystemExit(
                        f"la página {numero} trae un registro sin {nif} como "
                        f"primer token: el filtro nifCif no se está aplicando"
                    )
            supervivientes, descartes = filtrar_personas_fisicas(contenido)
            recibidos += len(contenido)
            descartados += descartes
            registros.extend(supervivientes)
            paginas.append(
                {"numero": numero, "recibidos": len(contenido),
                 "descartados": descartes, "url": url}
            )
            print(f"  página {numero}: {len(contenido)} recibidos, "
                  f"{descartes} descartados", flush=True)
        if recibidos >= total:
            break
        if not contenido:
            raise SystemExit(
                f"la página {numero} llegó vacía y faltan {total - recibidos}"
            )
        numero += 1
        time.sleep(PAUSA)

    if recibidos != total:
        raise SystemExit(f"recibidos {recibidos} para un totalElements de {total}")
    return {"consulta": f"nifCif={nif}", "page_size": page_size,
            "paginas": paginas, "total_elements": total, "registros": registros}


def _capturar_dia(cliente: Cliente, dia: date, page_size: int) -> dict:
    paginas: list[dict] = []
    registros: list[dict] = []

    def al_recibir(pagina) -> None:
        paginas.append(
            {"numero": pagina.numero, "recibidos": pagina.recibidos,
             "descartados": pagina.descartados, "url": pagina.url}
        )
        registros.extend(pagina.registros)
        print(f"  página {pagina.numero}: {pagina.recibidos} recibidos, "
              f"{pagina.descartados} descartados", flush=True)
        time.sleep(PAUSA)

    resumen = recorrer_dia(cliente, dia=dia, page_size=page_size,
                           al_recibir=al_recibir)
    return {"dia": dia.isoformat(), "page_size": page_size, "paginas": paginas,
            "resumen": resumen, "registros": registros}


def capturar(crudo: Path) -> None:
    """Las tres descargas, secuenciales. Escribe el material en bruto en
    `crudo`, que **no se comitea**: todavía no ha pasado la guarda."""
    crudo.mkdir(parents=True, exist_ok=True)
    with Cliente(timeout=300.0) as cliente:
        print(f"F1 nifCif={NIF_CRUZ_ROJA}")
        (crudo / "f1.json").write_text(
            json.dumps(_recorrer_nif(cliente, NIF_CRUZ_ROJA, 1000),
                       ensure_ascii=False), encoding="utf-8")
        time.sleep(PAUSA)
        print(f"F2 nifCif={NIF_UTE}")
        (crudo / "f2.json").write_text(
            json.dumps(_recorrer_nif(cliente, NIF_UTE, 1000),
                       ensure_ascii=False), encoding="utf-8")
        time.sleep(PAUSA)
        print(f"F3 día {DIA_SIN_NIF.isoformat()}")
        (crudo / "f3.json").write_text(
            json.dumps(_capturar_dia(cliente, DIA_SIN_NIF, 10000),
                       ensure_ascii=False), encoding="utf-8")
    print("capturado en", crudo)


# -------------------------------------------------------------- construir

def _guarda(etiqueta: str, registros: list[dict]) -> None:
    sospechas = revisar(registros)
    resumen = collections.Counter(s.corte for s in sospechas)
    print(f"  [guarda] {etiqueta}: {len(registros)} registros revisados, "
          f"sospechas: {dict(resumen) or 'ninguna'}")
    if sospechas:
        raise SystemExit(
            f"ABORTADO sin escribir nada: {etiqueta} trae "
            f"{len(sospechas)} registros que hay que fabricar antes. "
            f"Cortes: {dict(resumen)}. Ids: "
            f"{[s.id_registro for s in sospechas[:20]]}. "
            f"Ver tests/fixtures/README.md. NO BAJES LA GUARDA."
        )


def _paginas(crudo: dict) -> list[dict]:
    """Forma común de `paginas_capturadas` en los tres ficheros: una lista
    de objetos. `concesiones_2026-09-03.json` guarda otra cosa y no se
    toca, pero los tres nuevos no tenían por qué heredar la fricción."""
    return [{"numero": p["numero"], "recibidos": p["recibidos"],
             "descartados": p["descartados"]} for p in crudo["paginas"]]


def _escribir(nombre: str, documento: dict) -> None:
    (DESTINO / nombre).write_text(
        json.dumps(documento, ensure_ascii=False, indent=1) + "\n",
        encoding="utf-8",
    )
    print(f"  escrito {nombre}: {(DESTINO / nombre).stat().st_size:,} bytes")


def _adelgazar_f1(registros: list[dict]) -> tuple[list[dict], str, int]:
    """Conserva enteras las grafías no dominantes y uno de cada
    `PASO_DOMINANTE` de la dominante, **respetando el orden de llegada**:
    el resultado es una subsecuencia de la respuesta, no una reordenación.

    Tomar los N primeros en vez de uno de cada `PASO_DOMINANTE` habría
    recortado el span de fechas de la dominante a los últimos meses, porque
    la API devuelve `fechaConcesion` descendente."""
    veces = collections.Counter(r["beneficiario"] for r in registros)
    dominante, veces_dominante = veces.most_common(1)[0]
    vistos = 0
    seleccion: list[dict] = []
    for registro in registros:
        if registro["beneficiario"] == dominante:
            if vistos % PASO_DOMINANTE == 0:
                seleccion.append(registro)
            vistos += 1
        else:
            seleccion.append(registro)
    return seleccion, dominante, veces_dominante


def construir(crudo: Path) -> None:
    from boe_agent.dominio.nif import es_ute, extraer_nif

    capturado = date.today().isoformat()

    # ------------------------------------------------------------ F1
    bruto = json.loads((crudo / "f1.json").read_text(encoding="utf-8"))
    registros = bruto["registros"]
    _guarda(f"F1 {NIF_CRUZ_ROJA}", registros)
    veces_fuente = collections.Counter(r["beneficiario"] for r in registros)
    seleccion, dominante, veces_dominante = _adelgazar_f1(registros)
    veces_fixture = collections.Counter(r["beneficiario"] for r in seleccion)
    no_dominantes = len(registros) - veces_dominante
    # Las tres propiedades que el paso tenía que conservar, comprobadas
    # aquí. Sobre el fichero escrito, test_poblaciones.py repite la del
    # empate; las otras dos las fija la huella del fichero (HUELLAS).
    assert len(veces_fixture) == len(veces_fuente), "se han perdido grafías"
    assert veces_fixture.most_common(1)[0][0] == dominante, "cambió la dominante"
    assert veces_fixture[dominante] > veces_fixture.most_common(2)[1][1], "empate"
    _escribir("concesiones_nif_Q2866001G.json", {
        "_LEEME": (
            "POBLACION VERBATIM, ADELGAZADA EN UNA SOLA GRAFIA. Existe porque "
            "el criterio de aceptacion de la unidad 5 -- Q2866001G resuelve a "
            "UNA sola entidad a traves de todas sus grafias -- tiene 4 "
            "registros y 1 sola grafia en concesiones_2026-09-03.json, donde "
            "no puede fallar. Aqui hay 133 grafias, un unico NIF y un unico "
            "idPersona. NINGUN TEST DEBE AFIRMAR EL NUMERO 42: son 42 en la "
            "ventana 2026-YTD, 100 en 2025 y 133 en el corpus entero; 42 es "
            "propiedad de una ventana movil, no de la entidad. El test afirma "
            "UNA entidad y tantas filas de entidad_nombre como grafias haya en "
            "ESTE fichero. Se reconstruye con "
            "tests/fixtures/capturar_unidad_5.py. Ningun registro esta "
            "fabricado: la guarda de tres cortes de "
            "tests/fixtures/guarda_persona_fisica.py no señalo ninguno. Ver "
            "tests/fixtures/README.md."
        ),
        "consulta": bruto["consulta"],
        "url_pagina_0": bruto["paginas"][0]["url"],
        "capturado": capturado,
        "reconstruible_con": "tests/fixtures/capturar_unidad_5.py",
        "page_size_capturado": bruto["page_size"],
        "paginas_capturadas": _paginas(bruto),
        "total_elements": bruto["total_elements"],
        "registros_en_la_fuente": len(registros),
        "grafias_en_la_fuente": len(veces_fuente),
        "adelgazamiento": {
            "regla": (
                f"las grafias no dominantes enteras, y uno de cada "
                f"{PASO_DOMINANTE} de la dominante, sobre el orden en que los "
                f"devolvio la API (fechaConcesion descendente). El fichero es "
                f"una subsecuencia de la respuesta, en su orden."
            ),
            "paso_dominante": PASO_DOMINANTE,
            "registros_no_dominantes": no_dominantes,
            "veces_dominante_en_la_fuente": veces_dominante,
            "veces_dominante_en_la_fixture": veces_fixture[dominante],
            "veces_segunda_en_la_fixture": veces_fixture.most_common(2)[1][1],
        },
        "registros_verbatim": len(seleccion),
        "registros_sinteticos": 0,
        "grafias": len(veces_fixture),
        "id_persona_distintos": len({r["idPersona"] for r in seleccion}),
        "registros": seleccion,
    })

    # ------------------------------------------------------------ F2
    bruto = json.loads((crudo / "f2.json").read_text(encoding="utf-8"))
    registros = bruto["registros"]
    _guarda(f"F2 {NIF_UTE}", registros)
    assert all(
        (nif := extraer_nif(r["beneficiario"])) is not None and es_ute(nif)
        for r in registros
    )
    _escribir("concesiones_nif_U02560001.json", {
        "_LEEME": (
            "POBLACION VERBATIM, INTEGRA. Existe porque la bandera de UTE no "
            "tiene ni una sola instancia natural en "
            "concesiones_2026-09-03.json: cero NIF con prefijo U sobre 291 "
            "organizaciones, asi que un test que la mirara alli pasaria para "
            "siempre sin vigilar nada. Las UTE son 5 de 29.413 organizaciones "
            "(0,017 %) y un dia no alcanza una; una UTE declarada a mano seria "
            "peor todavia, porque fabricaria justo el prefijo que la bandera "
            "lee. Esto son las 180 concesiones reales de una UTE real. Una UTE "
            "es una organizacion y va verbatim. Se reconstruye con "
            "tests/fixtures/capturar_unidad_5.py. Ningun registro esta "
            "fabricado: la guarda de tres cortes no señalo ninguno. Ver "
            "tests/fixtures/README.md."
        ),
        "consulta": bruto["consulta"],
        "url_pagina_0": bruto["paginas"][0]["url"],
        "capturado": capturado,
        "reconstruible_con": "tests/fixtures/capturar_unidad_5.py",
        "page_size_capturado": bruto["page_size"],
        "paginas_capturadas": _paginas(bruto),
        "total_elements": bruto["total_elements"],
        "registros_verbatim": len(registros),
        "registros_sinteticos": 0,
        "grafias": len({r["beneficiario"] for r in registros}),
        "id_persona_distintos": len({r["idPersona"] for r in registros}),
        "forma_juridica": "U",
        "registros": registros,
    })

    # ------------------------------------------------------------ F3
    bruto = json.loads((crudo / "f3.json").read_text(encoding="utf-8"))
    registros = bruto["registros"]
    _guarda(f"F3 día {bruto['dia']}", registros)
    sin_nif = [r for r in registros if extraer_nif(r["beneficiario"]) is None]
    utes = [r for r in registros
            if (nif := extraer_nif(r["beneficiario"])) and es_ute(nif)]
    _escribir("organizaciones_2025-11-20.json", {
        "_LEEME": (
            "POBLACION VERBATIM, INTEGRA, YA FILTRADA. Existe porque la cuota "
            "de no atribuidos es 0 % en concesiones_2026-09-03.json -- cero "
            "registros sin NIF sobre 291 organizaciones -- y un test que la "
            "afirme alli pasa para siempre sin vigilar nada. Aqui es "
            "144/2.739 = 5,257 %, y el numerador y el denominador son los dos "
            "reales: subsamplear cualquiera de los dos fabricaria la cifra que "
            "es el criterio. ESTE FICHERO NO ES UNA PAGINA DE LA API: son los "
            "2.739 supervivientes del filtro de persona fisica sobre los "
            "23.246 registros que el dia devolvio, que es exactamente lo que "
            "L0 almacena (AGENTS.md, 'L0 is a redaction layer'). Los 20.507 "
            "descartados eran personas fisicas enmascaradas por BDNS y no "
            "estan aqui ni fabricados ni de ninguna otra forma: no se guarda "
            "lo que la fuente oculto. De los 144 sin NIF, 31 entidades "
            "distintas por idPersona, 1:1 con 31 primeros tokens -- el cubo de "
            "no atribuidos es uno por idPersona (PLAN O2), no uno sintetico. "
            "Se reconstruye con tests/fixtures/capturar_unidad_5.py. Ningun "
            "registro esta fabricado: la guarda de tres cortes no señalo "
            "ninguno; en particular ninguna de las 29 personas fisicas "
            "extranjeras sin mascara que la medicion encontro en OTROS dias "
            "cae en este. Ver tests/fixtures/README.md."
        ),
        "dia": bruto["dia"],
        "url_pagina_0": bruto["paginas"][0]["url"],
        "capturado": capturado,
        "reconstruible_con": "tests/fixtures/capturar_unidad_5.py",
        "page_size_capturado": bruto["page_size"],
        "paginas_capturadas": _paginas(bruto),
        "total_elements": bruto["resumen"]["total_elements"],
        "recibidos": bruto["resumen"]["recibidos"],
        "descartados_persona_fisica": bruto["resumen"]["descartados"],
        "registros_verbatim": len(registros),
        "registros_sinteticos": 0,
        "organizaciones": len(registros),
        "sin_nif_espanol": len(sin_nif),
        # La cifra titular del fichero, con su denominador y el nombre de
        # su poblacion pegados: `_constraints.md` §6 exige las dos cosas, y
        # hasta ahora sólo vivía dentro de un test.
        "cuota_no_atribuidos": {
            "numerador": len(sin_nif),
            "denominador": len(registros),
            "poblacion": "organizaciones del dia (no registros recibidos)",
            "porcentaje": round(100 * len(sin_nif) / len(registros), 3),
        },
        "sin_nif_id_persona_distintos": len({r["idPersona"] for r in sin_nif}),
        "sin_nif_primeros_tokens_distintos": len(
            {r["beneficiario"].split()[0] for r in sin_nif}
        ),
        "con_nif_espanol": len(registros) - len(sin_nif),
        "utes": len(utes),
        "registros": registros,
    })


def main() -> None:
    if len(sys.argv) != 3 or sys.argv[1] not in ("capturar", "construir"):
        raise SystemExit(
            "uso: capturar_unidad_5.py {capturar|construir} <dir_crudo>"
        )
    {"capturar": capturar, "construir": construir}[sys.argv[1]](Path(sys.argv[2]))


if __name__ == "__main__":
    main()
