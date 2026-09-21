"""Traer y validar una respuesta HTTP. No sabe de ninguna fuente.

Un solo módulo, `cliente.py`, con el `Cliente` y su escalera de validación.
Sabe de códigos de estado, codificaciones, reintentos y de cuándo un 200 no
es un 200. **No sabe qué es BDNS** -- eso es `fuentes/`, que conoce URLs,
endpoints y formas de respuesta; la dirección no se cruza en ningún sentido.

Spec: `docs/superpowers/specs/arquitectura.md`.
"""
