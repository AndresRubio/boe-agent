"""Recoge un día del BOE: sumario -> identificadores 5A -> un XML por
anuncio -> L0.

    python -m boe_agent.comandos.recogida_boe 2025-03-12
    python -m boe_agent.comandos.recogida_boe --re-observar 2025-03-12

Aplica las migraciones pendientes antes de nada. Sale 0 si el día está
completo -- y un día sin edición y un día sin 5A están completos -- y 1 si
falta algún anuncio que el sumario declaró.

**Exporta `BOE_AGENT_DSN`**: el valor por defecto apunta al puerto 5432 y la
base de desarrollo escucha en el 5433.

## Tres desenlaces, y ninguno se lee como otro

- **sin edición**: domingo con 404. El día no publicó. La petición se hizo
  igual: la ausencia se observa, no se supone.
- **sin 5A**: el día publicó edición y esa edición no trae anuncios de
  contratación. Medido el 2025-01-01 -- miércoles corriente, secciones `1`,
  `2A`, `2B` y `3`. Es un día **completo con cero anuncios**.
- **incompleto**: el sumario declaró anuncios y alguno no está en disco.

Los dos primeros salen 0 y el tercero 1, pero eso no es lo que los separa:
son **hechos distintos sobre el día** y el operador que busque días sin
edición no puede encontrarse dentro un miércoles que sí publicó. De ahí dos
banderas en `Resultado` y dos frases distintas en la salida, no una.

## El orden de escritura

El sumario se guarda **antes** de recorrerlo, no después:

1. Se pide el sumario. Un 404 aquí sólo es ausencia esperada en domingo.
2. Se exige su identificador (`SumarioIlegible` si no lo declara): sin clave
   no hay nada bajo lo que guardarlo, así que este paso va antes de escribir.
3. **Se almacena.**
4. Se recorre la 5A. `SinSeccion5A` cierra el día como completo con cero
   anuncios; `SumarioIlegible` **no se captura** y aborta.
5. Se piden y se guardan los anuncios, un commit por documento.

Recorrer antes de escribir tiraría a la basura un sumario válido cada vez
que el día no trae 5A -- justo la evidencia de que ese día no tuvo nada que
contratar -- y dejaría el día sin describirse a sí mismo, que es lo contrario
de lo que el orden de escritura existe para conseguir.

## Lo que ya está en disco no se vuelve a pedir, y el precio de eso

La diferencia de conjuntos se toma **antes** de descargar, no después. Un
día ya recogido cuesta entonces una petición -- la del sumario -- en vez de
N+1, y relanzar un mes deja de pedirle al BOE ~1.200 documentos que ya
tenemos. Durante un tiempo se tomó después, así que el ahorro era cero y la
factura la pagaba un servicio público cada vez.

**El salto es por documento, no por día.** Un salto por ventana -- «aquí ya
hay anuncios, pásala entera» -- congelaría el día que se cortó a mitad, y
poder terminarlo es justamente lo que hace reanudable un barrido de un mes.
Por documento, un día interrumpido pide exactamente lo que le falta.

**El sumario no se salta nunca.** De él sale el conjunto declarado, y sin
volver a pedirlo la cobertura sería una creencia en vez de una diferencia de
conjuntos. Es una petición por día, no N.

### Por qué esto vale para el BOE y no valdría para BDNS

Saltar significa que el documento **no se vuelve a observar**, así que una
corrección en origen no se vería. Las dos fuentes de este proyecto no están
en la misma situación:

- **BDNS avisa de que sus datos están «sometidos a correcciones»** y no
  publica ninguna marca de modificación, así que la única forma de detectar
  que un registro cambió es volver a traerlo y comparar. Para eso existe
  `content_hash`. Allí un salto por «ya lo tengo» sería ceguera.
- **El BOE es un boletín oficial**: un documento publicado *es* el registro
  legal de lo que se publicó. Las correcciones no reescriben el documento,
  se publican como **documentos nuevos** (*corrección de errores*) con su
  propio identificador, y el sumario de su día los declara -- de modo que el
  barrido de ese día los recoge solo, sin que nadie tenga que volver a mirar
  el documento original.

Aun así el salto tiene una puerta explícita, `re_observar` (`--re-observar`
en la línea de órdenes), porque «el BOE no reescribe» es una premisa sobre
la fuente y las premisas sobre las fuentes de este proyecto se han caído
antes. Cuando se re-observa, `content_hash` hace su trabajo de siempre: si
los bytes cambiaron se añade una observación y la anterior se conserva.
"""

import json
import sys
from datetime import date
from typing import NamedTuple

from boe_agent.db import documentos_integros as docs
from boe_agent.db.conexion import conectar
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.fuentes import boe
from boe_agent.red.cliente import AusenciaEsperada, Cliente


class Resultado(NamedTuple):
    """Lo que se sabe del día después de recogerlo.

    `sin_edicion` y `sin_5a` son **dos hechos distintos** y nunca son ciertos
    a la vez: el primero dice que el BOE no publicó, el segundo que publicó y
    no había contratación. Colapsarlos en una bandera es la conflación que
    `Seccion5AAusente` llevaba dentro antes de partirse en dos.

    `omitidos` son los anuncios declarados que ya estaban en disco y **no se
    volvieron a pedir**. Está en el tipo y no sólo en la frase impresa porque
    es la única diferencia observable entre «el día ya estaba entero» y «el
    día se ha recogido entero»: sin él, una re-ejecución no pide nada, no
    escribe nada y se parece demasiado a un día del que no se supo nada --
    y la cuarta invariante de este proyecto dice que un resultado vacío es un
    estado de error, no un dato. Va al final y con valor por defecto porque
    es un campo añadido a un contrato ya impreso; 0 es la cifra correcta para
    los dos desenlaces que no llegan a recorrer la 5A, que no omitieron nada.

    `sumario_id` es el identificador que el sumario declara de sí mismo
    (`BOE-S-AAAA-N`), y va aquí porque el barrido de la unidad 9 lo necesita
    para escribir la fila del día: `observaciones_boe_desenlace_coherente`
    exige `sumario_id IS NOT NULL` en los tres desenlaces que afirman que
    hubo edición, y **un día sin 5A es uno de ellos** -- sin este campo, el
    día publicado sin contratación no sería anotable. Se devuelve en vez de
    releerse de `l0_documentos` porque aquí se conoce de primera mano y sin
    consulta: el sumario se pide siempre, incluso en el día ya recogido. Es
    `None` sólo cuando no hubo edición que lo declarase, que es exactamente
    lo que aquella CHECK exige de `sin_edicion`.

    **No se usa para comprobar la secuencia de ediciones** (D9-2, sin
    construir): un hueco en `BOE-S-AAAA-N` es evidencia gratis de un día que
    nunca vimos, pero la regularidad no es un invariante -- se cumplió en los
    27 días de publicación de enero de 2025 y falla fuera del mes
    (2025-08-15, desviada en +1).
    """

    declarados: int
    almacenados: int
    faltan: list[str]
    sin_edicion: bool
    sin_5a: bool
    omitidos: int = 0
    sumario_id: str | None = None


def recoger_dia(
    conn, cliente: Cliente, dia: date, *, re_observar: bool = False
) -> Resultado:
    """Recoge un día. Con `re_observar`, vuelve a pedir **todos** los
    anuncios declarados aunque ya estén almacenados.

    Por defecto se salta lo que ya está: el porqué, y por qué esa decisión
    vale para el BOE y no valdría para BDNS, en el docstring del módulo.
    """
    ventana = dia.isoformat()

    # 1. El sumario. La petición se hace siempre: cerrar el día por
    #    calendario cumpliría "los domingos no dan error" sin preguntar, y no
    #    vería jamás una edición extraordinaria de domingo.
    try:
        texto, url = cliente.get_texto_con_url(boe.url_sumario(dia))
    except AusenciaEsperada:
        if boe.es_ausencia_de_edicion(dia):
            return Resultado(0, 0, [], sin_edicion=True, sin_5a=False)
        # Entre semana un 404 es una anomalía: una caída del BOE o una URL
        # mal montada. Ensanchar la ausencia esperada a cualquier 404
        # convertiría eso en un día vacío en silencio.
        raise

    sumario = json.loads(texto)

    # 2. Sin identificador no hay clave bajo la que archivar el sumario, así
    #    que `SumarioIlegible` aquí es fatal y correcto.
    identificador_sumario = boe.identificador_del_sumario(sumario)

    # 3. El sumario se escribe ANTES de recorrerlo y antes que los anuncios:
    #    una caída a mitad deja un día que se describe a sí mismo -- el
    #    universo declarado está en disco y la diferencia de conjuntos dice
    #    exactamente qué falta --, y un día sin 5A conserva la prueba de que
    #    no tuvo nada que contratar.
    docs.guardar_documento(
        conn, fuente=docs.FUENTE_BOE, endpoint=docs.ENDPOINT_SUMARIO,
        ventana=ventana, documento_id=identificador_sumario,
        contenido=texto, source_url=url,
    )

    # 4. El recorrido. `SinSeccion5A` es un día completo con cero anuncios;
    #    `SumarioIlegible` es una forma que no conocemos y **no se captura**:
    #    son hermanas y ninguna hereda de la otra precisamente para que este
    #    `except` no se lleve la otra por delante.
    try:
        declarados = boe.identificadores_5a(sumario)
    except boe.SinSeccion5A:
        return Resultado(
            0, 0, [], sin_edicion=False, sin_5a=True,
            sumario_id=identificador_sumario,
        )

    # 5. La diferencia de conjuntos se toma **antes** de descargar. Tomarla
    #    después -- como se hacía -- la dejaba sirviendo sólo para el parte
    #    final, y el día ya recogido volvía a costar N+1 peticiones contra un
    #    servicio público entero. Por documento y no por día, para que el día
    #    cortado a mitad pida exactamente lo que le falta. Y esto no lo
    #    cubría el criterio de «cero INSERT»: el almacén no escribe cuando el
    #    documento no cambió, así que un día re-descargado documento a
    #    documento dejaba cero SQL y ni un rastro del gasto.
    ya_en_disco = docs.documentos_de(conn, ventana)
    pendientes = (
        list(declarados) if re_observar
        else [i for i in declarados if i not in ya_en_disco]
    )
    omitidos = len(declarados) - len(pendientes)

    # 6. Un commit por documento: una caída deja un día parcial que se
    #    completa al repetir, sin sostener una transacción a lo largo de
    #    cincuenta peticiones.
    for identificador in pendientes:
        try:
            cuerpo, url_doc = cliente.get_texto_con_url(boe.url_anuncio(identificador))
        except AusenciaEsperada:
            # Un anuncio que el sumario declara y no está es un documento
            # que falta, nunca una ausencia esperada. Se anota y el día sale
            # incompleto; no se traga.
            continue
        boe.exigir_documento(cuerpo, identificador)
        docs.guardar_documento(
            conn, fuente=docs.FUENTE_BOE, endpoint=docs.ENDPOINT_ANUNCIO,
            ventana=ventana, documento_id=identificador,
            contenido=cuerpo, source_url=url_doc,
        )

    # La cobertura se sigue leyendo de la tabla y no de lo que esta pasada
    # creyó hacer: un anuncio omitido cuenta como almacenado porque está
    # almacenado, y quien lo dice es el `SELECT`, no la lista de pendientes.
    almacenados = docs.documentos_de(conn, ventana)
    faltan = [i for i in declarados if i not in almacenados]
    return Resultado(
        len(declarados), len(almacenados), faltan,
        sin_edicion=False, sin_5a=False, omitidos=omitidos,
        sumario_id=identificador_sumario,
    )


def _main() -> None:
    """Punto de entrada: aplica las migraciones pendientes y recoge un día
    del BOE contra la base configurada en `BOE_AGENT_DSN`.

    Un script, no un CLI: sin argparse, sin framework. El día se pasa en ISO
    como último argumento y se valida **antes** de conectar; la única
    bandera, `--re-observar`, se lee a mano igual que `--completitud` en
    `barrido` y `--reprocesar-cuarentena` en `proyeccion`.

    La bandera se compara entera y no por prefijo: `--reobservar` mal escrita
    tiene que enseñar el uso, y sobre todo **no** puede caer en silencio en
    el camino que salta, que es el que gasta menos y miente más si nadie lo
    pidió.
    """
    re_observar = len(sys.argv) == 3 and sys.argv[1] == "--re-observar"
    if not re_observar and len(sys.argv) != 2:
        raise SystemExit(
            "uso: python -m boe_agent.comandos.recogida_boe AAAA-MM-DD\n"
            "     python -m boe_agent.comandos.recogida_boe --re-observar"
            " AAAA-MM-DD\n"
            "  (--re-observar vuelve a pedirle al BOE los anuncios que ya"
            " están en disco;"
            " exporta BOE_AGENT_DSN: el puerto por defecto es 5432 y la"
            " base de desarrollo escucha en 5433)"
        )
    dia = date.fromisoformat(sys.argv[-1])

    conn = conectar()
    try:
        aplicar(conn, DIRECTORIO_POR_DEFECTO)
        with Cliente() as cliente:
            r = recoger_dia(conn, cliente, dia, re_observar=re_observar)
    finally:
        conn.close()

    if r.sin_edicion:
        # El BOE no publicó. No se nombra la 5A: no hay sección que echar en
        # falta en una edición que no existe.
        print(f"{dia}: sin edición (404 observado, no supuesto)")
        raise SystemExit(0)

    if r.sin_5a:
        # Publicó, y no había nada que contratar. El sumario queda en disco:
        # es la prueba del cero, y sin él el día no se describe a sí mismo.
        print(
            f"{dia}: edición publicada sin sección 5A: 0 anuncios de "
            f"contratación declarados (el sumario queda almacenado)"
        )
        raise SystemExit(0)

    # El denominador va siempre, y si se omitió algo se dice cuántos. Sin esa
    # coletilla, una re-ejecución que no pide ni escribe nada es
    # indistinguible de una recogida entera para quien mira la salida, y se
    # parece de más a un día del que no se supo nada -- la cuarta invariante
    # del proyecto: un resultado vacío es un estado de error, no un dato. La
    # frase del día sin 5A es otra y nombra la sección, así que «ya estaba
    # entero» y «no había nada que contratar» no pueden confundirse.
    parte = f"{dia}: {r.almacenados} de {r.declarados} anuncios declarados almacenados"
    if r.omitidos:
        parte += (
            f" ({r.omitidos} ya estaban en disco y no se volvieron a pedir;"
            f" {r.declarados - r.omitidos} pedidos al BOE)"
        )
    print(parte)
    if r.faltan:
        # La cifra va con su denominador y con los nombres. Un recuento solo
        # deja al operador sin saber qué volver a pedir.
        print(
            f"faltan {len(r.faltan)} de {r.declarados}: {', '.join(r.faltan)}",
            file=sys.stderr,
        )
        raise SystemExit(1)
    raise SystemExit(0)


if __name__ == "__main__":
    _main()
