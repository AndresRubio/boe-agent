"""El barrido del BOE: recorrer un rango de días, recoger cada uno y dejar en
el libro de observaciones una fila que diga cómo salió.

    python -m boe_agent.comandos.barrido_boe 2025-01-01 2025-01-31
    python -m boe_agent.comandos.barrido_boe --completitud 2025-01-01 2025-01-31
    python -m boe_agent.comandos.barrido_boe --re-observar 2025-01-01 2025-01-31

Capa `comandos/`. Es a `recogida_boe` lo que `barrido` es a
`ingesta_de_un_dia`, y **sólo recoge**: proyectar a L1 es `proyeccion_boe`,
porque re-proyectar es barato y volver a recoger no lo es.

Invariantes:
- Hace falta un libro y no basta con L0: un domingo contesta 404 y no deja un
  byte, así que en L0 "no publicó" y "no se intentó" son la misma ausencia.
- Los cinco desenlaces, y `sin_5a` / `sin_edicion` no se funden nunca:

      completo     el sumario declaró N > 0 anuncios 5A y están todos
      incompleto   el sumario declaró N > 0 y falta alguno
      sin_5a       hubo edición y declaró CERO anuncios de contratación
      sin_edicion  se pidió, contestó 404, y es domingo
      fallo        el día no se pudo cerrar; lleva diagnóstico

  La separación la impone la base (`observaciones_boe_desenlace_coherente`) y
  su porqué está en `db/observaciones_boe.py`; aquí no se rediscute.
- `SumarioIlegible` aborta el rango (D9-5) en vez de anotarse día a día: no
  son N días malos, es un cambio de esquema, y anotarlo N veces produce N
  diagnósticos correctos sobre un solo defecto. Por eso
  `_BUGS_QUE_NO_SE_ANOTAN` se comprueba **antes** que `_FALLOS_DE_UN_DIA`.
- La cobertura de un rango no se llama nunca `completo` a secas, sino
  `COBERTURA`: no hay segundo testigo del sumario, así que si el BOE declarase
  de menos coincidiríamos con la declaración corta y publicaríamos el 100%.

Spec: `docs/superpowers/specs/2026-09-17-unidad-9-boe-barrido-design.md`.
"""

import logging
import sys
import time
from collections.abc import Callable
from datetime import date
from typing import NamedTuple

import httpx
import psycopg

from boe_agent.comandos import recogida_boe

# Tres auxiliares puros de `comandos.barrido`, dos de ellos privados: se
# importan en vez de copiarse, porque dos guardas del mismo error divergen. Con
# un tercer llamante el sitio correcto dejaría de ser el módulo donde nacieron.
# `AGENTS.md` permite que un comando importe los auxiliares puros de otro; lo
# que prohíbe es que alguien de debajo importe `comandos/`.
from boe_agent.db import documentos_integros as docs
from boe_agent.db import observaciones_boe as obs
from boe_agent.db.conexion import conectar
from boe_agent.db.escritura import abrir
from boe_agent.db.migraciones import EsquemaIncompleto, exigir_tablas
from boe_agent.dominio.calendario import describir, dias_del_rango, tramos
from boe_agent.dominio.errores import ErrorIngesta
from boe_agent.fuentes import boe
from boe_agent.red.cliente import Cliente

#: `barrido.dia` y `barrido.rango` con `fuente` boe (diseño 2026-10-20-registro):
#: los mismos eventos que el barrido de BDNS, con los campos del libro del BOE.
log = logging.getLogger("boe_agent.comandos.barrido_boe")  # no `__name__`: bajo `python -m` vale `__main__`

#: Lo que un día puede lanzar sin tumbar el barrido: se anota como `fallo` y se
#: sigue. Mismo par que `barrido._FALLOS_DE_UN_DIA`: el fallo de transporte no
#: es `ErrorIngesta` y hay que nombrarlo aparte. Todo lo demás es un bug, y un
#: bug tragado aquí es un día saltado con parte de salud.
_FALLOS_DE_UN_DIA = (ErrorIngesta, httpx.TransportError)

#: La excepción a lo anterior (D9-5): describe un problema del RANGO, no de un
#: día, y sube cruda. No entra `SinSeccion5A` --hermana y no subclase; un día
#: publicado sin contratación es un desenlace legítimo-- ni
#: `DocumentoIncoherente`, que es un día malo con su diagnóstico.
_BUGS_QUE_NO_SE_ANOTAN = (boe.SumarioIlegible,)

#: Nombre del contador del resumen para cada desenlace del libro. Explícito:
#: **un desenlace nuevo tiene que romper aquí** en vez de dejar de contarse en
#: silencio.
_CONTADOR = {
    obs.DESENLACE_COMPLETO: "completos",
    obs.DESENLACE_INCOMPLETO: "incompletos",
    obs.DESENLACE_SIN_5A: "sin_5a",
    obs.DESENLACE_SIN_EDICION: "sin_edicion",
    obs.DESENLACE_FALLO: "fallos",
}

#: Los desenlaces que AFIRMAN que ese día hubo edición y que la recogimos.
#: Son exactamente los que `completitud_del_rango` no se cree sin
#: preguntárselo a `l0_documentos`.
#:
#: `sin_edicion` no está, y la asimetría es deliberada: el 404 no deja bytes,
#: así que preguntarle a L0 sería pedirle que confirme una ausencia. `fallo`
#: tampoco: ya cuenta como motivo por sí solo.
_DESENLACES_QUE_AFIRMAN_EDICION = frozenset({
    obs.DESENLACE_COMPLETO, obs.DESENLACE_INCOMPLETO, obs.DESENLACE_SIN_5A,
})

#: El nombre de la población de la cobertura, **entero y con su salvedad
#: dentro**: nunca `completo` a secas, porque no hay segundo testigo del
#: sumario. Nombrado aquí y no escrito en cada `print` porque es texto publicado
#: que un test tiene que poder exigir.
COBERTURA = "completo contra el sumario que la fuente sirvió"

#: La frase que dice POR QUÉ un día que el libro da por recogido no cuenta como
#: cubierto. Nombrar el día no basta --sobre un rango de un solo día todos los
#: motivos lo nombran--, y esto es lo único que ningún otro motivo dice.
MOTIVO_SIN_RESPALDO = "constan recogidos en el libro y l0_documentos no los sostiene"

#: Lo que `--completitud` necesita poder LEER, comprobado con `exigir_tablas` en
#: vez de fabricado con `aplicar`. **Las dos siempre**: sobre un libro vacío no
#: se consulta `l0_documentos` ni una vez, y exigir sólo el libro dejaría pasar
#: en verde la base recién migrada. Derivadas de quien es dueño de cada tabla.
TABLAS_DE_COMPLETITUD = (obs.TABLA, docs.TABLA)


class ResultadoDia(NamedTuple):
    """Lo que le pasó a un día, tal y como se anota en el libro, más lo que
    el libro no guarda pero el operador necesita ver.

    Viaja entero al callback de progreso --igual que `barrido.ResultadoDia`--
    para que quien informa no tenga que recomponerlo de argumentos sueltos.

    `estado` es lo que devolvió `registrar_observacion` (`nueva`, `cambiada` o
    `sin_cambios`) y `omitidos` son los anuncios que ya estaban en disco y **no
    se volvieron a pedir**, o sea la factura que esta pasada NO le pasó al BOE.
    Ninguna de las dos se guarda: son cifras de la pasada, no del día.
    """

    ventana: str
    desenlace: str
    sumario_id: str | None
    declarados: int | None
    almacenados: int | None
    error: str | None = None
    omitidos: int = 0
    estado: str | None = None


def _observacion_del_resultado(ventana: str, r: recogida_boe.Resultado) -> ResultadoDia:
    """Traduce el `Resultado` de un día recogido al desenlace que se anota.

    Lanza `ValueError` si el día no encaja en ninguna rama. No consulta nada.

    Las cuatro ramas, y la quinta que no es una rama:

    - `sin_edicion`: sin sumario y **sin cifras**. Un 0 aquí diría "declaró
      cero", que es `sin_5a`.
    - `sin_5a`: hubo edición --luego hay identificador-- y `declarados = 0`.
    - `completo`: `declarados > 0` y no falta ninguno.
    - `incompleto`: `declarados > 0` y falta alguno.
    - lo demás: `ValueError`. Un día con `declarados == 0` que no es `sin_5a`
      ni `sin_edicion` es una contradicción, y que las dos banderas sean
      ciertas a la vez también: son los dos hechos que esto existe para
      separar.

    Por qué es total y explícita: una clasificación parcial no falla, se queda
    callada en el desenlace más benévolo. Y por qué `almacenados` es
    `declarados - len(faltan)` y no `Resultado.almacenados`: cuentan poblaciones
    distintas --de los declarados frente a los que hay en la ventana-- y un día
    cuyo sumario encoge deja en L0 más anuncios de los que hoy se declaran, lo
    que violaría la CHECK. La coherencia no se reimplementa aquí: quien decide
    es `observaciones_boe_desenlace_coherente`.
    """
    if r.sin_edicion and r.sin_5a:
        raise ValueError(
            f"{ventana}: el día se declara a la vez sin edición y sin sección "
            f"5A, y son dos hechos distintos que nunca son ciertos a la vez: "
            f"uno dice que el BOE no publicó y el otro que publicó sin "
            f"contratación"
        )
    if r.sin_edicion:
        # Sin cifras: nadie declaró nada, porque no hubo edición que
        # declarase. Es la fila que `0011` existe para poder escribir.
        return ResultadoDia(
            ventana, obs.DESENLACE_SIN_EDICION, None, None, None,
            omitidos=r.omitidos,
        )
    if r.sin_5a:
        return ResultadoDia(
            ventana, obs.DESENLACE_SIN_5A, r.sumario_id, 0, 0,
            omitidos=r.omitidos,
        )
    if r.declarados > 0:
        almacenados = r.declarados - len(r.faltan)
        desenlace = (
            obs.DESENLACE_COMPLETO if not r.faltan else obs.DESENLACE_INCOMPLETO
        )
        return ResultadoDia(
            ventana, desenlace, r.sumario_id, r.declarados, almacenados,
            omitidos=r.omitidos,
        )
    raise ValueError(
        f"{ventana}: el día declara {r.declarados} anuncios sin ser sin_5a ni "
        f"sin_edicion, y eso no es ningún desenlace de {sorted(obs.DESENLACES)}: "
        f"un cero declarado con edición es 'sin_5a' y sin edición es "
        f"'sin_edicion'; esto es una contradicción, no un día completo"
    )


def _observar_dia(
    conn: psycopg.Connection,
    cliente: Cliente,
    dia: date,
    *,
    re_observar: bool,
) -> ResultadoDia:
    """Recoge `dia` y devuelve lo que hay que anotar -- también cuando sale
    mal.

    Sube lo de `_BUGS_QUE_NO_SE_ANOTAN`, comprobado **antes**, que es lo único
    que separa "anótalo y sigue" de "para, esto es del rango". Transacción:
    deshace la del día que falla.

    Por qué los fallos se devuelven en vez de subir: un mes que muere en el
    cuarto día deja 27 sin mirar y nada escrito de los tres que sí se miraron.
    El `rollback` no es decorativo -- `recoger_dia` deja una transacción de
    lectura abierta y puede dejarla abortada, y entonces la anotación fallaría a
    su vez y el día se quedaría sin fila ninguna.

    Un `fallo` no conserva el `sumario_id` aunque el sumario hubiera llegado:
    `recoger_dia` señala el fallo lanzando y un `NamedTuple` no viaja dentro de
    una excepción. No se pierde nada -- si el sumario se escribió está en
    `l0_documentos`.
    """
    ventana = dia.isoformat()
    try:
        resultado = recogida_boe.recoger_dia(
            conn, cliente, dia, re_observar=re_observar
        )
    except _BUGS_QUE_NO_SE_ANOTAN:
        # **Antes** que el `except` de abajo, y ése es todo el asunto:
        # `SumarioIlegible` es un `ErrorIngesta`, así que con las cláusulas
        # al revés se anotaría como un día malo más y el cambio de esquema
        # que describe saldría del mes como treinta y una filas de
        # diagnóstico correcto sobre un solo defecto.
        conn.rollback()
        raise
    except _FALLOS_DE_UN_DIA as exc:
        conn.rollback()
        return ResultadoDia(
            ventana, obs.DESENLACE_FALLO, None, None, None,
            error=describir(exc),
        )
    return _observacion_del_resultado(ventana, resultado)


def _l0_respalda(
    conn: psycopg.Connection, *, ventana: str, sumario_id: str | None, almacenados: int
) -> bool:
    """¿Sostiene `l0_documentos` lo que el libro afirma de este día?

    No sale a la red. Dos preguntas:

    1. **¿Está el sumario?** El orden de escritura de la unidad 7 lo guarda
       *antes* de recorrer la 5A, así que un día que el libro da por recogido
       y no tiene su sumario en L0 es una contradicción -- no puede haberse
       calculado ninguna diferencia de conjuntos contra un sumario que no
       está. Se compara el identificador, no la mera presencia de algo:
       `observaciones_boe_sumario_anio_concuerda_con_ventana` caza el día
       anotado bajo la ventana equivocada, y esto caza el sumario cambiado.
    2. **¿Hay al menos tantos anuncios como el libro dice?** Se compara `>=`
       y no `==` a propósito: L0 no borra nada, así que un día cuyo sumario
       encogió conserva los anuncios de la declaración larga y tener de más
       no contradice al libro. Tener de menos sí.

    **Es una comparación de cifras, no la diferencia de conjuntos.** La
    cobertura exacta exigiría releer el sumario y recorrer su 5A, y el conjunto
    declarado **no es un regex sobre el sumario**: `BOE-B-\\d{4}-\\d+` devuelve
    104 identificadores donde la 5A trae 46, porque la 5B usa el mismo prefijo.
    El recorrido correcto es `fuentes.boe.identificadores_5a`, y repetirlo aquí
    pondría una segunda copia de la cobertura de un día al lado de la que
    `recoger_dia` ya calcula. Esto sólo caza lo que el libro no puede
    desmentirse a sí mismo: que afirme haber recogido un día del que L0 no
    tiene nada.
    """
    sumarios = docs.documentos_de(conn, ventana, endpoint=docs.ENDPOINT_SUMARIO)
    if sumario_id is None or sumario_id not in sumarios:
        return False
    return len(docs.documentos_de(conn, ventana)) >= almacenados


def completitud_del_rango(
    conn: psycopg.Connection, *, desde: date, hasta: date
) -> dict:
    """En qué estado está cada día de `[desde, hasta]` **sin pedirle nada al
    BOE**.

    Una afirmación sobre el CALENDARIO, que es lo único que se puede afirmar
    sobre un rango. Siete estados que son una **partición**: suman exactamente
    `dias_pedidos`, y lanza `ValueError` si dejan de sumarlo. Transacción: del
    llamante; lee y no cierra nada. Cuesta cero peticiones al BOE.

    - `completos`: el libro dice `completo` y L0 lo sostiene.
    - `sin_5a`: el libro dice `sin_5a` y L0 tiene el sumario. Día publicado
      con cero anuncios de contratación: **un éxito**, no un agujero, y esta
      fila es el único sitio del sistema donde ese cero queda como cifra.
    - `sin_edicion`: el libro dice `sin_edicion`. No se le pregunta a L0
      (ver `_DESENLACES_QUE_AFIRMAN_EDICION`).
    - `incompletos`: el libro dice `incompleto`. El sumario declaró anuncios
      que no están.
    - `fallidos`: el libro dice `fallo`.
    - `nunca_intentados`: **el día no tiene ninguna fila en el libro**. Es el
      modo de fallo dominante de un backfill, y sin libro no tendría forma de
      salir a la luz: en L0 un domingo y un día sin mirar dejan el mismo
      rastro, ninguno.
    - `sin_respaldo_en_l0`: el libro afirma haber recogido el día y L0 no lo
      sostiene. Son dos afirmaciones que no pueden ser las dos ciertas, y
      creerse la del libro es publicar cobertura sobre un agujero.

    **El denominador es el calendario, no las filas.** Sale de
    `dias_del_rango`, que además rechaza un rango invertido: no hay forma de
    pedir un rango de cero días y que conteste "completo".

    **`cobertura_del_rango` decide y `dias_nunca_intentados` comprueba.** La
    segunda está escrita sobre la primera, así que llamarlas a las dos es pagar
    una consulta más por un contraste: si las dos listas dejaran de coincidir,
    una de las definiciones habría cambiado bajo la otra y eso tiene que ser
    ruidoso. Hoy no pueden discrepar, y la guarda se queda de todos modos --
    para el día en que alguien escriba su propia consulta de "nunca intentado"
    en vez de derivarla de la cobertura.
    """
    dias = dias_del_rango(desde, hasta)
    ventanas = [dia.isoformat() for dia in dias]
    cobertura = obs.cobertura_del_rango(conn, ventanas=ventanas)
    nunca_segun_el_libro = obs.dias_nunca_intentados(conn, ventanas=ventanas)

    completos: list[str] = []
    sin_5a: list[str] = []
    sin_edicion: list[str] = []
    incompletos: list[str] = []
    fallidos: list[str] = []
    nunca: list[str] = []
    sin_respaldo: list[str] = []

    for ventana in ventanas:
        observacion = cobertura[ventana]
        if observacion is None:
            nunca.append(ventana)
            continue
        desenlace = observacion["desenlace"]
        if desenlace not in obs.DESENLACES:  # pragma: no cover - conjunto cerrado
            # Explícito, como `_CONTADOR`: un desenlace nuevo tiene que
            # romper aquí en vez de desaparecer del reparto y hacer que las
            # ramas dejen de sumar el denominador en silencio.
            raise ValueError(
                f"la ventana {ventana!r} tiene el desenlace {desenlace!r}, que "
                f"esta función no sabe clasificar"
            )
        if desenlace in _DESENLACES_QUE_AFIRMAN_EDICION and not _l0_respalda(
            conn,
            ventana=ventana,
            sumario_id=observacion["sumario_id"],
            almacenados=observacion["almacenados"] or 0,
        ):
            sin_respaldo.append(ventana)
        elif desenlace == obs.DESENLACE_COMPLETO:
            completos.append(ventana)
        elif desenlace == obs.DESENLACE_SIN_5A:
            sin_5a.append(ventana)
        elif desenlace == obs.DESENLACE_SIN_EDICION:
            sin_edicion.append(ventana)
        elif desenlace == obs.DESENLACE_INCOMPLETO:
            incompletos.append(ventana)
        else:
            fallidos.append(ventana)

    if sorted(nunca) != sorted(nunca_segun_el_libro):
        raise ValueError(
            f"el libro contesta dos cosas distintas sobre qué días de "
            f"[{desde.isoformat()}, {hasta.isoformat()}] no se han intentado "
            f"nunca: {len(nunca)} según la cobertura y "
            f"{len(nunca_segun_el_libro)} según dias_nunca_intentados"
        )

    # Las cifras de la partición, aparte y con su tipo: el resultado mezcla
    # enteros, textos, listas y un booleano, y la comprobación de abajo sólo
    # suma enteros.
    dias_pedidos = len(dias)
    cifras: dict[str, int] = {
        "completos": len(completos),
        "sin_5a": len(sin_5a),
        "sin_edicion": len(sin_edicion),
        "incompletos": len(incompletos),
        "fallidos": len(fallidos),
        "nunca_intentados": len(nunca),
        "sin_respaldo_en_l0": len(sin_respaldo),
    }
    resultado = {
        "desde": desde.isoformat(),
        "hasta": hasta.isoformat(),
        "dias_pedidos": dias_pedidos,
        "poblacion": COBERTURA,
        **cifras,
        "ventanas_incompletas": incompletos,
        "ventanas_fallidas": fallidos,
        "ventanas_sin_respaldo_en_l0": sin_respaldo,
        "tramos_nunca_intentados": tramos(nunca),
        "completo": not (nunca or incompletos or fallidos or sin_respaldo),
    }

    # La partición, comprobada donde se construye: si las siete ramas dejaran
    # de sumar el denominador, la cifra publicada tendría un agujero
    # silencioso del tamaño de la diferencia.
    repartidos = sum(
        cifras[clave] for clave in (
            "completos", "sin_5a", "sin_edicion", "incompletos", "fallidos",
            "nunca_intentados", "sin_respaldo_en_l0",
        )
    )
    if repartidos != dias_pedidos:
        raise ValueError(
            f"el reparto de [{desde.isoformat()}, {hasta.isoformat()}] "
            f"clasifica {repartidos} días de los {dias_pedidos} "
            f"del calendario: faltan {dias_pedidos - repartidos}"
        )
    return resultado


def motivos_de_salida(resumen: dict) -> list[str]:
    """Por qué este barrido no puede salir con código 0. Vacía si puede.

    No consulta nada: lee el resumen que se le pasa.

    **El código de salida es una función del RANGO, no del bucle.** Los
    contadores de `barrer` los produce el propio bucle --una vuelta, un
    incremento--, así que ninguno puede delatar que el bucle haya cubierto
    menos días de los pedidos: la cifra y lo que la cifra vigila salen del
    mismo sitio. Por eso las cinco últimas ramas miran `completitud`, que se
    relee del libro y de L0 cuando el bucle ha terminado. **Un barrido que
    recogió 20 de 31 días no sale 0**, y los 11 que nunca se intentaron
    cuentan contra el rango aunque el bucle no llegara a ellos: no tienen
    fila, y la ausencia de fila es lo que la primera consulta pregunta.

    **Cada motivo lleva su denominador y el nombre de su población**: "11 de 31
    días de [2025-01-01, 2025-01-31]", nunca "11".

    Qué rama puede alcanzar cada llamante, dicho en voz alta:

        rama                     barrer              --completitud
        fallos de la pasada      sí, redundante      no: `_main` la fija a 0
        dias != dias_pedidos     sí: cliente parado  no: `_main` las iguala
        nunca_intentados         sí                  sí
        incompletos              sí                  sí
        fallidos (del libro)     sí                  sí
        sin_respaldo_en_l0       sí                  sí
        guarda de cierre         no con estas seis   no

    **La redundancia de la primera es deliberada**: es redundante por
    pertenencia --todo día que falló pasó por el libro-- pero dice otra cosa, lo
    que rompió ESTA invocación frente a lo que consta roto de pasadas
    anteriores. Sobre un mes, ésa es la pregunta que separa "qué acabo de
    romper" de "qué está roto".
    """
    completitud = resumen["completitud"]
    total = completitud["dias_pedidos"]
    rango = f"[{completitud['desde']}, {completitud['hasta']}]"
    motivos: list[str] = []

    if resumen["fallos"]:
        motivos.append(
            f"{resumen['fallos']} de {resumen['dias']} días recorridos "
            f"fallaron: {', '.join(resumen['ventanas_con_fallo'])}"
        )
    if resumen["dias"] != resumen["dias_pedidos"]:
        motivos.append(
            f"el barrido recorrió {resumen['dias']} días de los "
            f"{resumen['dias_pedidos']} del rango pedido"
        )
    if completitud["nunca_intentados"]:
        tramos = ", ".join(
            desde if desde == hasta else f"{desde}..{hasta}"
            for desde, hasta in completitud["tramos_nunca_intentados"]
        )
        motivos.append(
            f"{completitud['nunca_intentados']} de los {total} días de "
            f"{rango} no se han intentado nunca: {tramos}"
        )
    if completitud["incompletos"]:
        motivos.append(
            f"{completitud['incompletos']} de los {total} días de {rango} "
            f"constan incompletos en el libro (el sumario declaró anuncios "
            f"que no están en L0): "
            f"{', '.join(completitud['ventanas_incompletas'])}"
        )
    # Los fallidos DEL RANGO, que no son los de `resumen["fallos"]`.
    if completitud["fallidos"]:
        motivos.append(
            f"{completitud['fallidos']} de los {total} días de {rango} "
            f"constan fallidos en el libro: "
            f"{', '.join(completitud['ventanas_fallidas'])}"
        )
    if completitud["sin_respaldo_en_l0"]:
        motivos.append(
            f"{completitud['sin_respaldo_en_l0']} de los {total} días de "
            f"{rango} {MOTIVO_SIN_RESPALDO}: "
            f"{', '.join(completitud['ventanas_sin_respaldo_en_l0'])}"
        )
    # La guarda de cierre: que `completo` sea falso y no haya ni un motivo
    # sería un bug de esta función -- salida cero sobre un rango que la
    # consulta acaba de declarar incompleto. No se puede provocar con las
    # seis ramas de hoy; está para que una rama nueva no se cuele en
    # silencio.
    if not completitud["completo"] and not motivos:
        motivos.append(
            f"el rango {rango} no está {COBERTURA}: "
            f"{completitud['completos']} completos, {completitud['sin_5a']} "
            f"sin sección 5A y {completitud['sin_edicion']} sin edición de "
            f"{total}"
        )
    return motivos


#: El nombre de antes de O1, que siguen usando `_main` y los tests: la
#: función se hizo pública para `comandos/cola.py` (decide `completar` o
#: `fallar` con ella) y el alias evita mover nada más.
_motivos_de_salida = motivos_de_salida


def barrer(
    conn: psycopg.Connection,
    cliente: Cliente,
    *,
    desde: date,
    hasta: date,
    re_observar: bool = False,
    al_completar: Callable[[ResultadoDia], None] | None = None,
) -> dict:
    """Barre `[desde, hasta]` día a día y devuelve el resumen.

    Precondición: `conn.autocommit` False; lanza `ValueError` si no.
    Transacción: cada día confirma la suya, el día que falla la deshace, y al
    terminar deja la conexión sin transacción en curso.

    **Una fila por día y por pasada** -- o ninguna sentencia y `sin_cambios` si
    el día dice lo mismo que la última vez. Esa idempotencia es de
    `registrar_observacion` y este barrido depende de ella: sin ella, un mes
    re-barrido cinco veces tendría 155 filas describiendo 31 hechos.

    El resumen reparte los días por desenlace (`completos`, `incompletos`,
    `sin_5a`, `sin_edicion`, `fallos`), cuenta `omitidos` --los anuncios que
    ya estaban en disco y no se le volvieron a pedir al BOE, que es la
    factura que esta pasada NO le pasó a un servicio público-- y lleva
    `dias`, `ventanas_con_fallo` y cuatro claves que **no dependen del
    bucle**:

    - `desde` / `hasta`: el rango, en ISO. `{'dias': 20}` no dice qué 20.
    - `dias_pedidos`: el denominador, contado sobre `dias_del_rango`.
    - `completitud`: el reparto del rango **releído del libro y de L0**
      cuando el bucle ha terminado. Es lo único del resumen que puede
      contradecir a los contadores, y por eso lo único que sirve para decidir
      la salida.

    `re_observar` se **reenvía** a `recoger_dia` y no se decide aquí (D9-4):
    saltarse lo que ya está en disco es conocimiento de `documentos_integros` y
    vive una capa más abajo. Por defecto se salta, que es lo correcto para un
    rango histórico cerrado y lo discutible para uno reciente -- de ahí la
    puerta explícita.

    `al_completar(resultado)` se llama **después** del commit de cada día: lo
    que se informa es lo que ya es duradero, y un informe emitido sólo al
    devolver se lo lleva por delante la excepción.

    Con el cliente parado (`Cliente.parada`, un bloqueo del WAF o su tope)
    el bucle sale tras anotar ese día: los que quedan no tienen fila y
    `completitud` los cuenta como nunca intentados.

    **Un día que falla no tumba el barrido** pero tampoco desaparece: se anota
    como `fallo` con su diagnóstico y el CLI sale distinto de cero.
    `SumarioIlegible` sí lo tumba, a propósito (D9-5): lo ya anotado queda
    anotado y el rango se para en vez de anotar treinta veces el mismo cambio
    de esquema.
    """
    if conn.autocommit:
        raise ValueError(
            "barrer necesita una conexión con autocommit=False: el barrido "
            "deshace la transacción del día que falla para que el siguiente "
            "pueda escribir su fila, y con autocommit=True no hay "
            "transacción que deshacer"
        )
    dias = dias_del_rango(desde, hasta)

    # Los contadores y la lista de fallos, aparte y con su tipo, mientras el
    # bucle los mueve; el resumen que mezcla los dos se compone al terminar.
    contadores: dict[str, int] = {
        "dias": 0,
        "completos": 0,
        "incompletos": 0,
        "sin_5a": 0,
        "sin_edicion": 0,
        "fallos": 0,
        "omitidos": 0,
    }
    ventanas_con_fallo: list[str] = []

    for dia in dias:
        empieza = time.monotonic()
        resultado = _observar_dia(conn, cliente, dia, re_observar=re_observar)
        # Deliberadamente **fuera** de cualquier `except`: si anotar falla, el
        # barrido se cae. `_observar_dia` ya convirtió en `ResultadoDia` todo lo
        # que la fuente puede hacer mal, así que lo único que queda aquí es que
        # la fila no case con lo que la tabla acepta -- un bug nuestro, y
        # tragarlo daría un barrido que sigue sin dejar constancia de nada.
        estado = obs.registrar_observacion(
            conn,
            ventana=resultado.ventana,
            desenlace=resultado.desenlace,
            sumario_id=resultado.sumario_id,
            declarados=resultado.declarados,
            almacenados=resultado.almacenados,
            error=resultado.error,
        )
        resultado = resultado._replace(estado=estado)

        contadores["dias"] += 1
        contadores[_CONTADOR[resultado.desenlace]] += 1
        contadores["omitidos"] += resultado.omitidos
        if resultado.desenlace == obs.DESENLACE_FALLO:
            ventanas_con_fallo.append(resultado.ventana)
        log.log(
            logging.WARNING if resultado.desenlace in (obs.DESENLACE_FALLO,
                                                       obs.DESENLACE_INCOMPLETO)
            else logging.INFO,
            "barrido.dia",
            extra={"campos": {"fuente": "boe", **resultado._asdict(),
                              "segundos": round(time.monotonic() - empieza, 3)}})
        if al_completar is not None:
            al_completar(resultado)
        # Después de anotar el día: con el cliente parado (un bloqueo del WAF o
        # su tope), cada día que quedara pediría en balde y dejaría en el libro
        # una fila `ClienteParado`. El resto del rango queda sin intentar, y
        # `motivos_de_salida` lo dice por la rama `dias != dias_pedidos`.
        if cliente.parada is not None:
            break  # el cliente se paró: lo que queda del rango, sin pedir

    # El denominador se cuenta sobre el calendario, no sobre las vueltas del
    # bucle: si el bucle dejara de cubrir su rango, `dias` y `dias_pedidos` se
    # separarían y `_motivos_de_salida` lo convertiría en salida distinta de 0.
    resumen: dict[str, object] = {**contadores, "ventanas_con_fallo": ventanas_con_fallo}
    resumen["desde"] = desde.isoformat()
    resumen["hasta"] = hasta.isoformat()
    resumen["dias_pedidos"] = len(dias)
    # Releído del libro y de L0, no copiado de los contadores de arriba: una
    # cifra que se comprueba a sí misma no comprueba nada.
    completitud = completitud_del_rango(conn, desde=desde, hasta=hasta)
    resumen["completitud"] = completitud
    completo = bool(completitud["completo"])
    log.log(logging.INFO if completo else logging.WARNING, "barrido.rango",
            extra={"campos": {"fuente": "boe", **resumen}})
    # La lectura de completitud deja una transacción abierta (es del
    # llamante, y ni `cobertura_del_rango` ni `documentos_de` la cierran).
    conn.rollback()
    return resumen


def _informar(resultado: ResultadoDia) -> None:
    """Una línea por día, según se confirma.

    Cada desenlace se dice con su frase y ninguna puede leerse como otra: el
    día sin edición no nombra la 5A --no hay sección que echar en falta en una
    edición que no existe-- y el día sin 5A nombra el cero con su contexto.
    """
    if resultado.desenlace == obs.DESENLACE_FALLO:
        print(f"{resultado.ventana}: FALLO -- {resultado.error}")
        return
    if resultado.desenlace == obs.DESENLACE_SIN_EDICION:
        print(f"{resultado.ventana}: sin edición (404 observado, no supuesto)")
        return
    if resultado.desenlace == obs.DESENLACE_SIN_5A:
        print(
            f"{resultado.ventana}: edición publicada sin sección 5A: "
            f"0 anuncios de contratación declarados"
        )
        return
    omitidos = (
        f", {resultado.omitidos} ya estaban en disco" if resultado.omitidos else ""
    )
    print(
        f"{resultado.ventana}: {resultado.desenlace} "
        f"({resultado.almacenados} de {resultado.declarados} anuncios "
        f"declarados{omitidos})"
    )


def _informar_completitud(completitud: dict) -> None:
    """El parte del RANGO, con su denominador en cada línea.

    Toda cifra publicada lleva su denominador y el nombre de su población.
    "24" no es un resultado; "24 de 31 días de [2025-01-01, 2025-01-31]" sí. Y
    el nombre de la población de la cobertura es
    `COBERTURA` entero, con su salvedad dentro: no hay segundo testigo del
    sumario, así que esto no puede decir "completo" a secas sin afirmar algo
    que no ha comprobado nadie.
    """
    total = completitud["dias_pedidos"]
    print(
        f"completitud de [{completitud['desde']}, {completitud['hasta']}] "
        f"-- {total} días:"
    )
    for clave, nombre in (
        ("completos", f"días cuyo desenlace es «{COBERTURA}»"),
        ("sin_5a", "con edición y sin sección 5A (0 anuncios declarados)"),
        ("sin_edicion", "sin edición (404 observado, no supuesto)"),
        ("incompletos", "incompletos (el sumario declaró anuncios que faltan)"),
        ("fallidos", "fallidos"),
        ("sin_respaldo_en_l0", MOTIVO_SIN_RESPALDO),
        ("nunca_intentados", "NUNCA INTENTADOS (no hay fila en el libro)"),
    ):
        print(f"  {completitud[clave]:>6} de {total}  {nombre}")
    for desde, hasta in completitud["tramos_nunca_intentados"]:
        print(f"  sin intentar: {desde} .. {hasta}")
    print(f"  {COBERTURA}: {completitud['completo']}")


def _main() -> None:
    """Punto de entrada: aplica las migraciones pendientes y barre un rango
    de días del BOE contra la base configurada en `BOE_AGENT_DSN`. Antes de
    aplicar toma el cerrojo de corrida; si otra corrida lo tiene, el comando
    sale con 3 (`registro.correr`).

    Un script, no un CLI: sin argparse. Las dos fechas van en ISO y son
    explícitas a propósito -- no hay "ventana activa" implícita. Las banderas se
    comparan **enteras** y no por prefijo: `--reobservar` mal escrita tiene que
    enseñar el uso y sobre todo no puede caer en silencio en el camino que
    salta, que es el que gasta menos y miente más si nadie lo pidió.

    **`--completitud` es de sólo lectura, y eso incluye no aplicar
    migraciones**: lo que necesita de la base lo comprueba con `exigir_tablas`.
    Aplicarlas convertiría una pregunta en la acción más irreversible del
    proyecto -- los checksums cubren el fichero entero, comentarios incluidos.

    **Exporta `BOE_AGENT_DSN`**: no hay valor por defecto, y la base de
    desarrollo escucha en el 5433.
    """
    modo_completitud = len(sys.argv) == 4 and sys.argv[1] == "--completitud"
    re_observar = len(sys.argv) == 4 and sys.argv[1] == "--re-observar"
    if not (modo_completitud or re_observar) and len(sys.argv) != 3:
        raise SystemExit(
            "uso: python -m boe_agent.comandos.barrido_boe AAAA-MM-DD AAAA-MM-DD\n"
            "     python -m boe_agent.comandos.barrido_boe --re-observar "
            "AAAA-MM-DD AAAA-MM-DD\n"
            "     python -m boe_agent.comandos.barrido_boe --completitud "
            "AAAA-MM-DD AAAA-MM-DD\n"
            "  (--re-observar vuelve a pedirle al BOE los anuncios que ya"
            " están en disco; --completitud no barre nada, no aplica"
            " migraciones y cuesta cero peticiones;"
            " exporta BOE_AGENT_DSN: no hay valor por defecto, y la"
            " base de desarrollo escucha en 5433)"
        )
    desde = date.fromisoformat(sys.argv[-2])
    hasta = date.fromisoformat(sys.argv[-1])

    conn = conectar() if modo_completitud else abrir()
    try:
        if modo_completitud:
            # Aquí NO se llama a `aplicar`, y ese hueco es el punto: lo que
            # hace falta para contestar se comprueba, no se fabrica.
            try:
                exigir_tablas(conn, TABLAS_DE_COMPLETITUD)
            except EsquemaIncompleto as falta:
                raise SystemExit(str(falta)) from falta
            completitud = completitud_del_rango(conn, desde=desde, hasta=hasta)
            conn.rollback()
            _informar_completitud(completitud)
            motivos = _motivos_de_salida(
                {
                    "dias": completitud["dias_pedidos"],
                    "dias_pedidos": completitud["dias_pedidos"],
                    "fallos": 0,
                    "ventanas_con_fallo": [],
                    "completitud": completitud,
                }
            )
        else:
            # La conexión del modo que barre vino de `abrir`, que tomó el
            # cerrojo de corrida y aplicó las migraciones pendientes: va a
            # escribir en L0 y en el libro, así que el esquema que necesita es
            # suyo de crear. La asimetría con la rama de arriba es el punto.
            with Cliente() as cliente:
                resumen = barrer(
                    conn, cliente, desde=desde, hasta=hasta,
                    re_observar=re_observar, al_completar=_informar,
                )
            print({c: v for c, v in resumen.items() if c != "completitud"})
            _informar_completitud(resumen["completitud"])
            motivos = _motivos_de_salida(resumen)
    finally:
        conn.close()

    if motivos:
        raise SystemExit("; ".join(motivos))


if __name__ == "__main__":
    from boe_agent.comandos import registro

    registro.correr("barrido_boe", _main, argumentos=sys.argv[1:])
