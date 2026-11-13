"""Traer y validar una respuesta HTTP. No sabe de ninguna fuente.

`cliente.py` tiene el `Cliente` y su escalera de validación; `sonda.py`, la
única pregunta que no es HTTP: si algo acepta una conexión TCP en un host y un
puerto.
Las excepciones que lanza (`ErrorFuente` y sus hijas) se definen en
`dominio/errores.py` y `cliente.py` las reexporta: así quien sólo las lanza o
las captura no carga `httpx`.
Sabe de códigos de estado, codificaciones, reintentos y de cuándo un 200 no
es un 200. **No sabe qué es BDNS** -- eso es `fuentes/`, que conoce URLs,
endpoints y formas de respuesta; la dirección no se cruza en ningún sentido.

Spec: `docs/superpowers/specs/arquitectura.md`.
"""
