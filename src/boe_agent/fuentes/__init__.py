"""Lo que hay que saber de cada fuente, y de ninguna otra capa.

Un módulo por fuente (`bdns`, `boe`): URLs, endpoints, nombres de parámetros
y forma de las respuestas. La dirección no se cruza en ningún sentido: `red/`
no sabe qué es BDNS ni BOE, y `fuentes/` no hace manejo de HTTP -- ni
reintentos, ni ramas por código de estado, ni codificaciones. Un módulo de
aquí recibe un `Cliente` y le pide una URL; lo que ocurra entre la petición y
un JSON válido no es asunto suyo.

Spec: `docs/superpowers/specs/arquitectura.md`.
"""
