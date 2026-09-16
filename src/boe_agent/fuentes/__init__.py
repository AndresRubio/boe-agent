"""Lo que hay que saber de cada fuente, y de ninguna otra capa.

Hoy sólo `bdns`: las URLs, los endpoints, los nombres de los parámetros de
consulta y la forma de las respuestas de BDNS/SNPSAP. Cuando llegue BOE 5A
será un segundo módulo al lado, no una rama dentro de éste.

La dirección no se cruza en ningún sentido: `red/` no sabe qué es BDNS, y
`fuentes/` no hace manejo de HTTP -- ni reintentos, ni ramas por código de
estado, ni codificaciones. Un módulo de aquí recibe un `Cliente` y le pide
una URL; lo que ocurra entre la petición y un JSON válido no es asunto suyo.

Una violación, aparcada a propósito: el vocabulario de sobre
(`advertencia`, `totalElements`) vive en `red/cliente.py` y no aquí. Se resuelve
cuando llegue la segunda fuente, no a trozos
(`docs/superpowers/specs/arquitectura.md`).
"""
