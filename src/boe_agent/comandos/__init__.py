"""Los puntos de entrada `python -m`, uno por unidad, todos en un sitio.

    python -m boe_agent.comandos.taxonomias           # unidad 1
    python -m boe_agent.comandos.ingesta_de_un_dia    # unidad 2
    python -m boe_agent.comandos.barrido              # unidad 3
    python -m boe_agent.comandos.proyeccion           # unidad 4
    python -m boe_agent.comandos.entidades            # unidad 5
    python -m boe_agent.comandos.conciliacion         # unidad 6

Son scripts, no un CLI: sin framework de línea de órdenes, con `sys.argv`
leído a mano y `argparse` sólo donde ya hacía falta. Añadir uno es añadir
un fichero aquí, no una opción a un comando que crece.

**Esta capa está por encima de toda la pila y nada la importa.** Es lo que
la hace el sitio natural de lo que sólo un operador necesita: abrir la
conexión, aplicar las migraciones pendientes, decidir el orden de las
tandas e imprimir. `db/`, `fuentes/`, `parseo/` y `dominio/` no saben que
existe, y por eso ninguna de esas capas tiene que decidir si commitea, si
imprime o si aplica migraciones -- eso lo decide quien conduce.

**Son seis, y se contaron mal la primera vez.** `taxonomias`, `entidades` e
`ingesta_de_un_dia` llevaban su `_main` dentro del módulo de almacén
correspondiente (`db/taxonomias.py`, `db/entidades.py`,
`db/paginas_redactadas.py`), que es como acabaron siendo los tres puntos de
entrada que no se veían desde fuera y los tres únicos módulos de `db/` que
importaban `conexion` y `migraciones`. Cuando se creó este paquete se
movieron los dos primeros y **el tercero se quedó atrás**: la lista decía
"cinco, todos aquí" mientras `python -m boe_agent.db.paginas_redactadas`
seguía existiendo. La enumeración era la parte falsa, no el reparto -- que
es la forma en que una lista escrita a mano envejece, y el motivo por el que
la de aquí se puede contrastar contra `grep -rn 'if __name__' src/`.
"""
