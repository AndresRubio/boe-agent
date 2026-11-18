"""Comprobación de mutación: cambia un trozo del código, corre pytest y dice si
alguna prueba lo notó.

    uv run python -m tests.apoyo.mutar FICHERO VIEJO NUEVO [--ocurrencia N] \\
        [--objetivo TEXTO] -- <argumentos de pytest>
    uv run python -m tests.apoyo.mutar --lote FICHERO -- <argumentos de pytest>

Salida 0 si la mutación queda atrapada, 1 si sobrevive, 2 si la comprobación no
prueba nada; el veredicto es la última línea.

Con `--lote`, FICHERO contiene un solo literal de Python (se lee con
`ast.literal_eval`, no se ejecuta nada): una lista de dicts con las claves
`fichero`, `viejo`, `nuevo` y, opcionales, `objetivo` y `ocurrencia`, con el
sentido de las opciones de arriba. Cadenas crudas y triples comillas valen, así
que una expresión regular o un texto de varias líneas no piden escapes. Cada
entrada corre como una llamada suelta, una a una, y deja su fichero intacto. Se
imprime una línea por cada entrada que no quedó atrapada (posición desde 1,
fichero, objetivo o `-`, veredicto y motivo) y al final un resumen
`lote: N atrapadas, N sobreviven, N no prueban nada`. Salida 2 si alguna no
prueba nada, si no 1 si alguna sobrevive, si no 0; un lote mal formado sale con 2
antes de mutar nada. Un FICHERO de otro proyecto del repo
(`despliegue/aws`, con su pyproject.toml) corre el pytest de ese proyecto, en su
carpeta: las rutas de pytest son las de allí. Sólo biblioteca estándar.
"""

from dataclasses import dataclass
from pathlib import Path
import argparse
import ast
import os
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

RAIZ = Path(__file__).resolve().parents[2]

ATRAPADA = "atrapada"
SOBREVIVE = "sobrevive"
NO_PRUEBA_NADA = "no_prueba_nada"

CODIGOS = {ATRAPADA: 0, SOBREVIVE: 1, NO_PRUEBA_NADA: 2}


@dataclass(frozen=True)
class Resultado:
    veredicto: str
    motivo: str
    fallidas: tuple[str, ...] = ()
    salida: str = ""  # la salida de pytest, para ver por qué no probó nada

    @property
    def codigo_de_salida(self) -> int:
        return CODIGOS[self.veredicto]


def _casos(ruta_xml: str) -> list[ET.Element]:
    """Las pruebas que corrieron: una saltada no dice nada de la mutación."""
    casos = ET.parse(ruta_xml).getroot().iter("testcase")
    return [c for c in casos if c.find("skipped") is None]


def _id(caso: ET.Element) -> str:
    return f"{caso.get('classname', '')}::{caso.get('name', '')}"


def _falla(caso: ET.Element) -> bool:
    return caso.find("failure") is not None or caso.find("error") is not None


def _mutado(original: bytes, viejo: bytes, nuevo: bytes, ocurrencia: int | None) -> bytes | str:
    """Los bytes mutados, o el motivo de rechazo si `viejo` no sale las veces debidas."""
    cuantas = original.count(viejo) if viejo else 0
    if ocurrencia is None:
        if cuantas != 1:
            return f"el texto a cambiar sale {cuantas} veces y debe salir exactamente una (usa --ocurrencia N)"
        return original.replace(viejo, nuevo)
    if ocurrencia < 1 or cuantas < ocurrencia:
        return f"se pide la ocurrencia {ocurrencia} y el texto sale {cuantas} veces"
    posicion = -1
    for _ in range(ocurrencia):
        posicion = original.index(viejo, posicion + 1)
    return original[:posicion] + nuevo + original[posicion + len(viejo) :]


def proyecto_de(ruta: Path, raiz: Path) -> Path:
    """La carpeta del pyproject.toml más cercano a `ruta` por debajo de `raiz`, o `raiz`."""
    for carpeta in ruta.parents:
        if carpeta == raiz or raiz not in carpeta.parents:
            return raiz
        if (carpeta / "pyproject.toml").is_file():
            return carpeta
    return raiz


def orden_de_pytest(proyecto: Path, raiz: Path) -> list[str]:
    """Cómo correr pytest en `proyecto`. Por qué uv fuera de la raíz: el Python de la raíz
    no tiene las dependencias de otro proyecto (pulumi, en `despliegue/aws`)."""
    if proyecto == raiz:
        return [sys.executable, "-m", "pytest"]
    return ["uv", "--directory", str(proyecto), "run", "--frozen", "python", "-m", "pytest"]


def mutar(
    fichero: Path | str,
    viejo: str,
    nuevo: str,
    *,
    ocurrencia: int | None = None,
    objetivo: str | None = None,
    argumentos_pytest: list[str],
    raiz: Path = RAIZ,
) -> Resultado:
    """Cambia `viejo` por `nuevo` en `fichero`, corre pytest y deja el fichero igual."""
    raiz = raiz.resolve()
    ruta = (raiz / fichero).resolve()
    proyecto = proyecto_de(ruta, raiz)
    entorno = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    if proyecto != raiz:
        # El entorno de la raíz, activo si mutar corre con `uv run`, no es el del proyecto.
        entorno.pop("VIRTUAL_ENV", None)
    estado = ruta.stat()  # antes de leer: leer ya mueve el atime
    original = ruta.read_bytes()
    mutado = _mutado(original, viejo.encode(), nuevo.encode(), ocurrencia)
    if isinstance(mutado, str):
        return Resultado(NO_PRUEBA_NADA, mutado)
    with tempfile.TemporaryDirectory() as carpeta:
        xml = os.path.join(carpeta, "junit.xml")
        ruta.write_bytes(mutado)
        # Otro segundo que el original: pytest valida el .pyc por tamaño y mtime en
        # segundos, y un cambio del mismo tamaño en el mismo segundo pasaría por el viejo.
        os.utime(ruta, ns=(estado.st_atime_ns, estado.st_mtime_ns + 2_000_000_000))
        try:
            proceso = subprocess.run(
                [*orden_de_pytest(proyecto, raiz), *argumentos_pytest, f"--junitxml={xml}"],
                cwd=proyecto,
                env=entorno,
                capture_output=True,
                text=True,
            )
        finally:
            ruta.write_bytes(original)
            os.utime(ruta, ns=(estado.st_atime_ns, estado.st_mtime_ns))
        casos = _casos(xml) if os.path.exists(xml) else []
    codigo = proceso.returncode
    salida = proceso.stdout + proceso.stderr
    if codigo == 5 or (codigo == 0 and not casos):
        return Resultado(NO_PRUEBA_NADA, "pytest no seleccionó ninguna prueba", salida=salida)
    if codigo not in (0, 1):
        return Resultado(
            NO_PRUEBA_NADA,
            f"pytest terminó con el código {codigo}: error de recogida, de importación o de uso",
            salida=salida,
        )
    if not casos:
        # Un 1 sin informe no es una prueba en rojo: pytest no arrancó (el
        # entorno no lo tiene instalado, por ejemplo).
        return Resultado(
            NO_PRUEBA_NADA,
            f"la orden terminó con el código {codigo} y no dejó ningún caso: pytest no llegó a correr",
            salida=salida,
        )
    fallidas = tuple(_id(c) for c in casos if _falla(c))
    if objetivo is not None:
        if not any(objetivo in _id(c) for c in casos):
            return Resultado(
                NO_PRUEBA_NADA, f"ninguna de las pruebas elegidas contiene {objetivo!r}", salida=salida
            )
        propias = tuple(i for i in fallidas if objetivo in i)
        if fallidas and not propias:
            return Resultado(
                SOBREVIVE,
                f"la prueba objetivo {objetivo!r} pasa; fallan otras: {', '.join(fallidas)}",
            )
        fallidas = propias
    if fallidas:
        return Resultado(ATRAPADA, f"{len(fallidas)} prueba(s) en rojo", fallidas)
    return Resultado(SOBREVIVE, "todas las pruebas pasan")


CLAVES_DE_LOTE = {"fichero", "viejo", "nuevo", "objetivo", "ocurrencia"}
OBLIGATORIAS_DE_LOTE = {"fichero", "viejo", "nuevo"}


def leer_lote(ruta: Path | str) -> list[dict[str, object]]:
    """Las entradas de un fichero de lote. Por qué `literal_eval`: el fichero es datos, y
    así nada de lo que contiene se ejecuta. Lanza ValueError con el motivo si está mal."""
    try:
        valor = ast.literal_eval(Path(ruta).read_text(encoding="utf-8"))
    except (OSError, ValueError, SyntaxError, MemoryError, RecursionError) as error:
        raise ValueError(f"no se pudo leer el lote {ruta}: {error}") from error
    if not isinstance(valor, list) or not valor:
        raise ValueError("el lote debe ser una lista de dicts, con al menos uno")
    for posicion, entrada in enumerate(valor, 1):
        if not isinstance(entrada, dict):
            raise ValueError(f"lote, entrada {posicion}: no es un dict")
        faltan = OBLIGATORIAS_DE_LOTE - entrada.keys()
        sobran = entrada.keys() - CLAVES_DE_LOTE
        if faltan or sobran:
            raise ValueError(
                f"lote, entrada {posicion}: faltan {sorted(faltan)} y sobran {sorted(sobran)}"
            )
        for clave in OBLIGATORIAS_DE_LOTE | {"objetivo"}:
            if clave in entrada and not isinstance(entrada[clave], str):
                raise ValueError(f"lote, entrada {posicion}: `{clave}` debe ser texto")
        ocurrencia = entrada.get("ocurrencia")
        if ocurrencia is not None and (isinstance(ocurrencia, bool) or not isinstance(ocurrencia, int)):
            raise ValueError(f"lote, entrada {posicion}: `ocurrencia` debe ser un entero")
    return valor


def correr_lote(
    entradas: list[dict[str, object]], argumentos_pytest: list[str], raiz: Path = RAIZ
) -> int:
    """Corre cada entrada con `mutar`, una a una; imprime las no atrapadas y el resumen."""
    cuentas = {ATRAPADA: 0, SOBREVIVE: 0, NO_PRUEBA_NADA: 0}
    for posicion, entrada in enumerate(entradas, 1):
        objetivo = entrada.get("objetivo")
        ocurrencia = entrada.get("ocurrencia")
        resultado = mutar(
            str(entrada["fichero"]), str(entrada["viejo"]), str(entrada["nuevo"]),
            ocurrencia=ocurrencia if isinstance(ocurrencia, int) else None,
            objetivo=objetivo if isinstance(objetivo, str) else None,
            argumentos_pytest=argumentos_pytest, raiz=raiz,
        )
        cuentas[resultado.veredicto] += 1
        if resultado.veredicto != ATRAPADA:
            print(
                f"{posicion} {entrada['fichero']} {objetivo or '-'}: "
                f"{resultado.veredicto}: {resultado.motivo}"
            )
    print(
        f"lote: {cuentas[ATRAPADA]} atrapadas, {cuentas[SOBREVIVE]} sobreviven, "
        f"{cuentas[NO_PRUEBA_NADA]} no prueban nada"
    )
    if cuentas[NO_PRUEBA_NADA]:
        return CODIGOS[NO_PRUEBA_NADA]
    return CODIGOS[SOBREVIVE] if cuentas[SOBREVIVE] else CODIGOS[ATRAPADA]


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    propios, de_pytest = _partir(argv)
    analizador = argparse.ArgumentParser(
        prog="python -m tests.apoyo.mutar",
        description="Cambia VIEJO por NUEVO en FICHERO, corre pytest (los argumentos tras --) y dice si alguna prueba lo notó.",
    )
    analizador.add_argument("fichero", nargs="?")
    analizador.add_argument("viejo", nargs="?")
    analizador.add_argument("nuevo", nargs="?")
    analizador.add_argument("--lote", type=Path, help="fichero con una lista de mutaciones (ver el docstring)")
    analizador.add_argument("--ocurrencia", type=int, help="cuál de las apariciones de VIEJO (1 = la primera)")
    analizador.add_argument("--objetivo", help="texto que debe tener el id de la prueba que se pone en rojo")
    analizador.add_argument("--raiz", type=Path, default=RAIZ, help=argparse.SUPPRESS)
    args = analizador.parse_args(propios)
    sueltas = [args.fichero, args.viejo, args.nuevo]
    if args.lote is not None:
        if any(x is not None for x in sueltas) or args.ocurrencia is not None or args.objetivo is not None:
            analizador.error("--lote no se combina con FICHERO VIEJO NUEVO, --ocurrencia ni --objetivo")
        try:
            entradas = leer_lote(args.lote)
        except ValueError as error:
            print(f"lote: {error}", file=sys.stderr)
            return CODIGOS[NO_PRUEBA_NADA]
        return correr_lote(entradas, de_pytest, args.raiz.resolve())
    if any(x is None for x in sueltas):
        analizador.error("faltan FICHERO VIEJO NUEVO (o usa --lote FICHERO)")
    resultado = mutar(
        args.fichero, args.viejo, args.nuevo,
        ocurrencia=args.ocurrencia, objetivo=args.objetivo,
        argumentos_pytest=de_pytest, raiz=args.raiz,
    )
    # Por qué el veredicto al final: quien lee la salida con `tail` se queda con él.
    for id_ in resultado.fallidas:
        print(f"  {id_}")
    if resultado.veredicto == NO_PRUEBA_NADA and resultado.salida:
        print("\n".join(resultado.salida.splitlines()[-15:]))
    print(f"{resultado.veredicto}: {resultado.motivo}")
    return resultado.codigo_de_salida


def _partir(argv: list[str]) -> tuple[list[str], list[str]]:
    """Separa lo propio de lo de pytest en el primer `--`."""
    if "--" not in argv:
        return argv, []
    i = argv.index("--")
    return argv[:i], argv[i + 1 :]


if __name__ == "__main__":
    sys.exit(main())
