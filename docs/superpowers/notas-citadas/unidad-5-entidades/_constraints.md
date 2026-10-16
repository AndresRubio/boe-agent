# Cited excerpts — `unidad-5-entidades/_constraints.md`

Source: `.superpowers/sdd/unidad-5-entidades/_constraints.md`, ignored by git, last modified 2026-09-16.
Copied 2026-10-16: **the whole file**. Why these copies
exist, and how far to trust them: [`../README.md`](../README.md).

## The whole file

Cited by: `migraciones/0008_entidades.sql:358`, `migraciones/0008_entidades.sql:582`, `migraciones/0008_entidades.sql:636`, `migraciones/0008_entidades.sql:1099`, `tests/db/test_entidades.py:12`, `tests/db/test_entidades.py:1229`, `tests/db/test_entidades_esquema.py:15`, `tests/db/test_entidades_esquema.py:1005`, `tests/fixtures/README.md:400`, `tests/fixtures/capturar_unidad_5.py:399`, `tests/fixtures/guarda_persona_fisica.py:79`, `tests/fixtures/guarda_persona_fisica.py:124`, `tests/fixtures/guarda_persona_fisica.py:237`, `tests/fixtures/test_poblaciones.py:225`, `tests/fixtures/test_poblaciones.py:709`.

Source lines 1–105:

~~~~~text
## Global Constraints — vinculantes para todas las tareas de la unidad 5

Heredadas de la unidad 4 y afiladas donde esta unidad las pone a prueba.

1. **Nunca se desenmascara, nunca se reidentifica, nunca se guarda lo que la
   fuente ocultó.** Un `beneficiario` con máscara no llega jamás a L1, y
   `PersonaFisicaEnL1` sigue siendo un aborto en crudo, **nunca una cuarentena**,
   porque una fila de cuarentena también es persistencia. Esto es absoluto.

   **CORREGIDO 2026-09-13, tras la decisión O1 del propietario** (`PLAN.md`). La
   versión anterior de esta regla decía que un NIF con forma de DNI o NIE llegando
   a `entidad` era «un bug nuestro» que había que lanzar en crudo. **Ya no.** La
   medición demostró que BDNS publica personas físicas extranjeras con nombre y
   apellidos **sin** la máscara, y el propietario decidió conservarlas: hay que
   poder saber dónde está el dinero y quién lo recibió. Una forma de DNI/NIE es
   por tanto **una cifra contada y publicada**, como la cuota de cuarentena — no
   un aborto. Medido: 0 DNI y 0 NIE sobre 29.215 NIF; *no he encontrado ninguno*,
   que no es lo mismo que *no existe ninguno*.

   Sigue intacta la guarda de minimización de `05-scope-rules.md`: se guarda el
   nombre **exactamente como se publicó y nada más**. Ni enriquecimiento, ni
   inferencia, ni cruce entre fuentes de una persona física.

   **Y un fichero en git es persistencia aparte.** La decisión O1 es sobre la base
   de datos, no sobre el repositorio: una fixture comiteada sigue sustituyendo por
   registros fabricados a toda persona física, como hizo la de la unidad 2.

2. **El NIF es la única clave de las entidades que tienen una. Nunca se
   emparejan nombres.** Decisión 2 de `ingestion/00-decisions.md`, enmendada el
   2026-09-13 por O2: el cubo sin NIF va por `idPersona`, que es un identificador
   **de la fuente** y no un parecido de texto. Cruz Roja aparece bajo **133
   grafías distintas en el histórico completo** (5.867 registros,
   2022-01-01 → 2026-09-10, un solo `idPersona`, medido 2026-09-13) en cuatro
   idiomas más **cinco** familias de corrupción mojibake; emparejar por nombre
   rompería una entidad en decenas o fundiría dos distintas, y los dos errores
   son invisibles.
   `nombre_preferido` se elige por **frecuencia sobre cadenas exactas**, jamás
   por parecido, normalización agresiva, quitar acentos o `LIKE`. Esta unidad es
   el sitio donde esa decisión es más fácil de violar por comodidad.

   **CORREGIDO 2026-09-13 (revisión de rama, m-13).** Esta regla decía «**42
   grafías** en cuatro idiomas más **tres** corrupciones mojibake», y las dos
   cifras están retiradas. 42 es una propiedad de la ventana **2026-YTD** —
   correcta como tal, y hoy siguen siendo exactamente 42 sobre 375 registros —,
   no de la entidad: son 100 en 2025 y 133 en el corpus entero. Y las familias de
   mojibake medidas son **cinco**, no tres: `ESPA¿OLA` (81), `ESPAÃ¿OLA` (49),
   `ESPAÐOLA` (43), `ESPAÃ‘OLA COMITÃ‰...` (9) y `ESPAÃ?OLA` (4). La grafía
   `ESPA&XD1OLA` que circulaba por las specs **no se encontró** en los 5.867
   registros — que no es decir que no exista. El argumento de la regla no
   dependía de ninguna de las dos cifras y no cambia: lo refuerzan.
3. **Los nombres de campo del dominio van en español y no se traducen.** Solo
   las columnas de linaje son inglesas: `content_hash`, `valid_from`, `valid_to`,
   `ingested_at`, `source_url`, `parser_version`. `entidad`, `entidad_nombre`,
   `nif`, `forma_juridica`, `tipo_entidad`, `nombre_preferido`, `es_ute`,
   `nombre_raw`, `fuente`, `veces` — todos en español, tal y como los nombra
   `storage/03-entidades.md`. Comentarios y docstrings, en español.
4. **La proyección de entidades no toca la red.** Ninguna función que escriba en
   `entidad` o `entidad_nombre` recibe un `Cliente` ni importa `boe_agent.red.http`.
   Es una propiedad estructural, no una promesa: si el cliente no está en el
   ámbito, no se puede llamar. Un test `@red` que mida la fuente en vivo sí puede
   existir — pero vive en el test, nunca en el camino de proyección.
5. **Un lote vacío no se cree nunca.** Si una proyección sobre datos que L1 ya
   sostiene produce cero entidades, eso es un error, no la orden de vaciar la
   dimensión. Es el defecto de `06-validation.md` un nivel más abajo, y ya tiene
   un hermano en `taxonomias.LoteMenguado`.
6. **Toda cifra publicada lleva su denominador y el nombre de su población.** La
   cuota de no atribuidos y la de `sin_clasificar` son entregables de esta unidad,
   no adornos. «84,2%» le costó a una sesión anterior una decisión equivocada:
   505/600 sobre el día entero son 199/291 sobre las organizaciones, que es la
   única población que llega a L1.
7. **TDD.** Test rojo antes que código. Cada guarda se prueba por mutación: se
   rompe la propiedad, se corre, se comprueba que el rojo llega **por el motivo
   correcto**, se restaura, se pega la salida. Un rojo no demuestra que el test
   vigile la propiedad que dice vigilar.
8. **Commit antes de mutar.** El arnés de mutación restaura con `git checkout --`
   y lo que no esté comiteado no sobrevive. Costó una ronda entera en la unidad 4,
   a dos agentes por separado.
9. **La transacción es del llamante** en todo lo que lee o escribe (misma
   convención que `paginas_redactadas.py`, `conteos.py` y `concesiones_versionadas.py`).
10. **Append-only donde hay versionado.** Ninguna versión se sobreescribe, ningún
    registro de origen se borra. Si `entidad` acaba siendo derivada y
    recomputable en vez de versionada, eso es una decisión que el PLAN nombra
    explícitamente y justifica — no un descuido que se descubre luego.
11. Mensajes de commit en español, terminando en
    `Co-Authored-By: Claude Opus 5 <noreply@anthropic.com>`.
12. **Nada se sube.** Ni `push`, ni PR, ni aplicar migraciones contra ninguna base
    de datos real. Los tests usan testcontainers.

---

## El defecto de la casa

Veintiún instancias registradas, y siempre la misma forma: **una guarda, un
criterio o un test satisfecho mientras la propiedad que protege se incumple.**

Esta unidad trae el terreno más fértil que ha tenido el proyecto para ese
defecto, y conviene decirlo antes de empezar: **dos de los tres criterios de
«hecho cuando» no tienen ni una sola instancia natural en el único fixture que
existe.** Cero registros sin NIF (la cuota de no atribuidos) y cero NIF con
prefijo `U` (la bandera de UTE), sobre 291 organizaciones. Un test que afirme
«la cuota de no atribuidos es 0%» sobre esa población pasa para siempre y no
vigila nada. Cualquier tarea que toque esos dos criterios tiene que decir, en su
informe, **de dónde sale la población que los ejercita**.

---
~~~~~
