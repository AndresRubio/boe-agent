"""Los puntos de entrada `python -m`, uno por unidad, todos en un sitio.

Son scripts, no un CLI: sin framework de línea de órdenes y con `sys.argv`
leído a mano. Añadir un comando es añadir un fichero aquí.

Esta capa está por encima de toda la pila y **nada la importa**. Por eso es
la única que abre la conexión, aplica las migraciones pendientes, decide el
orden de las tandas e imprime: `db/`, `fuentes/`, `parseo/` y `dominio/` no
saben que existe, y ninguna tiene que decidir si commitea o si informa.

La lista de comandos vive en `AGENTS.md`; aquí no se copia.
"""
