"""Captura las fixturas del BOE de la unidad 7, fabricando a toda persona física.

    uv run python -m tests.fixtures.capturar_unidad_7

**No es un test y no corre en CI**: sale a la red. ~50 peticiones a 1,0 s, que
es el presupuesto que el propietario autorizó el 2026-09-16.

Se invoca con `-m` por lo mismo que los otros scripts de captura: un fichero
suelto mete su directorio en `sys.path` y reabre la puerta al import por azar
que `tests/fixtures/__init__.py` cerró.

## Los tres días, y por qué tres

- **2025-03-12**, miércoles, 46 anuncios. El día normal: N+1 de verdad,
  cobertura por diferencia de conjuntos, día incompleto realista.
- **2025-03-09**, domingo. La ausencia esperada, **observada y no supuesta**:
  se pide igual que cualquier otro día y se guarda lo que conteste.
- **2025-08-15**, viernes festivo, 1 anuncio. El único día medido cuyo
  departamento de la 5A cuelga sus items de `texto` y no de `item`
  (diseño §1.4). Sin él, la forma que causó un defecto de pérdida
  silenciosa sólo queda fijada de manera sintética. Cuesta 2 peticiones y
  el propietario las autorizó al verlas.

## Lo que no entra en git

Toda persona física, de los carriers que `sustitucion_boe` enumera:
adjudicatarios, el domicilio que va con un NIF enmascarado, línea de firma y
**títulos del sumario** -- este último no
estaba en el plan y se añadió al medir que la sección 2A del 2025-03-12 lleva
10 nombres reales en 16 títulos. La 5A no lleva ninguno: la exposición está
entera en las secciones que la unidad no lee pero sí almacena.

El informe imprime **cuántas** sustituciones y de qué carrier. Nunca qué
sustituyó: un original anclado por huella, como en la guarda de BDNS.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from boe_agent.fuentes import boe
from boe_agent.red.cliente import AusenciaEsperada, Cliente

from tests.fixtures.sustitucion_boe import Sustituidor

DESTINO = Path(__file__).parent / "boe"

DIA_NORMAL = date(2025, 3, 12)
DOMINGO = date(2025, 3, 9)
DIA_CON_TEXTO = date(2025, 8, 15)


def _capturar_dia(cliente: Cliente, sus: Sustituidor, dia: date, manifiesto: dict) -> None:
    """Sumario + todos sus anuncios, sustituidos antes de tocar el disco."""
    marca = dia.strftime("%Y%m%d")
    texto, url = cliente.get_texto_con_url(boe.url_sumario(dia))
    sumario = json.loads(texto)

    limpio = sus.en_sumario(sumario)
    (DESTINO / f"sumario-{marca}.json").write_text(
        json.dumps(limpio, ensure_ascii=False, indent=1), encoding="utf-8"
    )

    identificadores = boe.identificadores_5a(limpio)
    print(f"  {dia}: sumario guardado, {len(identificadores)} anuncios declarados")

    guardados = []
    for i, ident in enumerate(identificadores, 1):
        cuerpo, _ = cliente.get_texto_con_url(boe.url_anuncio(ident))
        boe.exigir_documento(cuerpo, ident)
        (DESTINO / "anuncios" / f"{ident}.xml").write_text(
            sus.en_anuncio(cuerpo), encoding="utf-8"
        )
        guardados.append(ident)
        if i % 10 == 0:
            print(f"    {i}/{len(identificadores)}")

    manifiesto[dia.isoformat()] = {
        "sumario": f"sumario-{marca}.json",
        "sumario_url": url,
        "declarados": identificadores,
        "guardados": guardados,
        "estado": "publicado",
    }


def _capturar_domingo(cliente: Cliente, dia: date, manifiesto: dict) -> None:
    """La ausencia se observa. Se pide, y se guarda lo que conteste."""
    marca = dia.strftime("%Y%m%d")
    try:
        texto, url = cliente.get_texto_con_url(boe.url_sumario(dia))
    except AusenciaEsperada as exc:
        # El cuerpo del 404 no se guarda porque `get_texto` no lo devuelve:
        # el peldaño 3 de la escalera levanta antes. Lo que la fixtura tiene
        # que fijar es **que levanta**, no el cuerpo, y eso cabe aquí.
        print(f"  {dia}: AusenciaEsperada, como se esperaba de un domingo")
        manifiesto[dia.isoformat()] = {
            "estado": "sin_edicion",
            "excepcion": type(exc).__name__,
            "es_ausencia_de_edicion": boe.es_ausencia_de_edicion(dia),
        }
        return
    # Un domingo que conteste 200 se guarda como cualquier día: el predicado
    # dice cuándo un 404 está excusado, no que no vaya a haber edición.
    print(f"  {dia}: ¡200 en domingo! se guarda como cualquier día")
    (DESTINO / f"sumario-{marca}.json").write_text(texto, encoding="utf-8")
    manifiesto[dia.isoformat()] = {"estado": "publicado_en_domingo", "sumario_url": url}


if __name__ == "__main__":
    (DESTINO / "anuncios").mkdir(parents=True, exist_ok=True)
    sus = Sustituidor()
    manifiesto: dict = {}
    with Cliente() as cliente:
        print("día normal:")
        _capturar_dia(cliente, sus, DIA_NORMAL, manifiesto)
        print("domingo:")
        _capturar_domingo(cliente, DOMINGO, manifiesto)
        print("día con `texto`:")
        _capturar_dia(cliente, sus, DIA_CON_TEXTO, manifiesto)

    manifiesto["_sustituciones"] = sus.cuentas
    manifiesto["_capturado"] = date.today().isoformat()
    (DESTINO / "manifiesto.json").write_text(
        json.dumps(manifiesto, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    print()
    print(sus.informe())
