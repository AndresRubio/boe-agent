"""Los puntos de entrada `python -m`, uno por unidad, todos en un sitio.

    python -m boe_agent.comandos.taxonomias      # unidad 1
    python -m boe_agent.comandos.barrido         # unidad 3
    python -m boe_agent.comandos.proyeccion      # unidad 4
    python -m boe_agent.comandos.entidades       # unidad 5
    python -m boe_agent.comandos.conciliacion    # unidad 6

Son scripts, no un CLI: sin framework de línea de órdenes, con `sys.argv`
leído a mano y `argparse` sólo donde ya hacía falta. Añadir uno es añadir
un fichero aquí, no una opción a un comando que crece.

**Esta capa está por encima de toda la pila y nada la importa.** Es lo que
la hace el sitio natural de lo que sólo un operador necesita: abrir la
conexión, aplicar las migraciones pendientes, decidir el orden de las
tandas e imprimir. `db/`, `fuentes/`, `parseo/` y `dominio/` no saben que
existe, y por eso ninguna de esas capas tiene que decidir si commitea,
si imprime o si aplica migraciones -- eso lo decide quien conduce.

`taxonomias` y `entidades` llevaban su `_main` dentro del módulo de
almacén correspondiente (`db/taxonomias.py`, `db/entidades.py`), que es
como acabaron siendo los dos únicos puntos de entrada que no se veían
desde fuera y los dos únicos módulos de `db/` que importaban `conexion` y
`migraciones`. Mismo comando, mismo comportamiento, otro sitio.
"""
