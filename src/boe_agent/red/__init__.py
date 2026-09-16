"""Traer y validar una respuesta HTTP. No sabe de ninguna fuente.

Un solo módulo, `http`, con el `Cliente` y su escalera de validación. Está
en un paquete propio y no suelto en la raíz por lo mismo que `dominio/` o
`parseo/`: el sitio de un fichero dice de qué capa es, y la capa de red es
la única que puede abrir un socket.

Qué sabe y qué no: sabe de códigos de estado, de codificaciones, de
reintentos y de cuándo un 200 no es un 200. **No sabe qué es BDNS** -- eso
es `fuentes/`, que es quien conoce URLs, endpoints y formas de respuesta.
La dirección no se cruza en ningún sentido (`docs/superpowers/specs/arquitectura.md`).
"""
