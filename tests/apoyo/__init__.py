"""Lo que varios ficheros de test comparten, y por qué es una excepción.

La regla del proyecto es que **un fichero de test no es una librería
compartida**: el andamiaje de cada tanda --fixtures, cargadores, formas de
línea-- se reinventa a propósito, para que un cambio pensado para una tanda no
rompa otra por accidente.

Lo de aquí es la excepción, y es estrecha: una **regla** que varias tandas
afirman por separado sobre el mismo hecho no puede tener dos copias, porque dos
copias se comportan igual hasta el día exacto en que divergen. Este proyecto ya
lo pagó dos veces --cuatro copias de `escaner_red` (instancia #21 de
`PROGRESS.md` §13) y dos de `migracion_texto`, una arreglada y la otra no--, y
la lección tiene su gemela en `src/`: `boe_agent.dominio`.

    escaner_red          qué nombre importado cuenta como "esto puede ir a la red"
    importaciones        qué importa un fichero, con los relativos resueltos
    migracion_texto      leer una migración como TEXTO y recortar el trozo que toca
    p7                   los predicados que sólo `v_cobertura` puede definir
    servidor_concesiones un BDNS de mentira sobre el que barrer de verdad
    registro             las líneas JSON del registro de eventos, como las lee un panel
    trozos               qué test corre en cada trabajo del CI (conftest y su guarda)

Sin dependencias fuera de la librería estándar los cuatro primeros: cualquier
fichero de test tiene que poder importarlos sin arrastrar pytest-bdd, psycopg
ni las fixtures de ningún otro fichero.
"""
