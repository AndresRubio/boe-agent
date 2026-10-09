# Guardrails para el chat texto-a-SQL de la demo — investigación, 2026-10-08

Investigación con fuentes primarias para decidir **qué guardrails añadir** al chat de la demo
(`pregunta/` + `web/`, gemma4 en Ollama, copia de 5433 en 5434, rol `boe_demo_chat`), hoy en
local y en el futuro como demo pública en AWS sin login. No es un diseño ni una unidad: es la
base para que el dueño elija. Nada de lo que sigue está construido.

**Método.** Dos pasadas del harness `deep-research` sobre la misma pregunta: cinco ángulos de
búsqueda, 22 fuentes leídas, 81 afirmaciones extraídas, de las que el presupuesto del harness
verificó 25 por pasada con tres votos adversarios cada una (una afirmación muere con 2 de 3
refutaciones). La primera pasada (modelo grande; la verificación de las fuentes AEPD cayó por
límite de sesión) confirmó 13; la segunda (Haiku para leer fuentes, Sonnet para verificar y
sintetizar, a petición del dueño) confirmó 22 y refutó 3. Las afirmaciones **no verificadas**
(unas 50, sobre todo de blogs y documentación de herramientas) se citan abajo como tales:
sirven como criterio de ingeniería, no como hallazgo.

**Revisado el 2026-10-09 contra `main` = `132b4b3`** (la interfaz de la demo, §45, fusionada y
empujada): `pregunta/guarda.py`, `pregunta/ejecucion.py` y `despliegue/roles_demo.sql` no
cambiaron desde `2f0612f`; `web/app.py` cambió (173 líneas) pero conserva
`LARGO_MAXIMO_PREGUNTA = 500`. **Todo trabajo de guardrails sobre `web/` parte de `bbc386a`**:
`preguntar.html`, `bloques.html` y `demo.css` fueron reescritos por esa unidad.

**2026-10-09, unidad G1** ([diseño](2026-10-09-unidad-g1-guardrails-chat-design.md), `PROGRESS.md`
§46): construidos los puntos **1, 2, 3, 12 y 13** de la lista de abajo y el invariante del texto
del reintento; el resto (4 a 11) sigue siendo decisión del dueño.

## 1. Lo que el chat ya cubre, medido contra las fuentes

La conclusión principal de las fuentes es que **ningún control dentro del modelo es fiable**
(OWASP LLM01:2025: "it is unclear if there are fool-proof methods of prevention"; Pedro et
al., ICSE 2025, saltaron todo prompt endurecido con tasa 1,0) y que la defensa va **fuera del
modelo, en capas deterministas**. El chat ya está construido así. Lo que existe, mapeado:

| Control existente | Amenaza que cubre | Fuente que lo respalda |
|---|---|---|
| Rol `boe_demo_chat` solo lectura, `PUBLIC` cerrado, solo las vistas tapadas de `demo_chat`, `set_config`/`pg_*_backend` revocadas (`despliegue/roles_demo.sql`) | Inyección P2SQL de escritura y lectura fuera del allowlist | OWASP LLM01 (privilegios en el código, no en el modelo); P2SQL §defensas (permisos de BD) |
| Sentencia preparada + cursor con nombre, `fetchmany(201)`, doble `ROLLBACK` (`pregunta/ejecucion.py`) | Dos órdenes en una, filas sin tope, transacción colgada | P2SQL (query checking + least privilege); PR sql-guardrails (tope de filas impuesto por el servidor, no por el `LIMIT` del modelo) *(no verificado)* |
| `statement_timeout` 10 s, `idle_in_transaction_session_timeout` 30 s, `temp_file_limit` 256 MB, `work_mem` 16 MB por rol | Consultas caras, derrame a disco | OWASP LLM10 (timeouts y throttling); andrewbaker.ninja (límites por rol, `work_mem` no es un freno: lo es `temp_file_limit`) *(no verificado)* |
| **El modelo nunca ve filas**: la explicación se escribe antes de ejecutar, los resultados van del cursor a la página (diseño §5.1, 3 y 8) | Inyección **indirecta** por texto de BDNS/BOE | Beurer-Kellner et al. 2025 §4.2: patrón *Code-Then-Execute*, "avoids processing any data from the databases by an LLM"; OWASP LLM01 (separar contenido no fiable) |
| Pregunta ≤ 500 caracteres (`web/app.py`, `LARGO_MAXIMO_PREGUNTA`) | Desbordar `num_ctx` y truncar el esquema; entrada sin tamaño (OWASP LLM10, primera mitigación) | OWASP LLM10 |
| `num_predict` 512, `temperature` 0, presupuesto de 120 s por pregunta, un reintento | Generación sin fin (28.212 fichas de qwen 3b), coste por pregunta | OWASP LLM10; medido en §44 |
| NIF de personas físicas tapados **en la base** para el rol (DW-22), sin dossiers de personas (DW-11) | Reidentificación directa | AEPD 2017-0041 (nombre + 4 cifras del DNI, nunca el DNI entero) *(leído, no verificado por límite de sesión)* |
| `sql: null` como respuesta válida y "preguntas fuera del esquema" en el prompt | Alucinación por preguntas no contestables | TrustSQL (la abstención es parte de la fiabilidad) |
| Sin memoria entre preguntas | Ataques de inferencia multi-turno automáticos | SafeNLIDB *(sus tres afirmaciones fueron refutadas 0-3 y 1-2 como generalización; el riesgo queda abierto)* |

Una grieta pequeña y concreta en el patrón *Code-Then-Execute*: en el reintento el modelo
recibe **el texto del error de Postgres** (`flujo.py`, `instrucciones.reintento`). Ese texto
puede citar literales de la propia consulta, nunca filas, así que hoy es un canal de datos
de confianza; conviene dejarlo escrito como invariante (y cortar el error a N caracteres).

Dos restos que la sesión de la interfaz dejó anotados como abiertos (§45) y que tocan esta lista:
la **pregunta del visitante se devuelve tal cual, sin tapar**, y viaja en la URL
(`GET /preguntar?q=`), así que un NIF tecleado queda en el historial del navegador y en los
registros del servidor; y los **siete `SECURITY DEFINER` de `demo_chat` pertenecen a un
superusuario**, de modo que corren con sus derechos aunque el `search_path` esté fijado.

## 2. Lista priorizada de guardrails a añadir

Prioridad = (amenaza real en una demo pública sin login) × (barato) × (respaldado por fuente).
"Coste" es de implementación en este repo; "latencia" es por pregunta.

| # | Guardrail | Amenaza | Coste | Latencia | Evidencia |
|---|---|---|---|---|---|
| 1 | **Rate limit por IP y cola de una plaza para Ollama**: un semáforo de 1 en `web/` delante del traductor, 429 con `Retry-After` cuando hay cola, N preguntas por IP y minuto, y presupuesto diario global de preguntas (contador en memoria o en una tabla de `demo_chat`) | DoS y agotamiento de recursos: una instancia de tamaño fijo con un gemma4 de 9,6 GB se cae con 4 peticiones a la vez (`OLLAMA_NUM_PARALLEL` multiplica la caché KV por plaza) | Bajo (un middleware; `slowapi` o a mano) | 0 | **OWASP LLM10:2025 (3-0)**: límites por fuente, cuotas, timeouts y "limits on queued actions". Ollama encola hasta `OLLAMA_MAX_QUEUE` 512 y devuelve 503 al llenarse; no tiene timeout de servidor; sin autenticación, debe quedar en loopback *(no verificado)* |
| 2 | **`CONNECTION LIMIT` en `boe_demo_chat` y `lock_timeout`** en el rol | Conexiones acumuladas tras la cola; bloqueos | Trivial (`ALTER ROLE`) | 0 | Límites por rol (andrewbaker.ninja: `CONNECTION LIMIT 4`, `lock_timeout 2s`, `max_parallel_workers_per_gather 0`) *(no verificado; el `temp_file_limit`/`work_mem` ya están)* |
| 3 | **Puerta de `EXPLAIN` antes de ejecutar**: el chat ya lanza `EXPLAIN (FORMAT JSON)` para los libros (§5.1, 7.3), pero después; moverlo antes y rechazar por coste total estimado, filas estimadas y `Nested Loop` sin condición (producto cartesiano) | Consultas combinatorias que sobreviven 10 s de timeout repetido, `generate_series` de 300 MB (medido en el diseño §3) | Bajo (ya existe el `EXPLAIN`; una función pura sobre el JSON del plan) | ~ms (un plan) | OWASP LLM01 (validación determinista de la salida); `pg_plan_filter` existe pero exige `shared_preload_libraries` y sus GUC son `USERSET`, así que la puerta va en la aplicación *(no verificado)*. **Aviso de la propia documentación**: el coste estimado no es tiempo real; el umbral debe ser generoso |
| 4 | **Umbral mínimo de agregación (k) y supresión de grupos raros** en lo que muestra el chat: ocultar filas de `COUNT`/`SUM` sobre personas físicas cuando el grupo tiene < k, y no ordenar personas físicas por importe | Reidentificación e inferencia por agregación y por diferencias entre consultas, aunque el NIF esté tapado | Medio (hay que detectar en el resultado qué filas son de personas físicas; `tipo_entidad` ya existe) | 0 | **AEPD, nota técnica k-anonimidad (3-0)**: probabilidad ≤ 1/K, un grupo de 1 es identificable, suprimir valores muy poco usuales; no fija K. **EDPB 02/2026 (3-0, borrador en consulta hasta 2026-10-30)**: los agregados no son anónimos por serlo, las diferencias entre agregados y los outliers filtran individuos; en datos públicos el atacante malicioso cuenta como "medio razonable". El dueño elige K (el EDPB y la AEPD no dan número) |
| 5 | **Validación sobre AST en vez del pre-check léxico**: `pglast` (el parser real de Postgres, GPL-3) o `sqlglot` (MIT): un solo `SELECT`, relaciones y funciones del allowlist, sin `pg_catalog`/`information_schema`, sin `FOR UPDATE`, sin CTE que escriba; **ejecutar el texto original**, no el AST re-renderizado (esa garantía fue refutada 1-2 por desajuste de dialecto) | Mensajes claros y una segunda capa independiente del rol; cerrar lo que la regex no ve (`;` en literales ya se rechaza por exceso) | Medio (una dependencia nueva; `guarda.py` es puro y tiene tests) | ~1 ms (P2SQL: 0,7 ms el checker) | **P2SQL (3-0)**: el query checker cuesta 0,7 ms, el rewriting 1,87 ms, el guard LLM 0,43 s. El PR natural-language-workflow describe los tres controles independientes (AST + sesión read-only + rol) que ya casi tiene este repo *(3-0 como descripción, no como validación independiente)*. Hoy el rol es la guarda y el pre-check una cortesía (§5.1, 4): esta capa es **mejora de calidad del mensaje**, no de seguridad |
| 6 | **Abstención medida**: registrar por pregunta si el modelo dio `sql: null`, si Postgres rechazó, si el reintento salvó; añadir al conjunto de evaluación preguntas **no contestables** y puntuar con penalización (TrustSQL `RS(10)`) | Alucinación: SQL plausible y falso que pasa | Bajo (`evaluar_preguntas` ya existe) | 0 | **TrustSQL (3-0)**: sin abstención el SQL erróneo pasa inadvertido; abstenerse bien puntúa más que acertar más. BIRD dev, 7-8B zero-shot: 33-39 % EX *(no verificado)*; gemma4 aquí: 13/20 y 5/10 (§44) |
| 7 | **Auto-corrección de una pasada, no auto-consistencia**: en lugar del reintento solo tras error, un segundo turno "revisa tu SQL" cuando el plan toca los dos libros o devuelve 0 filas | SQL incorrecto sin error de Postgres | Bajo (el reintento ya existe) | Una generación más (2-5 s en CPU) | Una pasada de auto-corrección da +1 a +3,7 pp en BIRD, más en los modelos pequeños; la auto-consistencia con 5 muestras da +0,13 pp y multiplica la latencia por 5 *(no verificado; arXiv 2606.29733, fuente marcada no fiable por el harness)*. SLM-SQL: la auto-consistencia correctiva da +5 pp en 0,5-1,5B **con entrenamiento** *(3-0, preprint)* |
| 8 | **Captcha de prueba de trabajo sin terceros** (Cap, ALTCHA, Anubis en el proxy) delante de `/preguntar` **cuando sea pública** | Bots sin login; la AEPD lo recomienda para la BDNS misma | Bajo-medio (un servicio Docker más) | 0,1-2 s en el navegador | AEPD 2017-0041 citando WP29 6/2013: captcha o equivalente contra acceso automatizado *(leído, no verificado)*; Cap/ALTCHA sin cuota ni coste por petición *(blog, no verificado)* |
| 9 | **Clasificador de entrada Llama Prompt Guard 2 86M** como capa complementaria, **solo si se mide** su tasa de falsos positivos en preguntas en español del dominio | Jailbreak y preguntas fuera de dominio | Medio (un modelo más de 86M; el de 22M es solo inglés) | 92 ms en A100 a 512 fichas; más en CPU | **Model card de Meta (3-0)**: ventana de 512 fichas, los adversarios lo eluden, afinarlo con datos propios. Beurer-Kellner et al. (3-0): los clasificadores "remain fundamentally heuristic". **No es prioridad**: el chat no ejecuta nada que el modelo decida, así que un jailbreak solo produce SQL que el rol ya para |
| 10 | **Spotlighting / datamarking del texto no fiable** | Inyección indirecta | — | — | **No aplica**: el modelo no ve filas. Si algún día las viera (p. ej. para resumir), el datamarking baja la tasa de éxito a 8 % en GPT-3.5 pero el encoding degrada a los modelos débiles *(encoding 3-0; datamarking refutado 1-2 como cifra exacta)* |
| 11 | **Materializar las vistas caras** de `demo_chat` o servir el chat desde una réplica | Latencia y aislamiento de la copia | Medio | Menos | Postgres no prioriza consultas; aislar en réplica o clúster aparte *(no verificado)*. Hoy la demo ya corre sobre una copia (5434): cubierto en lo esencial |
| 12 | **Tapar la pregunta devuelta y no registrarla cruda**: pasar la pregunta por `enmascarar_personas` antes de pintarla y antes de cualquier registro; valorar `POST` o un registro sin `q` | Un NIF de persona física tecleado por el visitante queda en pantalla, en la URL y en los logs | Trivial (la máscara ya existe en `dominio/`) | 0 | Resto abierto de §45; AEPD 2017-0041 (no publicar el DNI entero) *(no verificado)* |
| 13 | **Un dueño sin privilegios para los `SECURITY DEFINER` de `demo_chat`**: un rol `boe_demo_definidor` con solo los `SELECT` que las siete funciones necesitan | Una función definer que un día lea algo más, o un fallo en ella, corre hoy como superusuario | Bajo (`roles_demo.sql` y su test de mutaciones) | 0 | OWASP LLM01 (mínimo privilegio en el código); resto DW-22 de §45 |

**No recomendado**: Llama Guard 3 8B (0,5-2 s por petición y 15 % de falsos positivos en
JailbreakBench, según un blog no verificado; para este chat no hay acción que proteger),
NeMo Guardrails y Guardrails AI (un runtime más para reglas que aquí son tres líneas de
Python; ninguna afirmación sobre ellos sobrevivió al presupuesto de verificación), LLM-judge
sobre resultados (el modelo no ve resultados), confirmación humana por consulta (Beurer-Kellner
la descarta por fatiga).

## 3. Hallazgos por área, con su voto

### 3.1 Inyección de prompt
- **P2SQL es real y los prompts no la paran** (3-0, Pedro et al., ICSE 2025): escritura y
  lectura fuera de lo permitido con tasa 1,0 sobre LangChain con GPT-3.5; la inyección
  indirecta por texto almacenado en filas manipula la respuesta en el 100 % de las cadenas y
  el 60 % de los agentes. Sus defensas: permisos de BD, query checker (0,7 ms), rewriting
  (1,87 ms), guard LLM (0,43 s). El chat de la demo ya tiene las dos primeras capas por
  construcción.
- **OWASP LLM01:2025** (3-0): sin prevención infalible; privilegios en el código con las
  credenciales de la aplicación; separar y marcar el contenido no fiable; validación
  determinista de la salida; pruebas adversarias periódicas con entradas ofuscadas (Base64,
  multilingües).
- **Patrones de diseño** (3-0, Beurer-Kellner et al. 2025): si el agente ingiere entrada no
  fiable, "it must be constrained so that it is impossible for that input to trigger any
  consequential actions". El chat sigue *Code-Then-Execute*. Los clasificadores son
  heurísticos y complementarios.
- **Prompt Guard 2** (3-0, model card): 86M multilingüe, 22M solo inglés, 512 fichas, eludible.

### 3.2 Privacidad y reidentificación
- **AEPD, k-anonimidad** (3-0): límite 1/K, 1-anonimidad = identificable, suprimir outliers,
  quitar el DNI no basta (cuasi-identificadores: municipio, fecha, sexo). Sin K numérico.
- **EDPB 02/2026** (3-0, **borrador**, consulta hasta el 30 de octubre de 2026): los sistemas
  de consulta interactiva son un vector de desagregación reconocido; los agregados no son
  anónimos automáticamente (ejemplo de la diferencia de salarios); en datos públicos cuenta
  el actor malicioso; los seudónimos persistentes mantienen el dato como personal.
- **AEPD 2017-0041 sobre la BDNS** (leído, verificación caída por límite de sesión): nombre +
  4 cifras del DNI, nunca el DNI entero; riesgo de perfilado al acumular subvenciones de una
  persona; medidas de la BDNS: sin indexación en buscadores, publicación limitada en el tiempo
  para personas físicas, tope de descarga por consulta, captcha.
- **SafeNLIDB** (arXiv 2511.06778): sus afirmaciones de que las defensas a nivel SQL no bastan
  contra la inferencia fueron **refutadas** (0-3 y 1-2) como generalización; el riesgo de
  inferencia multi-turno sigue siendo real pero sin cifra respaldada para este caso.

### 3.3 Coste, DoS y latencia
- **OWASP LLM10:2025** (3-0): tamaño de entrada, límites por fuente, cuotas, timeouts,
  tope de acciones en cola, monitorización. *Denial of wallet* 2-1: con modelo propio en
  instancia fija el riesgo es agotamiento, no factura, salvo autoescalado o GPU por hora.
- Ollama (no verificado): `OLLAMA_NUM_PARALLEL` (1 o 4 según memoria), cola 512 y 503 al
  llenarse, sin timeout de servidor, cada plaza duplica la caché KV, sin autenticación.
- Postgres por rol (no verificado): `CONNECTION LIMIT`, `lock_timeout`,
  `max_parallel_workers_per_gather 0`; `work_mem` bajo no frena, `temp_file_limit` sí; el
  `statement_timeout` ligeramente por encima del timeout del servidor web.
- `pg_plan_filter` (no verificado): coste estimado ≠ tiempo real; `SELECT` no es solo lectura
  (una función puede escribir); sus GUC son `USERSET`, así que la puerta va en la aplicación.

### 3.4 Calidad y alucinaciones
- **TrustSQL** (3-0): fiabilidad = acertar lo factible y abstenerse en lo no factible;
  métrica con penalización; para modelos abiertos, abstención por probabilidad/entropía del
  generador (Ollama no expone logprobs en `/api/chat`; queda abierto).
- **LatentRefusal** (3-0, preprint 2026): sonda de 19M sobre una capa intermedia de un 8B,
  F1 ~88 %, ~2 ms; necesita activaciones (no con Ollama) y entrenarse por dominio.
- **SLM-SQL** (3-0, preprint): 0,5B 56,9 % y 1,5B 67,1 % EX en BIRD dev con SFT + RL +
  auto-consistencia correctiva; la mejora se estanca pasadas 16 muestras.
- No verificado: 7-8B zero-shot 33-39 % EX en BIRD; auto-corrección de una pasada +1 a +3,7 pp
  y dobla el tiempo; auto-consistencia 5x tokens por +0,13 pp; el schema linking no ayuda en
  esquemas del ancho de BIRD (el de la demo, 32 relaciones, está por debajo).

### 3.5 Arquitectura
- Tres controles independientes (AST + sesión read-only + rol SELECT-only), tope de filas en
  el servidor, errores del driver saneados antes de llegar a la página o al modelo, "no es un
  sandbox universal contra extensiones o UDF" (3-0 como autodescripción del PR).
- Regex sobre SQL no ve escrituras dentro de CTEs; aquí las para el rol (no verificado).
- **No se encontró ningún ejemplo público** de guardrails en asistentes texto-a-SQL de
  administraciones públicas o portales de datos abiertos en 2025-2026. Si el dueño conoce
  alguno, vale más que esta sección.

## 4. Refutado o no verificado, para no citarlo como hecho

- Refutado 1-2: "el SQL ejecutado es el AST re-renderizado" (desajuste de dialecto); las
  cifras exactas de datamarking (8 % / 1 %) y de spotlighting (<2 %).
- Refutado 0-3 y 1-2: las dos afirmaciones generales de SafeNLIDB sobre exposición
  involuntaria y exfiltración por consultas benignas.
- Sin verificar por presupuesto del harness (7 afirmaciones cayeron) o por caída de la primera
  pasada: todo lo de Ollama, `pg_plan_filter`, límites por rol, Cap/ALTCHA, AEPD 2017-0041,
  cifras de BIRD para 7-8B, blogs comparando NeMo / Guardrails AI / Llama Guard.

## 5. Preguntas abiertas (del harness, ajustadas al repo)

1. Qué K y qué política de supresión son defendibles para personas físicas en el chat, dado
   que ni la AEPD ni el EDPB dan número y que la BDNS ya publica nombre + importe.
2. Qué tasa de falsos positivos da Prompt Guard 2 86M en preguntas en español del dominio, y
   si compensa frente a no tener nada (el rol ya para la consecuencia).
3. Qué rate limit, tamaño de cola y límites por rol bastan en la instancia AWS prevista
   (2 vCPU, CPU: primera respuesta fría 143 s con gemma4, §44) y si hace falta captcha.
4. Qué precisión y tasa de abstención da gemma4 con preguntas no contestables añadidas al
   conjunto retenido.

## 6. Fuentes

Primarias, verificadas 3-0 salvo nota:
- Pedro, Castro, Carreira, Santos. *From Prompt Injections to SQL Injection Attacks* (P2SQL), ICSE 2025. https://syssec.dpss.inesc-id.pt/papers/pedro_icse25.pdf
- OWASP GenAI, LLM01:2025 Prompt Injection. https://genai.owasp.org/llmrisk/llm01-prompt-injection/
- OWASP GenAI, LLM10:2025 Unbounded Consumption. https://genai.owasp.org/llmrisk/llm102025-unbounded-consumption/
- Beurer-Kellner et al. *Design Patterns for Securing LLM Agents against Prompt Injections*, 2025. https://arxiv.org/abs/2506.08837
- Hines et al. *Defending Against Indirect Prompt Injection Attacks With Spotlighting*, 2024 (solo el encoding 3-0). https://arxiv.org/abs/2403.14720
- Meta, Llama Prompt Guard 2 86M, model card. https://huggingface.co/meta-llama/Llama-Prompt-Guard-2-86M
- EDPB, Guidelines 02/2026 on anonymisation, borrador. https://www.edpb.europa.eu/system/files/2026-09/edpb_guidelines_202602_anonymisation_v1_en_0.pdf
- AEPD, nota técnica *k-anonimidad*. https://www.aepd.es/guias/nota-tecnica-kanonimidad.pdf
- AEPD, informe 2017-0041 sobre la BDNS (no verificado). https://www.aepd.es/documento/2017-0041.pdf
- Lee et al. *TrustSQL*, 2024. https://arxiv.org/abs/2403.15879
- *LatentRefusal*, 2026, preprint. https://arxiv.org/abs/2601.10398
- Sheng, Xu. *SLM-SQL*, 2025, preprint. https://arxiv.org/abs/2507.22478
- *SafeNLIDB*, 2025 (refutado como generalización). https://arxiv.org/abs/2511.06778

Secundarias y blogs, no verificados:
- https://github.com/atulpandey02/natural-language-workflow/pull/7 (tres controles; 3-0 como autodescripción)
- https://github.com/darrshangovender/sql-guardrails
- https://doc.pigsty.io/ext/e/plan_filter
- https://andrewbaker.ninja/?p=11340 (límites por rol y puerta `EXPLAIN` en la aplicación)
- https://www.glukhov.org/llm-performance/ollama/how-ollama-handles-parallel-requests/
- https://www.ssdnodes.com/learn/ollama-num-parallel-and-max-queue
- https://trycap.dev/guide/open-source-captcha.html
- https://blog.premai.io/production-llm-guardrails-nemo-guardrails-ai-llama-guard-compared
- https://dailyaiworld.com/workflow/guarded-text-sql-agents-read-only-verify-repair
- https://arxiv.org/pdf/2606.29733 (BIRD con modelos 7-8B; el harness no pudo leerla entera)
