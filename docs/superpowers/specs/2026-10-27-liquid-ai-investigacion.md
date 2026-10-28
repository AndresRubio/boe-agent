# Modelos Liquid AI (LFM) para el chat texto-a-SQL de la demo — investigación, 2026-10-27

Nota para que el dueño decida si merece la pena medir algún modelo de Liquid AI como traductor de la demo (`pregunta/traductor.py`, hoy gemma4 en local y qwen2.5-coder 3b en la caja de AWS). Cubre qué modelos hay, bajo qué licencia, cómo se ejecuta cada uno y qué dicen las fuentes sobre CPU, español, salida estructurada y SQL. Nada de lo que sigue está construido ni medido aquí: toda cifra de rendimiento es afirmación del fabricante hasta que `comandos.evaluar_preguntas` la mida con el prompt congelado.

Método. Una sola pasada, el 2026-10-27, con lectura directa de fuentes primarias: la documentación de Liquid ([docs.liquid.ai](https://docs.liquid.ai), con su [índice](https://docs.liquid.ai/llms.txt)), su [blog](https://www.liquid.ai/blog) y sus páginas de [modelos](https://www.liquid.ai/models) y [precios](https://www.liquid.ai/pricing), las fichas y los ficheros `LICENSE` del Hugging Face de `LiquidAI` (más la [API del Hub](https://huggingface.co/api/models?author=LiquidAI&sort=lastModified&direction=-1&limit=100) para fechas de creación), la biblioteca y las etiquetas de [Ollama](https://ollama.com/library/lfm3) y sus [notas de versión](https://github.com/ollama/ollama/releases/tag/v0.40.12), la [PR de llama.cpp](https://github.com/ggml-org/llama.cpp/pull/31252) que añade LFM3, la página de Liquid en [OpenRouter](https://openrouter.ai/liquid) y su [API de modelos](https://openrouter.ai/api/v1/models). El texto de la licencia se descargó como fichero de texto (`LICENSE` de cuatro repositorios) y se comparó byte a byte. No se descargaron pesos, no se instaló nada y no se ejecutó Ollama. Las páginas web pasaron por un resumidor automático del harness, así que las citas entre comillas de fichas y documentación son las que ese paso devolvió; la licencia sí se leyó entera. Lo que no se pudo comprobar está en la sección 5.

## 1. Qué modelos existen

Liquid anunció la familia LFM3 hoy, 2026-10-27 ([blog](https://www.liquid.ai/blog/lfm3)): "The first release of the LFM3 family covers models in the 2B parameter range", con seis modelos de unos 2B sobre un mismo tronco (texto, visión, audio, omni y dos modelos de decisión). Los de texto puro que importan para este proyecto son estos (fechas de lanzamiento según el [listado del blog](https://www.liquid.ai/blog); los parámetros y el contexto, de las fichas y de la [tabla de modelos de texto](https://docs.liquid.ai/lfm/models/text-models.md)):

| Modelo | Parámetros | Contexto | Lanzamiento | Notas |
|---|---|---|---|---|
| [LFM3-1.7B](https://huggingface.co/LiquidAI/LFM3-1.7B) | 1,73B densos | 256K | 2026-10-27 | Razona por defecto. Liquid lo propone como sustituto de LFM2.5-2.6B ([deprecaciones](https://docs.liquid.ai/lfm/help/deprecations.md)) |
| [LFM2.5-2.6B](https://huggingface.co/LiquidAI/LFM2.5-2.6B) | 2,69B densos | 131.072 | 2026-08-04 | Marcado como deprecado desde hoy; piensa siempre antes de responder |
| [LFM2.5-1.2B-Instruct](https://huggingface.co/LiquidAI/LFM2.5-1.2B-Instruct) | 1,17B densos | 32.768 | 2026-01-05 (familia LFM2.5) | Sin razonamiento; recomendado por Liquid para chat general ([FAQ](https://docs.liquid.ai/lfm/help/faqs.md)) |
| [LFM2.5-1.2B-Thinking](https://docs.liquid.ai/lfm/models/lfm25-1.2b-thinking) | 1,2B | no consta | 2026-01-20 | Para matemáticas y lógica |
| [LFM2.5-8B-A1B](https://huggingface.co/LiquidAI/LFM2.5-8B-A1B) | 8,3B totales, 1,5B activos (MoE) | 128K | 2026-05-28 | Razona antes de responder |
| [LFM2.5-24B-A2B](https://docs.liquid.ai/lfm/models/text-models.md) | 24B totales, 2B activos (MoE) | 131K | 2026-10-13 | 15 GB en el tag de Ollama: no cabe en la caja de 8 GB |
| LFM2.5-350M y LFM2.5-230M | 350M y 230M | no consta | 2026-03-31 y 2026-06-25 | Pensados para extracción y agentes ligeros ([tabla](https://docs.liquid.ai/lfm/models/text-models.md)); sin ficha leída |

Pesos abiertos: todos los de la tabla tienen repositorio en Hugging Face, y la [biblioteca](https://docs.liquid.ai/lfm/models/complete-library.md) marca como "API" (sin GGUF, MLX ni ONNX) únicamente a `d1-ultra` y `d1.1`, dos modelos de decisión. El blog añade que los modelos base y los posentrenados de LFM3 son de pesos abiertos. Existen además variantes de visión, audio, omni, codificadores, incrustaciones y los "Nanos" de tarea concreta, que no se tratan aquí. La página de [modelos](https://www.liquid.ai/models) lista un modelo de acceso restringido (`LFM2-2.6B-MMAI`, "Request access").

Los modelos "Liquid" que aparecen en OpenRouter con ids como `liquid/lfm-7b` o `liquid/lfm-40b` son una generación anterior; esta nota no los evalúa.

## 2. La licencia

Se llama LFM Open License v1.0, con Liquid AI, Inc. como licenciante. En Hugging Face las fichas muestran el identificador `lfm1.0` y la API del Hub devuelve `other`. Los `LICENSE` de [LFM3-1.7B](https://huggingface.co/LiquidAI/LFM3-1.7B/blob/main/LICENSE), [LFM2.5-2.6B](https://huggingface.co/LiquidAI/LFM2.5-2.6B/blob/main/LICENSE), [LFM2.5-8B-A1B](https://huggingface.co/LiquidAI/LFM2.5-8B-A1B/blob/main/LICENSE) y [LFM2.5-24B-A2B](https://huggingface.co/LiquidAI/LFM2.5-24B-A2B/blob/main/LICENSE) son idénticos byte a byte, y el de [LFM2.5-1.2B-Instruct](https://huggingface.co/LiquidAI/LFM2.5-1.2B-Instruct/blob/main/LICENSE) solo difiere en los finales de línea.

Es una licencia de copia, modificación, sublicencia y redistribución (apartado 2: "perpetual, worldwide, non-exclusive, no-charge, royalty-free, irrevocable copyright license"), con un tope de uso comercial. Las cláusulas que deciden son estas, citadas del fichero:

- Definición: "'Threshold' shall mean annual revenue of 10 million United States dollars ($10,000,000) or more."
- 5(a): "The rights granted under this License for Commercial Use are conditioned upon You or Your Legal Entity not exceeding the Threshold."
- 5(b): "Any Commercial Use of the Work or a Derivative Work by a Legal Entity that exceeds the Threshold is not licensed under this Agreement."
- 5(c): "The Threshold shall not apply to a Qualified Non-Profit Organization's use of the Work or a Derivative Work for Non-Commercial or Research Purposes."
- "Commercial Use" es "any use of the Work for direct or indirect commercial advantage or monetary compensation".
- "Legal Entity" incluye a la entidad y a todas las que la controlan, o están bajo su control o bajo control común, de modo que los ingresos se cuentan a nivel de grupo.
- Redistribución (apartado 4): quien redistribuya la obra o un derivado debe entregar copia de la licencia, marcar los ficheros modificados y conservar los avisos. La redistribución de un derivado puede llevar términos propios siempre que se cumpla lo anterior.
- Terminación (apartado 11): termina automáticamente si se incumple cualquier término.

La [guía de usuario de la licencia](https://docs.liquid.ai/lfm/help/model-license.md) lo resume así: por debajo de 10 millones de dólares de ingresos anuales se usa en producción sin coste; por encima hace falta una licencia comercial (sales@liquid.ai); investigación, pruebas y evaluación internas están permitidas sin licencia comercial; y la licencia abierta no cubre automáticamente el uso comercial de los clientes finales de un tercero. La página de [precios](https://www.liquid.ai/pricing) repite la regla: uso libre por debajo de 10 millones, investigación, educación y organizaciones sin ánimo de lucro sin límite de ingresos. La guía dice que no trata el uso alojado o por API de forma directa, y esta nota no lo interpreta.

Qué significa para el proyecto: si el dueño o su entidad (con el grupo que la controle) factura menos de 10 millones al año, la licencia permite usar los modelos en la demo; si la demo es "Commercial Use" depende de la definición de arriba y de quién la opera, y esta nota no da asesoramiento jurídico. Conviene decidirlo antes de publicar la demo de AWS con un modelo de Liquid, no antes de medirlo en local.

## 3. Cómo ejecutarlos

### 3.1. Hugging Face transformers

El mínimo depende del modelo, y la documentación no es uniforme:

- La [página de transformers](https://docs.liquid.ai/deployment/gpu-inference/transformers.md) da `uv pip install "transformers>=5.2.0" torch accelerate` para sus ejemplos (LFM2.5-1.2B-Instruct y LFM2.5-VL-1.6B). No menciona LFM3.
- Las fichas de [LFM2.5-2.6B](https://huggingface.co/LiquidAI/LFM2.5-2.6B) y [LFM2.5-8B-A1B](https://huggingface.co/LiquidAI/LFM2.5-8B-A1B) dicen `transformers>=5.0.0`.
- La ficha de [LFM3-1.7B](https://huggingface.co/LiquidAI/LFM3-1.7B) no fija versión (solo `# pip install -U transformers accelerate`) y carga con `trust_remote_code=True`: `pipeline("text-generation", model="LiquidAI/LFM3-1.7B", trust_remote_code=True)`. El blog de Liquid lista un fork de `transformers` entre sus repositorios de GitHub ([Liquid4All](https://github.com/Liquid4All)), sin más detalle.

Es la ruta más cara en CPU y no encaja con el servicio por Ollama de la demo; se cita por completitud.

### 3.2. llama.cpp y GGUF

Comandos de la [página de llama.cpp](https://docs.liquid.ai/deployment/on-device/llama-cpp.md):

```
brew install llama.cpp
llama-server -hf LiquidAI/LFM2.5-1.2B-Instruct-GGUF -c 4096 --port 8080
llama-cli -hf LiquidAI/LFM2.5-1.2B-Instruct-GGUF -c 4096 --color -i --temp 0.1 --top-k 50 --repeat-penalty 1.05
```

La página no fija una versión mínima de llama.cpp. Para LFM3, la [ficha del GGUF](https://huggingface.co/LiquidAI/LFM3-1.7B-GGUF) dice "Requires an LFM3-compatible llama.cpp build" y da `llama-cli -hf LiquidAI/LFM3-1.7B-GGUF:Q4_K_M --temp 0.1 --top-k 50 --repeat-penalty 1.1` y `llama-server -hf LiquidAI/LFM3-1.7B-GGUF:Q4_K_M` (servidor compatible con OpenAI). Los tamaños de fichero que lista: Q4_0 (QAD) 1,05 GB, Q4_K_M 1,1 GB, Q5_K_M 1,26 GB, Q6_K 1,43 GB, Q8_0 1,85 GB, F16 3,47 GB.

El soporte de LFM3 entró en llama.cpp con la [PR 31252](https://github.com/ggml-org/llama.cpp/pull/31252), fusionada el 2026-10-27 (commit `19cce6919992fdffd92e0ac152caaf1e2b8f254e`). La PR dice que probó Mac (Metal) y CUDA; no cita ningún resultado en CPU. No identifiqué la primera etiqueta de versión que la incluye. El 2026-10-27 las etiquetas visibles en la [página de versiones](https://github.com/ggml-org/llama.cpp/releases) iban de b11926 a b11936 y ninguna de esas diez coincidía con el hash de la PR (la página solo muestra la cabecera de la lista).

### 3.3. Ollama

Hay dos vías.

Biblioteca de Ollama. Las páginas de [lfm3](https://ollama.com/library/lfm3), [lfm2.5](https://ollama.com/library/lfm2.5) y [lfm2.5-thinking](https://ollama.com/library/lfm2.5-thinking/tags) existen, con estos comandos y etiquetas tal como las lista Ollama:

```
ollama run lfm3                  # lfm3:latest = lfm3:1.7b, 1.7GB, 256K
ollama run lfm2.5:8b             # 5.2GB, 125K   (lfm2.5:latest es lo mismo)
ollama run lfm2.5:24b            # 15GB, 128K
ollama run lfm2.5-thinking:1.2b  # 731MB, 125K (q4_K_M; hay q8_0 de 1.2GB y bf16 de 2.3GB)
```

Las etiquetas de lfm3 en la [lista de tags](https://ollama.com/library/lfm3/tags) son `latest`, `1.7b`, `1.7b-mlx-bf16` (3,5 GB), `1.7b-mxfp8` (2,1 GB) y `1.7b-nvfp4` (1,7 GB), estas tres de MLX. La biblioteca de Ollama no tiene etiqueta del Instruct de 1,2B, del 2,6B ni de los de 350M y 230M. La página de lfm3 no nombra a Liquid como publicador ni da versión mínima de Ollama, así que no puedo confirmar quién construyó esas etiquetas (el readme de lfm2.5 sí dice "a family of hybrid models from Liquid AI").

Limitación importante. Las [notas de la versión 0.40.12 de Ollama](https://github.com/ollama/ollama/releases/tag/v0.40.12) (2026-10-27), la que añade `lfm3`, dicen: "Note: lfm3 and d1 2b are supported on Apple hardware in this release. Support for Linux/Windows coming soon." Es decir, `ollama run lfm3` funciona hoy en el Mac y no en una caja Linux x86 como la `m7i-flex.large`.

Importar desde Hugging Face. La [página de Ollama de Liquid](https://docs.liquid.ai/deployment/on-device/ollama.md) documenta `ollama run hf.co/LiquidAI/LFM2.5-1.2B-Instruct-GGUF`, y la ficha del GGUF de LFM3 da `ollama run hf.co/LiquidAI/LFM3-1.7B-GGUF:Q4_K_M`. La misma página advierte de que Ollama 0.17.0 falla con la arquitectura `lfm2moe` ("missing tensor 'output_norm.weight'") y que los MoE piden v0.17.1-rc0 o posterior, y de que las plantillas de chat, las cuantizaciones y los parámetros propios se fijan con un Modelfile; su ejemplo usa una plantilla de tipo ChatML con `temperature 0.1`, `top_k 50`, `repeat_penalty 1.05` y `stop` en `<|im_end|>` y `<|endoftext|>`.

Para este repo, la [nota de latencia](2026-10-06-demo-latencia.md) registra Ollama 0.35.1 con llama.cpp b11232. Que esa versión no sepa cargar la arquitectura `lfm3` es una inferencia mía a partir de las fechas, no algo que diga una fuente. Hará falta subir de versión de Ollama para LFM3, y en Linux hoy ni así.

### 3.4. vLLM y SGLang

La [página de vLLM](https://docs.liquid.ai/deployment/gpu-inference/vllm.md) da `uv pip install -U vllm` y `vllm serve LiquidAI/LFM2.5-1.2B-Instruct`, con las arquitecturas LFM2.5 desde la v0.23.0, sin `--trust-remote-code`, y dice que vLLM "requires a CUDA GPU": para máquinas solo con CPU recomienda llama.cpp. La ficha de LFM3-1.7B da `pip install vllm` y `vllm serve "LiquidAI/LFM3-1.7B"`. La página no trata la salida estructurada ni la decodificación guiada. SGLang aparece con `python3 -m sglang.launch_server --model-path "LiquidAI/LFM3-1.7B" --host 0.0.0.0 --port 30000`. Ninguna de las dos sirve para la caja sin GPU.

### 3.5. MLX en Apple Silicon

La [página de MLX](https://docs.liquid.ai/deployment/on-device/mlx.md) da `pip install mlx-lm` y `mlx_lm.server --model mlx-community/LFM2-1.2B-8bit --port 8080`, sin versión mínima de mlx-lm. LFM3-1.7B tiene repositorios MLX de Liquid propios en Hugging Face (`LiquidAI/LFM3-1.7B-MLX-4bit`, `-5bit`, `-6bit`, `-8bit` y `-bf16`, creados el 2026-10-27 según la API del Hub), pero la página de MLX de la documentación no los menciona.

### 3.6. ONNX y SDK en dispositivo

La [página de ONNX](https://docs.liquid.ai/deployment/on-device/onnx.md) soporta LFM2.5 y LFM2 de texto, VL, MoE y audio, y no menciona LFM3, aunque el Hub ya tiene `LiquidAI/LFM3-1.7B-ONNX`. Para CPU: `pip install onnxruntime transformers numpy huggingface_hub jinja2` y `uv run lfm2-infer --model ./exports/LFM2.5-1.2B-Instruct-ONNX/onnx/model_q4.onnx`. Liquid declara deprecado el SDK LEAP y su servicio de empaquetado `leap-bundle`, y recomienda "llama.cpp, used directly" y los GGUF de Hugging Face ([deprecaciones](https://docs.liquid.ai/lfm/help/deprecations.md)). Apollo no aparece en la documentación leída.

### 3.7. API alojada

Liquid tiene una consola de API ([console.liquid.ai](https://console.liquid.ai): "$2 in free API credits for new accounts") y la página de [modelos](https://www.liquid.ai/models) dice que se llama "over an OpenAI-compatible endpoint". No encontré en fuentes de Liquid la URL base ni la lista de identificadores de modelo: la landing no los da, y un paquete de PyPI que sugería `https://labs.liquid.ai/api/v1` no pude abrirlo, así que no lo uso. Los precios que publica Liquid en su [página de precios](https://www.liquid.ai/pricing) son solo para `d1`, `d1-ultra` y LFM2.5-24B-A2B (este último, por millón de tokens: 0,05 USD de entrada, 0,025 USD de entrada en caché y 0,70 USD de salida); declara que el precio es el mismo en Liquid Console, OpenRouter y Vercel AI Gateway. La [API pública de modelos de OpenRouter](https://openrouter.ai/api/v1/models) lista, bajo `liquid/`, entre los LFM actuales:

| Id | Contexto | Entrada / salida por millón de tokens | Parámetros que acepta |
|---|---|---|---|
| `liquid/lfm-2.5-2.6b` | 128.000 | 0,35 USD / 0,50 USD | `response_format`, `tools` y `tool_choice` entre otros |
| `liquid/lfm-2.5-2.6b:free` | 65.536 | gratis | los mismos |
| `liquid/lfm-2.5-24b-a2b` | 128.000 | 0,05 USD / 0,70 USD | los mismos |

El endpoint es `POST https://openrouter.ai/api/v1/chat/completions` y la [página de lfm-2.5-2.6b](https://openrouter.ai/liquid/lfm-2.5-2.6b) avisa de que no está disponible por el enrutado en región de la UE. No hay LFM3 en esa lista a fecha de hoy, ni modelo del Instruct de 1,2B con precio verificado. Un traductor remoto requeriría además la segunda clase `Traductor` que ya prevé `traductor.py`.

## 4. Encaje con este proyecto

Lo que exige el traductor actual ([`traductor.py`](../../../src/boe_agent/pregunta/traductor.py)): `POST {url}/api/chat` sin streaming, con `format` igual a un esquema JSON (`sql` y `explicacion`), `think: false`, `keep_alive: -1` y `options` con `temperature 0`, `num_ctx 8192` y `num_predict 512`. El prompt congelado ocupa unos 4.500 tokens, de los que el esquema es el 63 % ([latencia §1](2026-10-06-demo-latencia.md)). La restricción dura en la caja de AWS es el primer arranque en frío con 2 vCPU: la misma nota registra, con `num_thread 2`, "qwen 3b 103.0 s, under by 17 s, with no room for a retry", y para `m7i-flex.large` una estimación de "179 s for a 3B" (cuadro [E], no medida). En precisión, la misma nota recoge sobre qwen 3b "6/20 on dev and 4/10 held-out", y para gemma4 "13/20, 14/20" (primer intento y reintento, con el prompt congelado).

Lo que dicen las fuentes de Liquid sobre cada punto que importa:

| Tema | Qué afirma la fuente | Qué no dice |
|---|---|---|
| Velocidad en CPU | LFM2.5-2.6B: "113 tok/s on an AMD Ryzen CPU" ([ficha](https://huggingface.co/LiquidAI/LFM2.5-2.6B)). LFM2.5-1.2B-Instruct: "239 tok/s decode on AMD CPU", y 335 tok/s de prefill y 70 de decodificación en un Snapdragon Gen4 con llama.cpp Q4_0 ([ficha](https://huggingface.co/LiquidAI/LFM2.5-1.2B-Instruct)). LFM3-1.7B: "at least 2.5x faster prefill and at least 1.8x faster decode" que cada modelo comparado, a 32K de contexto, en AMD Ryzen AI Max+ 395, Apple M5 Max e iPhone 17 Pro, con llama.cpp Q4_0 y descarga a GPU ([ficha](https://huggingface.co/LiquidAI/LFM3-1.7B)). El [blog de LFM3](https://www.liquid.ai/blog/lfm3) cita 14 combinaciones de dispositivo, entre ellas CPU en la nube y Raspberry Pi 5 | Ninguna cifra es de una CPU de 2 vCPU de AWS ni de prompts de 4.500 tokens. La [guía de evaluación de hardware](https://docs.liquid.ai/guides/hardware-evaluation.md) no publica números y recomienda medir "on your target" |
| Español y multilingüe | LFM3-1.7B y LFM2.5-2.6B: 16 idiomas, entre ellos español. LFM2.5-8B-A1B: 10 idiomas con español. LFM2.5-1.2B-Instruct: 8 idiomas con español | Ninguna ficha da una puntuación en español ni en tareas de datos públicos españoles |
| Herramientas | LFM3-1.7B lidera BFCL V4 con 71,39 y ToolSandbox con 80,36 (propias del fabricante). Formato XML tipo `qwen3_coder` en LFM3; llamadas pitónicas entre `<|tool_call_start|>` y `<|tool_call_end|>` en LFM2.5 ([guía de herramientas](https://docs.liquid.ai/lfm/key-concepts/tool-use.md)) | Esta demo no usa llamadas a herramientas |
| Salida estructurada | El blog de LFM3 dice que el aprendizaje por refuerzo cubrió "structured outputs" y la PR de llama.cpp dice haber comprobado "structured output"; las notas de Ollama 0.40.12 describen la familia como "built for local agents, tool calling, and structured output" | La [guía de herramientas](https://docs.liquid.ai/lfm/key-concepts/tool-use.md) dice no tratar `response_format` ni la decodificación restringida, y la ficha de LFM3-1.7B no da formato ni ejemplo. El `format` que usa el traductor lo aplica la gramática del servidor, no el modelo |
| SQL y código | Ninguna ficha ni página de Liquid leída reporta un benchmark de SQL ni de texto a SQL. LFM2.5-2.6B reporta LiveCodeBench v6 (59,41) y LFM3-1.7B "is not recommended for agentic coding or complex multi-step reasoning due to its small size"; LFM2.5-8B-A1B no reporta código y la ficha dice que no es lo mejor para programar intensivo | Si sirven para SQL sobre 32 relaciones en español, no lo dice nadie |

Candidatos que merecen una puntuación si el dueño quiere explorar esto, de menor a mayor riesgo:

1. LFM2.5-1.2B-Instruct (no razona, 1,17B, el prompt de 4.500 tokens cabe en sus 32.768 de contexto). Sin etiqueta de biblioteca de Ollama; se importa con `hf.co/LiquidAI/LFM2.5-1.2B-Instruct-GGUF`. La [documentación de Liquid sobre Ollama](https://docs.liquid.ai/deployment/on-device/ollama.md) lo da como modelo soportado y documenta una imagen Docker de Ollama para CPU; no fija una versión mínima de Ollama para él, y no lo probé en la 0.35.1 del repo.
2. LFM3-1.7B, cuantizado a Q4_K_M (1,1 GB). Es el modelo que Liquid recomienda hoy en lugar de LFM2.5-2.6B y el que dice ser más rápido en prefill, que es el cuello de botella medido en la caja ("prefill 96.3 s" de los 103.0 s con 2 hilos). Sin embargo, `ollama run lfm3` es hoy solo para Apple, y en Linux habría que ejecutar `llama-server` directamente (la nota de latencia §6 ya lo contempla como alternativa) con una compilación posterior a la PR 31252. Razona por defecto: hay que fijar `enable_thinking=False`, y la ficha advierte de que "can be inconsistent". Con `num_predict 512` un razonamiento largo corta la respuesta. Estaría por puntuar en el Mac antes de pensar en la caja.
3. LFM2.5-8B-A1B (5,2 GB en Q4_K_M según Ollama, 1,5B parámetros activos). La memoria de la caja de 8 GB queda justa. El menor número de parámetros activos podría ayudar al prefill, pero es una hipótesis mía sin fuente. Razona antes de responder.
4. Descartados por tamaño o por plazo: LFM2.5-24B-A2B (15 GB), LFM2.5-2.6B (deprecado y más grande que LFM3-1.7B), y los de 350M y 230M, de los que no leí la ficha y que Liquid orienta a extracción y bring-up.

Tres puntos de integración que las fuentes dejan abiertos y que habría que probar: si `think: false` de la petición de Ollama apaga el razonamiento de LFM3 (Ollama anuncia las etiquetas `lfm2.5` con "Tools and thinking" y no detalla si `think: false` basta en `lfm3`); si el `format` con esquema JSON de Ollama funciona con la arquitectura `lfm3` (nada lo contradice y Ollama lo describe como capaz de "structured output", sin prueba); y si `keep_alive: -1` y la caché de prefijo del prompt congelado se comportan como en qwen y gemma4, según los números de la nota de latencia.

La medición correcta es `comandos.evaluar_preguntas` con la partición `desarrollo` y luego la reservada, tras hornear el prompt con `comandos.modelfile`, siguiendo `docs/superpowers/specs/2026-10-06-demo-latencia.md`. No se ejecutó nada de eso aquí.

## 5. Lo que no pude comprobar

- La URL base de la API de Liquid Console, sus identificadores de modelo y su compatibilidad con OpenAI más allá de la frase de la página de modelos. Tampoco hay precios de Liquid para los modelos de texto pequeños fuera de LFM2.5-24B-A2B, `d1` y `d1-ultra`.
- Si el paquete `liquidai` de PyPI es oficial: la página no cargó.
- Quién publica las etiquetas `lfm3`, `lfm2.5` y `lfm2.5-thinking` de la biblioteca de Ollama, y la versión mínima de Ollama que carga `lfm3`.
- La primera etiqueta de llama.cpp que incluye la arquitectura `lfm3`, y cómo se comporta en CPU x86 (la PR solo cita Metal y CUDA). Una búsqueda encontró un aviso de "unknown model architecture: 'lfm3'" en un fork de llama.cpp con un número de compilación (b12301) que no encaja con la numeración de la rama principal de hoy, así que no lo uso como dato.
- Fechas exactas de lanzamiento de cada modelo: uso las del listado del blog. La API del Hub da fechas de creación del repositorio que a veces difieren unos días (LFM2.5-2.6B: 2026-07-28 en el Hub y 2026-08-04 en el blog).
- Los idiomas, el contexto y las puntuaciones de LFM2.5-350M y LFM2.5-230M, y la tabla de rendimiento en CPU de la ficha de LFM2.5-8B-A1B, que es una imagen.
- Los términos completos de uso para despliegue alojado o por API de la licencia: la guía de Liquid no los trata.

## 6. Medido: LFM2.5-1.2B-Instruct, 2026-10-27

El mismo día, en el Mac del dueño con Ollama 0.40.11, LFM2.5-1.2B-Instruct (Q4_K_M desde
`hf.co/LiquidAI/LFM2.5-1.2B-Instruct-GGUF`, horneado con `comandos.modelfile` como
`boe-demo-lfm2512binstructq4km:27f0f04ff1fd`) sacó **0/22 en el primer intento y 0/22 con el
reintento** en el tramo `desarrollo`. gemma4 saca 14/22 y 15/22 con el mismo prompt. De las 22
últimas respuestas, 18 fallaron al ejecutarse porque inventan tablas y columnas, 2 se rechazaron por
traer dos sentencias y 2 devolvieron filas que no coinciden. Respondió rápido (mediana 2,6 s), pero
no sirve como traductor de esta demo. Cifras y salida en
[`hechos-medidos.md`](hechos-medidos.md) y
[`2026-10-27-liquid-ai/`](2026-10-27-liquid-ai/eval-27f0f04ff1fd-lfm25-1.2b-instruct-desarrollo.txt).

LFM3-1.7B no está medido: `lfm3` llega con Ollama 0.40.12 y el Mac tiene la 0.40.11. El dueño
decidió el 2026-10-28 no medirlo. Es poco mayor que el de 1,2B y su ficha dice que "is not
recommended for agentic coding or complex multi-step reasoning due to its small size". Los dos
modelos de LFM2.5 se borraron de Ollama después de medir.
