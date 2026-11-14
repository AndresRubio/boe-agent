"""Los avisos de una corrida de la tubería: sus claves estables, cuáles son
nuevos y el texto de `aviso.txt`.

Capa `comandos/`. No es un punto de entrada: lo usa `comandos/tuberia.py`, que
lee la base y pasa aquí las filas. Todo lo de este módulo es una función pura
de lo que recibe, sin base y sin red, y se prueba sin Postgres.

Por qué aparte de `tuberia`: las reglas de qué es un aviso y cuándo es nuevo
son las que el dueño lee cada mañana, y viven mejor juntas y probadas por
separado que repartidas entre los pasos de la corrida (diseño T2, DT2-11).

Una clave es nueva así (diseño T2 §2.6): una causa de cuarentena, cuando su
`CausaAbierta.nueva` es cierta (una causa vista, resuelta y vuelta no lo es);
cualquier otra, cuando no estaba en los avisos de la corrida anterior no
rechazada (`corridas.avisos_anteriores`).

Invariantes:
- Una clave no lleva datos de una persona: nombra un día, una clase, una
  causa de cuarentena (BDNS con su `detalle` cuando es el nombre de un campo
  sin cinco cifras seguidas, y si no con una huella del `detalle`; el BOE sin
  él, que puede llevar un NIF), el NIF de un órgano o de un organismo `Q`, o
  los niveles de un convocante (diseño T2 §2.1).
- Ni las claves ni el texto de `aviso.txt` llevan el mensaje de una excepción:
  sólo su clase.

Spec: `docs/superpowers/specs/2026-11-12-unidad-t2-tuberia-mac-design.md`
(§2.6, la tabla de avisos y el paso 13; §11, puntos 7, 8 y 13).
"""

import hashlib
import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

# Un módulo de `comandos/` importa aquí a dos comandos hermanos, como
# `tuberia` importa a `cola`: `AGENTS.md` prohíbe que alguien de DEBAJO importe
# `comandos/`. `cola` aporta `clase_del_error`, la única lectura de la clase de
# un `ultimo_error`; `fuentes_de_corrida`, el prefijo de los incoherentes de
# cada fuente.
from boe_agent.comandos import cola
from boe_agent.comandos.fuentes_de_corrida import BDNS, BOE, POR_NOMBRE
from boe_agent.db import cola as db_cola
from boe_agent.db import concesiones_versionadas, contratos, corridas
from boe_agent.db.entidades import OrganismoSinTipo

#: El largo máximo de `aviso.txt`: cabe en una notificación del sistema.
LARGO_DEL_AVISO = 400

#: Las corridas seguidas paradas en el mismo día que hacen una parada
#: repetida: ésta y las dos anteriores (diseño T2 §11, punto 13).
CORRIDAS_DE_UNA_PARADA_REPETIDA = 3

#: Los días cerrados con la misma clase que hacen unos fallos en serie.
MINIMO_DE_FALLOS_EN_SERIE = 2

#: Un `detalle` de cuarentena de BDNS que es el nombre de un campo
#: (`codConcesion`, `instrumento`) y puede ir tal cual en una clave.
_DETALLE_QUE_ES_UN_CAMPO = re.compile(r"[A-Za-z_][A-Za-z0-9_.]{0,59}")

#: Cinco cifras seguidas: con ellas un `detalle` que parece un campo puede ser
#: un identificador, como el NIE `X1234567L`, y va como huella.
_CIFRAS_DE_UN_IDENTIFICADOR = re.compile(r"[0-9]{5}")

#: Los caracteres de la huella de un `detalle` que no es un campo.
LARGO_DE_LA_HUELLA = 8


@dataclass(frozen=True)
class Aviso:
    """Un asunto para el dueño, por su clave estable (diseño T2 §2.6), y si es
    nuevo."""

    clave: str
    nuevo: bool


def detalle_de_la_clave(detalle: str) -> str:
    """`detalle` tal cual si es el nombre de un campo sin cinco cifras
    seguidas; si no, los `LARGO_DE_LA_HUELLA` primeros caracteres
    hexadecimales de su sha256.

    Por qué: la mayoría de los `detalle` de BDNS nombran un campo, pero alguno
    lleva un valor (`id_persona vale N`) o, en el rechazo del almacén, el
    mensaje de PostgreSQL. La huella es estable: el mismo `detalle` da la misma
    clave en cada corrida, así que la regla de lo nuevo sigue valiendo."""
    if (_DETALLE_QUE_ES_UN_CAMPO.fullmatch(detalle)
            and not _CIFRAS_DE_UN_IDENTIFICADOR.search(detalle)):
        return detalle
    return hashlib.sha256(detalle.encode("utf-8")).hexdigest()[:LARGO_DE_LA_HUELLA]


def cuarentenas_bdns(causas: Iterable[concesiones_versionadas.CausaAbierta]) -> dict[str, bool]:
    """`cuarentena:bdns:<invariante>:<detalle>` de cada causa abierta, con su
    `nueva`; el `detalle` pasa por `detalle_de_la_clave`."""
    return {
        f"cuarentena:bdns:{c.invariante}:{detalle_de_la_clave(c.detalle)}": c.nueva
        for c in causas
    }


def cuarentenas_boe(causas: Iterable[contratos.CausaAbierta]) -> dict[str, bool]:
    """`cuarentena:boe:<invariante>` de cada causa abierta, con su `nueva`.

    Por qué sin `detalle`: el de un anuncio del BOE es una frase que puede
    llevar un NIF (diseño T1 §1.11), y `causas_abiertas` ya agrupa sin él."""
    return {f"cuarentena:boe:{c.invariante}": c.nueva for c in causas}


def organos_incoherentes(incoherentes: Iterable[tuple[str, tuple[str, ...]]]) -> set[str]:
    """`organo_incoherente:<nif>` de cada órgano de `ResultadoOrganos.incoherentes`."""
    return {f"{BOE.prefijo_de_incoherentes}{nif}" for nif, _codigos in incoherentes}


def convocantes_incoherentes(incoherentes: Iterable[tuple[str, tuple[str, ...]]]) -> set[str]:
    """`convocante_incoherente:<niveles>` de cada convocante de
    `ResultadoConvocantes.incoherentes`."""
    return {f"{BDNS.prefijo_de_incoherentes}{niveles}" for niveles, _codigos in incoherentes}


def incoherentes_anteriores(fuente: str, anteriores: Iterable[str]) -> set[str]:
    """Las claves de incoherentes de `fuente` (convocantes de BDNS, órganos del
    BOE) que estaban en `anteriores`. Las repite una corrida cuyo recomputo de
    esa dimensión no corrió: no sabe nada nuevo de ellas, y callarlas las haría
    volver como nuevas el día siguiente."""
    prefijo = POR_NOMBRE[fuente].prefijo_de_incoherentes
    return {clave for clave in anteriores if clave.startswith(prefijo)}


def q_sin_clasificar(organismos: Iterable[OrganismoSinTipo], fuera: frozenset[str]) -> set[str]:
    """`q_sin_clasificar:<nif>` de cada organismo `Q` sin tipo que no está en
    `fuera` (`tipo_entidad.organismos_fuera()`).

    Por qué se apartan: son los `Q` que alguien ya miró y dejó fuera a
    propósito, porque su nombre no dice qué clase de entidad son; avisar de
    ellos cada mañana sería avisar de lo decidido."""
    return {f"q_sin_clasificar:{o.nif}" for o in organismos if o.nif not in fuera}


def dead_letter(fuente: str, filas: Iterable[db_cola.FilaAbierta]) -> set[str]:
    """`dead_letter:<fuente>:<ventana>` de cada fila en `dead_letter`."""
    return {
        f"dead_letter:{fuente}:{fila.ventana}"
        for fila in filas
        if fila.estado == db_cola.ESTADO_DEAD_LETTER
    }


def parada_repetida(fuente: str, dia_parado: str | None,
                    anteriores: Sequence[str | None]) -> set[str]:
    """`parada_repetida:<fuente>:<dia>` si esta corrida paró la fuente en
    `dia_parado` y las dos filas anteriores de la fuente (`anteriores`, de
    `corridas.paradas_recientes`, la más nueva primero) pararon en el mismo
    día (diseño T2 §11, punto 13)."""
    previas = CORRIDAS_DE_UNA_PARADA_REPETIDA - 1
    if dia_parado is None or len(anteriores) < previas:
        return set()
    if all(dia == dia_parado for dia in anteriores[:previas]):
        return {f"parada_repetida:{fuente}:{dia_parado}"}
    return set()


def fallos_en_serie(fuente: str, errores: Iterable[str | None]) -> set[str]:
    """`fallos_en_serie:<fuente>:<Clase>` de cada clase que cerró al menos
    `MINIMO_DE_FALLOS_EN_SERIE` días `fallido` o `dead_letter` en las pasadas
    de esta corrida. `errores` son los `ultimo_error` de esos días; de cada uno
    sólo cuenta la clase (`cola.clase_del_error`)."""
    clases = Counter(cola.clase_del_error(error) for error in errores)
    return {
        f"fallos_en_serie:{fuente}:{clase}"
        for clase, dias in clases.items()
        if clase and dias >= MINIMO_DE_FALLOS_EN_SERIE
    }


def sin_proyectar(fuente: str, dias: Iterable[str]) -> set[str]:
    """`sin_proyectar:<fuente>:<dia>` de cada día que la corrida deja por
    proyectar."""
    return {f"sin_proyectar:{fuente}:{dia}" for dia in dias}


def parada_dura(fuente: str, clase: str) -> str:
    """`parada_dura:<fuente>:<Clase>` (diseño T2 §11, punto 7)."""
    return f"parada_dura:{fuente}:{clase}"


def paso_fallido(fuente: str, paso: str, clase: str) -> str:
    """`paso_fallido:<fuente>:<paso>:<Clase>` (diseño T2 §11, punto 7)."""
    return f"paso_fallido:{fuente}:{paso}:{clase}"


def menguada(libro: str) -> str:
    """`menguada:<libro>`: la puerta encontró menos filas vigentes en el libro
    de las que explican sus lápidas o retiradas (§11, punto 7)."""
    return f"menguada:{libro}"


def taxonomias(clase: str) -> str:
    """`taxonomias:<Clase>`: la carga semanal de las taxonomías falló (§11,
    punto 6)."""
    return f"taxonomias:{clase}"


def copia(clase: str) -> str:
    """`copia:<Clase>`: la copia de seguridad de 5433 falló y la corrida acabó
    antes de escribir nada más (diseño T2 §2.6, paso 3)."""
    return f"copia:{clase}"


def reparacion(clase: str) -> str:
    """`reparacion:<Clase>`: deshacer en la copia local un cambio a medias
    falló (diseño T2 §11, punto 31)."""
    return f"reparacion:{clase}"


def copia_local_parada() -> str:
    """`copia_local_parada`: nada aceptó la conexión TCP en el host y el puerto
    de la copia local (5434) en el paso 2b (diseño T2 §11, punto 40).

    Por qué un aviso y no sólo una línea: un DSN con `localhost:5434` dentro del
    contenedor, o un puerto mal escrito, se lee igual que una copia que el dueño
    paró, y sin aviso la copia no se refrescaría nunca y nadie lo sabría. Es
    nuevo sólo cuando la corrida anterior no lo tenía: una parada avisa una
    vez, no cada día."""
    return "copia_local_parada"


def publicacion(destino: str, clase: str) -> str:
    """`publicacion:<destino>:<Clase>`: publicar en `destino` (`volcado` o
    `copia_local`) falló (diseño T2 §11, punto 27)."""
    return f"publicacion:{destino}:{clase}"


def con_nuevos(avisos: Iterable[Aviso], claves: Iterable[str]) -> tuple[Aviso, ...]:
    """`avisos` más cada una de `claves` como nueva, ordenados por clave.

    Por qué siempre nuevas: son los fallos de la copia local y del volcado de
    la demo, que dejan la salida en 1 cada día que se repiten; un aviso que
    callara al segundo día con la salida aún en 1 escondería que la demo sigue
    sin publicarse. El diseño lo pide para la publicación (T2 §11, punto 27);
    la reparación sigue la misma regla por el mismo motivo."""
    todos = {aviso.clave: aviso.nuevo for aviso in avisos}
    todos.update(dict.fromkeys(claves, True))
    return tuple(Aviso(clave, todos[clave]) for clave in sorted(todos))


def componer(cuarentenas: Mapping[str, bool], otras: Iterable[str],
             anteriores: frozenset[str]) -> tuple[Aviso, ...]:
    """Los avisos de la corrida, ordenados por clave. Una de `cuarentenas` es
    nueva según su `nueva`; una de `otras`, si no está en `anteriores`."""
    avisos = {clave: nueva for clave, nueva in cuarentenas.items()}
    for clave in otras:
        avisos[clave] = clave not in anteriores
    return tuple(Aviso(clave, avisos[clave]) for clave in sorted(avisos))


def texto(corrida_id: int | None, resultado: str, avisos: Sequence[Aviso]) -> str:
    """El texto de `aviso.txt`: vacío cuando la corrida quedó `al_dia` y
    ningún aviso es nuevo; si no, un párrafo de `LARGO_DEL_AVISO` caracteres a
    lo sumo con la corrida, su resultado y las claves nuevas que quepan.

    Por qué sólo las nuevas: el envoltorio publica este texto como
    notificación, y una que repite lo de ayer se deja de leer (DT2-11)."""
    nuevas = [a.clave for a in avisos if a.nuevo]
    if resultado == corridas.AL_DIA and not nuevas:
        return ""
    numero = "sin fila" if corrida_id is None else str(corrida_id)
    cuantos = "1 aviso nuevo" if len(nuevas) == 1 else f"{len(nuevas)} avisos nuevos"
    cabeza = f"boe-agent: corrida {numero} {resultado}; {cuantos}"
    if not nuevas:
        return f"{cabeza}."
    entero = f"{cabeza}: {', '.join(nuevas)}."
    if len(entero) <= LARGO_DEL_AVISO:
        return entero
    for cuantas in range(len(nuevas) - 1, 0, -1):
        recortado = f"{cabeza}: {', '.join(nuevas[:cuantas])} y {len(nuevas) - cuantas} más."
        if len(recortado) <= LARGO_DEL_AVISO:
            return recortado
    return f"{cabeza}; la lista está en el informe de la corrida."


def texto_sin_terminar(motivo: str) -> str:
    """El texto de `aviso.txt` de una corrida que no terminó, por `motivo` (la
    clase de la excepción, o la clase y el SQLSTATE de un `psycopg.Error`).

    No dice si la corrida llegó a escribir su fila: una excepción después de
    `registrar` (al escribir el informe, por ejemplo) la deja escrita, y una
    anterior no. La tabla `corrida` lo dice.

    Por qué existe: sin él el envoltorio publicaría el aviso de la corrida
    anterior, vacío si aquélla quedó al día, y el dueño no sabría nada."""
    return (
        f"boe-agent: una corrida no terminó, acabó por {motivo}; la tabla corrida "
        f"dice si llegó a escribir su fila y el registro, dónde."
    )
