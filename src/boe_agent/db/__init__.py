"""El almacén: una tabla por módulo, y ningún módulo decide la transacción.

    conexion                 de dónde sale el DSN. Sin pool, sin conexión global
    migraciones              el runner con checksum, y `exigir_tablas` para leer
    taxonomias               las 8 dimensiones de BDNS, versionadas
    paginas_redactadas       L0: una fila por página HTTP, append-only
    conteos                  el libro de conteos por día
    concesiones_versionadas  L1: una fila por VERSIÓN, más la cuarentena
    entidades                la dimensión de entidades y sus grafías

**`paginas_redactadas` es L0 y `concesiones_versionadas` es L1.** Las tablas
**no** se llaman así: son `l0_paginas`, `concesion` y `cuarentena`, y seguirán
llamándose así, porque el checksum de una migración cubre el fichero entero y
renombrar una tabla es una migración nueva, no una edición. Lo mismo vale para
los símbolos que ya llevaban el número (`RegistroL0`, `PersonaFisicaEnL1`,
`registro_l0`): el número sigue siendo el vocabulario de la *capa*
(`docs/superpowers/specs/ingestion/07-layers.md`); lo que dice la propiedad es
el nombre del módulo.

**La transacción es del llamante** en todo este paquete salvo `taxonomias` y
`migraciones`, que comitean por dentro y lo dicen en su docstring. Ninguna
función de `paginas_redactadas`, `conteos`, `concesiones_versionadas` ni
`entidades` hace `commit` ni `rollback`, **ni siquiera cuando lanza** -- así que
si algo de ahí sube después de haber tocado la base, la conexión queda en
`InFailedSqlTransaction` hasta que el llamante haga `rollback()`.

Nada de aquí abre la conexión ni aplica migraciones por su cuenta: eso es de
`comandos/`. Cuando no era así, tres módulos de este paquete tenían un `_main`
dentro.
"""
