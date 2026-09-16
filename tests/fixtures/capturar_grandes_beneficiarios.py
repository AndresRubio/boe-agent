"""Captura y construye `grandesbeneficiarios_2026-09-13.json`.

```
uv run python tests/fixtures/capturar_grandes_beneficiarios.py capturar <dir_crudo>
uv run python tests/fixtures/capturar_grandes_beneficiarios.py construir <dir_crudo>
```

Dos fases por el mismo motivo que `capturar_unidad_5.py`: `capturar` es
lo único que toca la red -- cuatro peticiones secuenciales con pausa
contra un servicio público -- y `construir` es determinista.

## Por qué esta población y no una página del endpoint

La primera versión de esta fixtura iba a ser **la página 0 del agregado
con `pageSize=1000`**, por la misma razón por la que
`organizaciones_2025-11-20.json` trae el día entero: el denominador de
una cuota es tan real como su numerador. Se capturó, se midió, y la
página 0 resultó no servir:

| sobre las 1.000 filas de la página 0 | |
|---|---|
| sin NIF español extraíble | **941** |
| con máscara `*` en `beneficiario` | **1** |
| con NIF de forma de persona física (DNI) | **1** |

El agregado viene ordenado por `beneficiario` descendente, así que la
página 0 es la cola de identificadores extranjeros que empiezan por
dígito: el 94 % de sus filas, no el 0,82 % del conjunto. Comitearla
habría exigido **fabricar 941 registros** -- la guarda de tres cortes de
`guarda_persona_fisica.py` señala los 941, y hace bien -- y el resultado
habría sido una fixtura casi enteramente inventada que ya no mide nada de
la fuente.

Lo que se comitea, entonces, es **lo verbatim que no necesita fabricarse
nada**: las filas de cuatro organizaciones grandes, traídas una a una con
`nifCif` (probado diferencialmente como filtro, `_medido.md` §4.1 y
`tests/fuentes/test_filtros_diferenciales.py`). Cero registros fabricados, cero
sospechas de la guarda.

**Lo que esta fixtura NO puede contener, dicho para que no se confunda con
un cero de la fuente:**

- **Ninguna fila sin NIF extraíble.** Son el cubo de no atribuidos y ahí
  es donde viven las personas físicas extranjeras que BDNS publica sin
  máscara; la decisión O1 del propietario las conserva **en la base de
  datos, nunca en el repositorio**. El cubo se ejercita con filas
  fabricadas dentro de `tests/comandos/test_conciliacion.py`, que no es una
  fixtura y no persiste a nadie.
- **Ninguna fila enmascarada**, y no por falta de población: hay al menos
  una en las primeras 1.000 filas del agregado. El corte 1 de la guarda
  rechaza cualquier `*` en cualquier posición y **no tiene salida por
  fabricación**, así que una fila enmascarada no es comiteable ni
  sustituyéndola. Se deja constancia de que existe en la fuente.

## Qué papel juega cada entidad

Las cuatro están elegidas por lo que hacen posible **fallar**, no por
tamaño:

| NIF | filas | qué estado de la conciliación ejercita |
|---|---|---|
| `U02560001` | 4 | **casan al céntimo**: `concesiones_nif_U02560001.json` trae sus 180 concesiones íntegras y verbatim |
| `Q2866001G` | 5 | **discrepan**: `concesiones_nif_Q2866001G.json` está adelgazada (1.925 de 5.867), así que su suma de L1 es menor por construcción |
| `A85309219` | 4 | **sin contrapartida en L1**: este repositorio no tiene ni una concesión suya |
| `Q2818002D` | 5 | **sin contrapartida en L1**, un segundo caso para que el estado no dependa de una sola entidad |

Las dos primeras no son decorado: son las **únicas** dos entidades para
las que este repositorio tiene concesiones con las que cruzar, y una de
ellas casa mientras la otra no, sin que ningún dato se haya tocado para
que así sea.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

from boe_agent.fuentes.bdns import (
    recorrer_grandes_beneficiarios,
    url_grandes_beneficiarios,
)
from boe_agent.red.http import Cliente

sys.path.insert(0, str(Path(__file__).resolve().parent))
from guarda_persona_fisica import revisar  # noqa: E402

DESTINO = Path(__file__).resolve().parent
FICHERO = "grandesbeneficiarios_2026-09-13.json"

#: Pausa entre peticiones. Es un servicio público de una administración:
#: sin bucles apretados y sin paralelizar.
PAUSA = 2.0

PAGE_SIZE = 1000

#: `(NIF, para qué está)`. El orden es el de captura y el del fichero.
ENTIDADES: tuple[tuple[str, str], ...] = (
    (
        "U02560001",
        "casan al céntimo: concesiones_nif_U02560001.json trae sus 180 "
        "concesiones íntegras",
    ),
    (
        "Q2866001G",
        "discrepan: concesiones_nif_Q2866001G.json está adelgazada (1.925 de "
        "5.867), así que su suma de L1 es menor por construcción",
    ),
    (
        "A85309219",
        "sin contrapartida en L1: no hay ni una concesión suya en el "
        "repositorio",
    ),
    (
        "Q2818002D",
        "sin contrapartida en L1, segundo caso para que el estado no dependa "
        "de una sola entidad",
    ),
)

_LEEME = (
    "POBLACION VERBATIM, INTEGRA POR ENTIDAD, COMPUESTA A PROPOSITO. Son "
    "todas las filas que grandesbeneficiarios tiene para cuatro "
    "organizaciones grandes, traidas una a una con nifCif. NO ES UNA PAGINA "
    "DEL ENDPOINT y no describe el reparto del agregado: la pagina 0 real "
    "trae 941 filas sin NIF de cada 1.000, porque el agregado viene ordenado "
    "por beneficiario descendente, y comitearla habria exigido fabricar 941 "
    "registros. Aqui no hay ninguno fabricado y la guarda de tres cortes no "
    "senala ninguno. Las cuatro entidades estan elegidas por el estado de la "
    "conciliacion que hacen posible: U02560001 casa al centimo contra "
    "concesiones_nif_U02560001.json, Q2866001G discrepa porque su fixtura "
    "esta adelgazada, y las otras dos no tienen contrapartida en L1. NINGUNA "
    "CIFRA DE ESTE FICHERO ES UNA CUOTA DEL ENDPOINT: la cuota con NIF "
    "extraible del agregado (32.665 de 32.934 filas de 2025, 99,183 %) esta "
    "medida en _medido.md, no aqui. El cubo sin NIF y el enmascarado no "
    "estan: ahi viven las personas fisicas y un fichero en git es "
    "persistencia. Ver tests/fixtures/README.md."
)


# --------------------------------------------------------------- capturar


def capturar(destino: Path) -> None:
    destino.mkdir(parents=True, exist_ok=True)
    with Cliente(reintentos=3, timeout=60.0) as cliente:
        for nif, _por_que in ENTIDADES:
            filas: list[dict] = []
            resumen = recorrer_grandes_beneficiarios(
                cliente,
                page_size=PAGE_SIZE,
                al_recibir=filas.extend,
                nifCif=nif,
            )
            print(f"{nif}: {resumen}")
            (destino / f"{nif}.json").write_text(
                json.dumps({"resumen": resumen, "filas": filas}, ensure_ascii=False),
                encoding="utf-8",
            )
            time.sleep(PAUSA)


# -------------------------------------------------------------- construir


def construir(crudo: Path) -> None:
    registros: list[dict] = []
    entidades: list[dict] = []
    for nif, por_que in ENTIDADES:
        datos = json.loads((crudo / f"{nif}.json").read_text(encoding="utf-8"))
        filas = datos["filas"]
        # La misma comprobación que hace `recorrer_grandes_beneficiarios` en
        # vivo, repetida sobre lo que se va a escribir: una fixtura que
        # dice ser de una entidad tiene que serlo entera.
        for fila in filas:
            if fila["beneficiario"].split()[:1] != [nif]:
                raise SystemExit(f"{nif}: una fila no trae ese NIF como primer token")
        entidades.append(
            {
                "nif": nif,
                "filas": len(filas),
                "ejercicios": sorted(f["ejercicio"] for f in filas),
                "id_persona": sorted({f["idPersona"] for f in filas}),
                "para_que_esta": por_que,
            }
        )
        registros.extend(filas)

    sospechas = revisar(registros)
    if sospechas:
        raise SystemExit(
            f"NO BAJES LA GUARDA: {len(sospechas)} sospechas. Mira cada una "
            f"antes de fabricar nada (tests/fixtures/README.md). "
            f"{[(s.id_registro, s.corte) for s in sospechas]}"
        )

    doc = {
        "_LEEME": _LEEME,
        "endpoint": url_grandes_beneficiarios(),
        "consulta": "nifCif=<NIF>, una petición por entidad",
        "url_pagina_0": (
            f"{url_grandes_beneficiarios()}?page=0&pageSize={PAGE_SIZE}"
            f"&nifCif={ENTIDADES[0][0]}"
        ),
        "capturado": "2026-09-13",
        "reconstruible_con": "tests/fixtures/capturar_grandes_beneficiarios.py",
        "page_size_capturado": PAGE_SIZE,
        "entidades": entidades,
        "registros_verbatim": len(registros),
        "registros_sinteticos": 0,
        "filas": len(registros),
        "con_nif_espanol": len(registros),
        "sin_nif_espanol": 0,
        "registros": registros,
    }
    (DESTINO / FICHERO).write_text(
        json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    print(f"escrito {FICHERO}: {len(registros)} filas, 0 fabricadas")


def _main() -> None:
    if len(sys.argv) != 3 or sys.argv[1] not in ("capturar", "construir"):
        raise SystemExit(__doc__)
    accion, crudo = sys.argv[1], Path(sys.argv[2])
    (capturar if accion == "capturar" else construir)(crudo)


if __name__ == "__main__":
    _main()
