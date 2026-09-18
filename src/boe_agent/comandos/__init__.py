"""Los puntos de entrada `python -m`, uno por unidad, todos en un sitio.

    python -m boe_agent.comandos.taxonomias           # unidad 1
    python -m boe_agent.comandos.ingesta_de_un_dia    # unidad 2
    python -m boe_agent.comandos.barrido              # unidad 3
    python -m boe_agent.comandos.proyeccion           # unidad 4
    python -m boe_agent.comandos.entidades            # unidad 5
    python -m boe_agent.comandos.conciliacion         # unidad 6
    python -m boe_agent.comandos.recogida_boe         # unidad 7
    python -m boe_agent.comandos.proyeccion_boe       # unidad 8
    python -m boe_agent.comandos.barrido_boe          # unidad 9

Son scripts, no un CLI: sin framework de línea de órdenes, con `sys.argv`
leído a mano y `argparse` sólo donde ya hacía falta. Añadir uno es añadir
un fichero aquí, no una opción a un comando que crece.

**Esta capa está por encima de toda la pila y nada la importa.** Es lo que
la hace el sitio natural de lo que sólo un operador necesita: abrir la
conexión, aplicar las migraciones pendientes, decidir el orden de las
tandas e imprimir. `db/`, `fuentes/`, `parseo/` y `dominio/` no saben que
existe, y por eso ninguna de esas capas tiene que decidir si commitea, si
imprime o si aplica migraciones -- eso lo decide quien conduce.

**Son nueve, y se han contado mal tres veces.** `taxonomias`, `entidades` e
`ingesta_de_un_dia` llevaban su `_main` dentro del módulo de almacén
correspondiente (`db/taxonomias.py`, `db/entidades.py`,
`db/paginas_redactadas.py`), que es como acabaron siendo los tres puntos de
entrada que no se veían desde fuera y los tres únicos módulos de `db/` que
importaban `conexion` y `migraciones`. Cuando se creó este paquete se
movieron los dos primeros y **el tercero se quedó atrás**: la lista decía
"cinco, todos aquí" mientras `python -m boe_agent.db.paginas_redactadas`
seguía existiendo. La enumeración era la parte falsa, no el reparto -- que
es la forma en que una lista escrita a mano envejece.

**La segunda vez fue ésta.** `recogida_boe` (unidad 7, 2026-09-16) entró y
esta lista siguió diciendo seis, igual que `AGENTS.md` y
`specs/arquitectura.md`: **tres copias de la misma frase**, ninguna con un
test detrás. Una lista escrita a mano no envejece una vez.

**Y hubo una tercera.** `proyeccion_boe` (unidad 8, 2026-09-17) entró al día
siguiente y las tres copias volvieron a quedarse atrás, en el mismo párrafo
que acababa de decir que eso pasa. Lo que faltaba no era otra advertencia:
era el test. Con `barrido_boe` (unidad 9, 2026-09-18) la lista pasó a nueve
**en las tres copias a la vez**, que es la primera vez que ocurre y la única
prueba de que el test sirve de algo: fue él quien lo exigió. `tests/apoyo/test_puntos_de_entrada.py` compara ahora **la cifra
que afirma cada una de las tres** contra la que devuelve la orden, así que
la próxima vez se pone rojo en vez de envejecer.

**Y el instrumento se contaba a sí mismo.** El contraste era
`grep -rn 'if __name__' src/`, que devuelve **ocho** líneas para siete
puntos de entrada -- hoy diez para nueve--: la última es esta misma docstring, que cita la orden. Ya
devolvía siete cuando aquí ponía seis, así que quien lo ejecutase habría
concluido que había un punto de entrada sin documentar. La orden correcta
añade al patrón el `== "__main__"` literal, y así devuelve exactamente
nueve; está escrita entera en `AGENTS.md` y en `specs/arquitectura.md`, y
**no se copia aquí a propósito**: este fichero está dentro de `src/`, así
que escribirla la haría volver a contarse a sí misma.

Una afirmación comprobable que no sobrevive a la comprobación es peor que
una que no se ofrece: gasta la confianza del lector antes de fallar.
"""
