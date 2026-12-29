"""La sustitución de personas físicas en las fixturas del BOE: un sitio.

**Un fichero versionado en git es persistencia**, y el repositorio *puede
hacerse público* (`tests/fixtures/README.md`). La decisión D7-7, tomada por
el propietario el 2026-09-16, dice que **toda persona física se fabrica
antes de que una fixtura del BOE llegue a git** -- adjudicatarios y línea de
firma-- aunque el BOE sí las conserve en `l0_documentos`, que es la mitad de
la regla que el §6 de `PROGRESS.md` no estrecha.

Vive en su propio módulo, y no dentro del script de captura, por el mismo
motivo que `guarda_persona_fisica`: lo usan el script que escribe y el test
que comprueba lo escrito. Dos copias se comportan igual hasta el día en que
divergen, que es el día en que se comitea a una persona.

## Qué se sustituye, y por qué no se intenta clasificar

`05-scope-rules.md` dice que **la distinción autónomo/sociedad no se puede
hacer** desde lo que la fuente publica. Así que esto no clasifica: en los
campos que pueden llevar una persona, **fabrica todo**, sociedades incluidas.
Fabricar de más cuesta una fixtura menos literal; fabricar de menos cuesta
comitear a una persona. El valor por defecto es fabricar, igual que el corte
3 de la guarda de BDNS.

Con una excepción, el domicilio: se fabrica sólo el que va con un NIF
enmascarado, que es la marca con la que el propio BOE dice que ahí hay una
persona física. El de una sociedad es un dato de registro, y se queda.

Cuatro carriers, los tres primeros medidos sobre los cuatro días cacheados el
2026-09-16:

1. **La línea de firma del anuncio.** `<p class="parrafo_2">` al final de
   `<texto>`: `<lugar>, <fecha>.- <cargo>, <NOMBRE>.` Medida en el anuncio
   del §4.2: lleva el nombre de quien firma.
2. **Los adjudicatarios.** `<dd>` bajo un `<dt>` que nombra adjudicatario o
   contratista. Sólo los hay en anuncios de *formalización*; los de
   *licitación* no tienen ninguno, que es por lo que el anuncio con el que
   se probó esto no bastaba por sí solo.
3. **Los títulos del sumario.** El conductor guarda el sumario **entero**,
   no sólo su 5A, y la sección 2A (*Nombramientos*) lleva nombres: 10 de 16
   títulos del 2025-03-12. La 5A no lleva ninguno. El plan de la tarea 7 no
   tenía este carrier; se añadió el 2026-09-16 al medirlo.
4. **El domicilio de un adjudicatario con el NIF enmascarado**: su calle, su
   localidad y su código postal. El país se queda.

## Las formas se conservan; las identidades no

Un nombre fabricado mantiene la **forma** del que sustituye --tres tokens
capitalizados para una persona, razón social con forma jurídica para una
entidad-- para que la unidad 8 pueda escribir tests de parseo que signifiquen
algo. Lo que no conserva es a nadie.

Y es **determinista**: el mismo cuerpo de entrada da el mismo de salida, así
que recapturar no produce un diff espurio y el criterio 9 (identidad de bytes
a tres bandas) se sostiene sobre lo almacenado.

Sin dependencias fuera de la librería estándar y de `boe_agent.dominio`.
"""

from __future__ import annotations

import re
from collections.abc import Callable

from boe_agent.dominio.mascara import contiene_mascara

#: Tratamientos con los que el BOE introduce a una persona física en un
#: título. Medidos sobre los cuatro días cacheados: los cinco aparecen.
TRATAMIENTOS = r"(?:don|doña|D\.ª|Dña\.|D\.)"

#: `don Juan Carlos Pérez de la Fuente` -- tokens capitalizados, admitiendo
#: las partículas en minúscula que llevan los apellidos españoles.
_NOMBRE = r"(?:[A-ZÁÉÍÓÚÑÜ][\wÁÉÍÓÚÑÜáéíóúñü'’-]*|de|del|la|las|los|y|i)"
PATRON_PERSONA = re.compile(
    rf"\b({TRATAMIENTOS})\s+((?:{_NOMBRE})(?:\s+{_NOMBRE}){{0,5}})",
    re.UNICODE,
)

#: La línea de firma: `Madrid, 6 de marzo de 2025.- <cargo>, <NOMBRE>.`
#: Se sustituye **el último segmento**, que es el nombre; el cargo se queda,
#: porque es información del órgano y no de la persona.
PATRON_FIRMA = re.compile(
    r"(\.-\s*[^<]*?,\s*)([^,<]+?)(\.\s*)$",
    re.UNICODE,
)

#: El `<dt>` que **encabeza** el bloque de adjudicatarios. Es un encabezado,
#: no un par: su `<dd>` contiene un `<dl>` anidado, y los nombres están ahí
#: dentro.
#:
#: **La primera versión de esto casó cero veces sobre 47 anuncios**, y no
#: porque no hubiera adjudicatarios --hay 26 bloques-- sino porque exigía la
#: palabra y el `<dd>` en el mismo par. La palabra está en el padre
#: (`12. Adjudicatarios:`) y el nombre en el hijo (`12.1) Nombre:`).
#:
#: Y no vale el número: medido sobre lo capturado, `12.` es
#: *Adjudicatarios* en 26 anuncios y *Tipo de procedimiento* en 14. Es
#: literalmente el aviso que encabeza `03-api-boe.md` --"Field numbers are
#: not a schema"-- y la primera versión de este fichero cayó en él.
PATRON_ENCABEZADO_ADJUDICATARIOS = re.compile(
    r"<dt>[^<]*(?:djudicatari|ontratista|mpresa adjudicad)[^<]*</dt>\s*<dd>",
    re.IGNORECASE | re.UNICODE,
)

#: Dentro de ese bloque, el par que lleva el nombre.
PATRON_NOMBRE = re.compile(
    r"(<dt>[^<]*Nombre:\s*</dt>\s*<dd>)([^<]*)(</dd>)", re.UNICODE
)

#: Un adjudicatario dentro del bloque: de su `Nombre:` al del siguiente, o al
#: final. Un anuncio con lotes trae varios seguidos.
PATRON_ADJUDICATARIO = re.compile(r"<dt>[^<]*Nombre:(?:(?!<dt>[^<]*Nombre:).)*", re.DOTALL)

#: Los campos de un domicilio, sin el punto final que lleva cada valor.
PATRON_DOMICILIO = re.compile(
    r"(<dt>[^<]*(Dirección|Localidad|Código postal):\s*</dt>\s*<dd>)([^<]*?)(\.?\s*</dd>)",
    re.UNICODE,
)


def _bloque_tras(xml: str, fin_dd_abierto: int) -> int:
    """El índice donde cierra el `<dd>` que empieza en `fin_dd_abierto`.

    Se cuenta la profundidad en vez de usar un `.*?`: el bloque de
    adjudicatarios contiene `<dd>` anidados, y un no-voraz cerraría en el
    primero de dentro, recortando el bloque justo antes de los nombres.
    """
    profundidad = 1
    for m in re.finditer(r"</?dd\b[^>]*>", xml[fin_dd_abierto:]):
        profundidad += -1 if m.group(0).startswith("</") else 1
        if profundidad == 0:
            return fin_dd_abierto + m.start()
    return len(xml)



def _en_cada_bloque(xml: str, cambia: Callable[[str], str]) -> str:
    """`xml` con `cambia` aplicado a cada bloque de adjudicatarios, y sólo ahí."""
    salida, cursor = [], 0
    for m in PATRON_ENCABEZADO_ADJUDICATARIOS.finditer(xml):
        fin = _bloque_tras(xml, m.end())
        salida += [xml[cursor:m.end()], cambia(xml[m.end():fin])]
        cursor = fin
    salida.append(xml[cursor:])
    return "".join(salida)


#: Los nombres fabricados se construyen **combinatoriamente**, y no de una
#: lista corta, porque una lista corta no tiene sitio para todos.
#:
#: La primera versión tenía 6 razones sociales y las repartía con
#: `indice % 6`. Sobre el día capturado eso metió **28 adjudicatarios
#: distintos en 6 nombres**: la fixtura decía que la misma empresa se llevó
#: siete contratos ese día, que es falso sobre la fuente. Sustituir una
#: identidad por otra es el objetivo; fundir varias en una es inventar un
#: hecho, y este repositorio existe para no publicar hechos inventados.
_NOMBRES_PILA = [
    "Álvaro", "Beatriz", "Carlos", "Dolores", "Emilio",
    "Fátima", "Gonzalo", "Helena", "Ignacio", "Julia",
]
_APELLIDOS_PILA = [
    "Fabricado", "Sintético", "Supuesto", "Figurado", "Ficticio",
    "Inventado", "Simulado", "Postizo", "Aparente", "Nominal",
]
_ORDINALES = [
    "Uno", "Dos", "Tres", "Cuatro", "Cinco",
    "Seis", "Siete", "Ocho", "Nueve", "Diez",
]
_RAMOS = [
    "Suministros", "Servicios", "Construcciones", "Tecnologías",
    "Consultoría", "Ingeniería", "Montajes", "Logística",
    "Mantenimientos", "Instalaciones",
]
_FORMAS = ["S.A.", "S.L.", "S.L.U.", "S.A.U."]


def _persona(i: int) -> str:
    """Tres tokens, como los que sustituye. 100 distintos antes de repetir."""
    nombre = _NOMBRES_PILA[i % len(_NOMBRES_PILA)]
    apellido = _APELLIDOS_PILA[(i // len(_NOMBRES_PILA)) % len(_APELLIDOS_PILA)]
    return f"{nombre} {apellido} {_ORDINALES[i % len(_ORDINALES)]}"


def _entidad(i: int) -> str:
    """Razón social con forma jurídica. 400 distintas antes de repetir."""
    ramo = _RAMOS[i % len(_RAMOS)]
    ordinal = _ORDINALES[(i // len(_RAMOS)) % len(_ORDINALES)]
    forma = _FORMAS[(i // (len(_RAMOS) * len(_ORDINALES))) % len(_FORMAS)]
    return f"{ramo} Fabricados {ordinal}, {forma}"


#: Qué genera cada familia a partir de su índice. Las tres del domicilio
#: conservan la forma del campo; ningún código postal español empieza por 000.
_GENERADORES: dict[str, Callable[[int], str]] = {
    "persona": _persona,
    "entidad": _entidad,
    "Dirección": lambda i: f"Calle Fabricada {i + 1}",
    "Localidad": lambda i: f"Localidad Fabricada {i + 1}",
    "Código postal": lambda i: f"{i + 1:05d}",
}


class Sustituidor:
    """Fabrica nombres de forma determinista y cuenta lo que fabricó.

    Es una clase y no una función suelta porque el contador es el dato que
    el README tiene que publicar, y porque el determinismo exige que el
    mismo texto de entrada dé el mismo de salida: el índice se deriva del
    original, no de un contador de llamadas.
    """

    def __init__(self) -> None:
        #: `(carrier, huella) -> nombre fabricado`, para que el mismo
        #: original dé siempre el mismo sustituto dentro de una captura.
        self.asignados: dict[tuple[str, str], str] = {}
        self.cuentas: dict[str, int] = {
            "firma": 0, "adjudicatario": 0, "titulo": 0, "domicilio": 0}

    @staticmethod
    def _huella(original: str) -> str:
        """Ancla un sustituto a su original **sin escribir el original**.

        Misma razón que `huella_beneficiario` en la guarda de BDNS: la
        contabilidad tiene que poder decir "esto es lo que sustituí" sin que
        el nombre quede en ningún sitio.
        """
        import hashlib

        return hashlib.sha256(original.strip().encode("utf-8")).hexdigest()[:16]

    def _fabricar(self, carrier: str, original: str, familia: str) -> str:
        """Un original distinto, un sustituto distinto. Siempre.

        El contador es **por familia** y no global: si persona y entidad lo
        compartieran, el índice avanzaría por el trabajo de la otra y dos
        originales podrían caer en el mismo sustituto por caminos que nadie
        revisa. Y se comprueba, en vez de razonarse: dos identidades fundidas
        en una fabrican un hecho sobre la fuente.
        """
        clave = (familia, self._huella(original))
        if clave not in self.asignados:
            i = sum(1 for k in self.asignados if k[0] == familia)
            valor = _GENERADORES[familia](i)
            if valor in self.asignados.values():
                raise RuntimeError(
                    f"el generador de {familia} repitió {valor!r} con "
                    f"{i} asignados: dos identidades distintas caerían en una"
                )
            self.asignados[clave] = valor
        return self.asignados[clave]

    def persona(self, carrier: str, original: str) -> str:
        self.cuentas[carrier] += 1
        return self._fabricar(carrier, original, "persona")

    def entidad(self, carrier: str, original: str) -> str:
        self.cuentas[carrier] += 1
        return self._fabricar(carrier, original, "entidad")

    def domicilio(self, campo: str, original: str) -> str:
        self.cuentas["domicilio"] += 1
        return self._fabricar("domicilio", original, campo)

    # -- Los cuatro carriers ----------------------------------------------

    def en_titulo(self, titulo: str) -> str:
        """Todo nombre precedido de un tratamiento, fabricado."""
        return PATRON_PERSONA.sub(
            lambda m: f"{m.group(1)} {self.persona('titulo', m.group(2))}", titulo
        )

    def en_firma(self, parrafo: str) -> str:
        """El nombre del final de la línea de firma, fabricado."""
        return PATRON_FIRMA.sub(
            lambda m: f"{m.group(1)}{self.persona('firma', m.group(2))}{m.group(3)}",
            parrafo,
        )

    def en_anuncio(self, xml: str) -> str:
        """Los carriers que puede llevar un anuncio."""
        xml = self.en_domicilios(self._en_adjudicatarios(xml))
        # La firma vive en el último <p> de <texto>.
        def _firma(m: re.Match) -> str:
            return f"{m.group(1)}{self.en_firma(m.group(2))}{m.group(3)}"

        xml = re.sub(r"(<p[^>]*>)([^<]*)(</p>)", _firma, xml)
        # Y la red de seguridad: cualquier tratamiento en cualquier sitio.
        return self.en_titulo(xml)

    def _en_adjudicatarios(self, xml: str) -> str:
        """Fabrica todo `Nombre:` **dentro** del bloque de adjudicatarios.

        Todo: no se intenta distinguir sociedad de autónomo, porque
        `05-scope-rules.md` dice que desde lo que la fuente publica no se
        puede. Y la fuente lo confirma en lo capturado: dos adjudicatarios
        traen el NIF **enmascarado** (`****6603*`, la misma convención que
        BDNS), es decir, el propio BOE marcó ahí una identidad que no
        publica entera, mientras publica el nombre al lado.
        """
        return _en_cada_bloque(xml, lambda bloque: PATRON_NOMBRE.sub(
            lambda n: f"{n.group(1)}"
                      f"{self.entidad('adjudicatario', n.group(2))}"
                      f"{n.group(3)}",
            bloque,
        ))

    def en_domicilios(self, xml: str) -> str:
        """Fabrica la calle, la localidad y el código postal de cada
        adjudicatario cuyo NIF viene enmascarado; los demás quedan igual."""
        def _uno(m: re.Match) -> str:
            if not contiene_mascara(m.group(0)):
                return m.group(0)
            return PATRON_DOMICILIO.sub(
                lambda d: f"{d.group(1)}{self.domicilio(d.group(2), d.group(3))}{d.group(4)}",
                m.group(0),
            )

        return _en_cada_bloque(xml, lambda bloque: PATRON_ADJUDICATARIO.sub(_uno, bloque))

    def en_sumario(self, nodo):
        """Recorre el sumario entero fabricando todo `titulo`.

        Entero, no sólo la 5A: el conductor almacena el documento completo,
        así que la 2A viaja a git con él.
        """
        if isinstance(nodo, dict):
            return {
                k: (self.en_titulo(v) if k == "titulo" and isinstance(v, str)
                    else self.en_sumario(v))
                for k, v in nodo.items()
            }
        if isinstance(nodo, list):
            return [self.en_sumario(x) for x in nodo]
        return nodo

    def informe(self) -> str:
        total = sum(self.cuentas.values())
        detalle = ", ".join(f"{k}={v}" for k, v in sorted(self.cuentas.items()))
        return f"{total} sustituciones ({detalle}); {len(self.asignados)} originales distintos"
