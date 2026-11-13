# La copia de la demo (127.0.0.1:5434)

La demo lee una **copia** de la base de desarrollo (5433), nunca 5433. La copia
se restaura de un `pg_dump` al primer arranque de un volumen vacío y lleva los
dos roles de `roles_demo.sql` (diseño `docs/superpowers/specs/2026-10-01-demo-web-design.md` §3).

## Hacer el volcado

Sólo lee 5433. Deja fuera `chunk` (DW-14).

```bash
mkdir -p despliegue/datos
docker exec boe-agent-db-1 pg_dump -Fc --exclude-table=chunk -U boe -d boe > despliegue/datos/boe_demo.dump
```

`despliegue/datos/` no se versiona.

## Arrancar y parar

```bash
docker compose -f despliegue/docker-compose.demo.yml up -d db
docker compose -f despliegue/docker-compose.demo.yml ps     # esperar a "healthy"
docker compose -f despliegue/docker-compose.demo.yml stop
```

Antes del primer `up`, el volcado tiene que estar en `despliegue/datos/`: sin él la
restauración falla. `down` sin `-v` quita el contenedor y guarda los datos.

`healthy` llega cuando la restauración y los roles han terminado. Si no llega,
`docker compose -f despliegue/docker-compose.demo.yml logs db` dice por qué.

## Rehacerla desde cero

Hace falta tras un volcado nuevo o un cambio en `roles_demo.sql`: los scripts
de `initdb/` sólo corren con el volumen vacío.

```bash
docker compose -f despliegue/docker-compose.demo.yml down -v
docker compose -f despliegue/docker-compose.demo.yml up -d db
```

`down -v` borra sólo el volumen de la demo (`boe-demo_boe_demo_pgdata`), nunca
el de 5433.

## Conexiones

- Páginas: `postgresql://boe_demo_paginas:boe_demo_paginas@localhost:5434/boe`
- Chat: `postgresql://boe_demo_chat:boe_demo_chat@localhost:5434/boe`

Las claves por defecto se cambian con `BOE_DEMO_CLAVE_ADMIN` (el dueño, `boe`),
`BOE_DEMO_CLAVE_PAGINAS` y `BOE_DEMO_CLAVE_CHAT`, antes del primer arranque.

## Los límites del chat (unidad G1)

Opcionales, leídos por `comandos.web` al arrancar (y `BOE_DEMO_COSTE_MAXIMO` también por
`comandos.evaluar_preguntas`); con un valor mal escrito sale con 2 y nombra la variable. En la
demo empaquetada, `docker-compose.demo.yml` los pasa a `web`: se ponen en la consola antes de
`up`, y sin ponerlos llegan vacíos, que es el valor por defecto:

- `BOE_DEMO_COSTE_MAXIMO` (`10000000`): el coste estimado del plan por encima del cual una
  consulta del modelo no corre; `0` apaga la puerta.
- `BOE_DEMO_PREGUNTAS_POR_MINUTO` (`6`): preguntas por dirección en un minuto deslizante.
- `BOE_DEMO_PREGUNTAS_POR_DIA` (`500`): preguntas de todos en un día UTC.
- `BOE_DEMO_CABECERA_IP` (vacía): la cabecera de la que leer la dirección del cliente
  (`X-Forwarded-For`) **sólo** con un proxy de confianza delante; vacía, cuenta la conexión.
  Se lee el primer valor, así que el proxy ha de **sobrescribir** la cabecera con la
  dirección que ve, no añadirse a la que traiga el cliente: si la añade, el cliente pone
  la suya y cambia de dirección a voluntad (el día y la plaza siguen contando).

`BOE_TRAZAS_ENDPOINT` (vacía) va aparte: puesta, cada llamada al modelo deja una traza
OpenTelemetry con la pregunta, el prompt y el SQL íntegros en el Phoenix local que la
variable nombra (`docker run --rm -d --name phoenix -p 127.0.0.1:6006:6006
arizephoenix/phoenix:latest`; el endpoint es `http://127.0.0.1:6006/v1/traces` y hace
falta el extra `trazas`, que `uv sync --extra dev` trae). Sólo en desarrollo y
evaluación: ningún compose la pasa y **nunca se pone donde escriben visitantes**, porque
el registro no guarda texto tecleado sin tapar
(`docs/superpowers/specs/2026-10-28-trazas-phoenix-design.md` §4).

Una pregunta a la vez llega al modelo: la segunda recibe un 503 con `Retry-After: 5`. Una
copia ya creada (volumen con datos) conserva los roles del fichero con el que arrancó: para
que tenga `boe_demo_definidor` y los límites nuevos, `down -v` y `up`, o `roles_demo.sh`
dentro del contenedor de `db`.

Hasta el 2026-10-19 el contenedor veía `roles_demo.sql` y `roles_demo.sh` por dos montajes de
un solo fichero. Cuando git reescribía el fichero (un `merge`, un `checkout`), el montaje se
quedaba en el de antes y dentro ya no se encontraba (O-8). Desde ese día compose monta la carpeta
`despliegue/` entera en `/despliegue`, y el contenedor ve siempre el fichero de hoy. Un contenedor
creado antes sigue con los montajes viejos hasta que se recrea:
`docker compose -f despliegue/docker-compose.demo.yml up -d db` (sin `down -v`, conserva los datos).

## La demo empaquetada (web + copia)

`web` es la imagen de `despliegue/Dockerfile` (sin datos ni modelo dentro) y escucha en
`127.0.0.1:8000`. Espera a que `db` esté sana y lee sólo los DSN de los dos roles. El modelo
es el Ollama del Mac, al que llega por `host.docker.internal:11434`: Docker en macOS no ve la
GPU. Ese Ollama tiene que aceptar conexiones desde Docker y tener el modelo bajado.

```bash
docker compose -f despliegue/docker-compose.demo.yml up -d --build
docker compose -f despliegue/docker-compose.demo.yml logs web | tail -5   # esperar "modelo … listo"
```

El modelo es `boe-demo-gemma4:27f0f04ff1fd` (DW-20): gemma4 con el prompt de la demo horneado
(DW-19), así que la web envía sólo la pregunta. `BOE_DEMO_MODELO` lo cambia. Si el modelo no
existe en el Ollama del Mac, `web` sale con 2 y lo nombra. Se crea así, con la copia arriba:

```bash
BOE_DEMO_DSN_CHAT=postgresql://boe_demo_chat:boe_demo_chat@localhost:5434/boe uv run python -m boe_agent.comandos.modelfile gemma4:latest > "$TMPDIR/Modelfile"
ollama create boe-demo-gemma4:27f0f04ff1fd -f "$TMPDIR/Modelfile"
```

La etiqueta es la huella del prompt: si el esquema o las reglas cambian, la huella cambia, `web`
no arranca con el modelo viejo (sale con 2) y hay que hornear otro. Con el volumen vacío, el primer
`up` restaura el volcado y aplica los roles antes de que `web` arranque.

*2026-10-17, chat C1 a C8:* la huella pasó a `6e4150687978`. Su `roles_demo.sql` da al chat
`v_anuncio_publicado` (`0033`), así que la copia ha de venir de un volcado de 5433 con `0033` a
`0036` aplicadas y la proyección del BOE rehecha (O-7): primero eso, después un volcado nuevo en
`despliegue/datos/`, `down -v`, `up -d db` y `up -d --build web` con el modelo nuevo horneado. Una
copia anterior no toma los roles nuevos, y el modelo de la huella anterior ya no arranca.

*2026-10-18, segunda ronda del prompt (C9):* la huella pasó a `27f0f04ff1fd`. Cambian una regla nueva, otra
reescrita, una descripción y un ejemplo, no los roles ni las vistas: la misma copia sirve, y basta
hornear el modelo nuevo.

Para parar: `docker compose -f despliegue/docker-compose.demo.yml down` (sin `-v`) quita los
contenedores y guarda la copia; `stop web` sólo para la web. Para descargar el modelo del
Ollama: `curl -s http://localhost:11434/api/generate -d '{"model":"boe-demo-gemma4:27f0f04ff1fd","keep_alive":0}'`.

## En AWS

La misma demo en una instancia del plan gratuito, con qwen2.5-coder 3b en lugar de gemma4 y
`compose.aws.yml` encima de este compose (y, con el interruptor del registro, `compose.cloudwatch.yml`): `despliegue/aws/LEEME.md`.

## La tubería a mano (T2a)

`python -m boe_agent.comandos.tuberia` es la corrida programada contra 5433: la ventana diaria
de cada fuente, la fase semanal cuando toca, la proyección, los recomputos y la tabla `corrida`.
No aplica migraciones y sale con 2 si el esquema no es el que el código espera. T2a la deja
lista para correr a mano; lo que la programa y publica es T2b. Cada paso de abajo es del dueño.

1. Tomar un volcado de 5433 a mano, como dice el paso 1 de `docs/superpowers/specs/carga-de-meses.md`. Va primero: el volcado útil es el anterior a la migración.

2. Aplicar `0042` en 5433. `abrir()` aplica todas las migraciones pendientes (hoy sólo `0042`), y aplicar una migración la congela para siempre, así que lo decide el dueño:

   ```bash
   BOE_AGENT_DSN=postgresql://boe:...@localhost:5433/boe uv run python -c "from boe_agent.db.escritura import abrir; abrir().close()"
   ```

3. Crear el rol `boe_tuberia`. Lo corre el dueño de `migracion` (en 5433, `boe`), un miembro suyo
   o un superusuario: el fichero no pone clave, y se niega (falla) si el rol acabaría con CREATE en
   `public`, una escritura en `migracion` o DELETE o TRUNCATE en alguna tabla. La clave la pone el
   dueño, a mano:

   ```bash
   docker exec -i boe-agent-db-1 psql -v ON_ERROR_STOP=1 -U boe -d boe < despliegue/rol_tuberia.sql
   docker exec -it boe-agent-db-1 psql -U boe -d boe -c '\password boe_tuberia'
   ```

4. Correr con tres variables: `BOE_AGENT_DSN` con el rol `boe_tuberia`, `BOE_TUBERIA_IMAGEN` con el
   commit del que sale el código y `BOE_TUBERIA_DATOS` con un directorio que exista (ahí queda
   `aviso.txt`). Si falta una, sale con 2 antes de conectar.

   ```bash
   BOE_AGENT_DSN=postgresql://boe_tuberia:...@localhost:5433/boe BOE_TUBERIA_IMAGEN=$(git rev-parse HEAD) BOE_TUBERIA_DATOS=$HOME/boe-tuberia uv run python -m boe_agent.comandos.tuberia
   ```

5. Si esa primera corrida no termina y no deja fila (la tabla `corrida` sigue vacía; su `aviso.txt`
   dice que no terminó, salvo si el proceso murió sin llegar a escribirlo), proyectar a mano los
   días que trajo. Nada más los proyectaría: la
   corrida siguiente lee L0 sólo desde su propio comienzo, los días del BOE ya están `hecho` y un
   día de BDNS que no cambió no guarda página nueva. La salida de la corrida lista cada día que
   trajo en su línea (`bdns 2026-11-12: hecho (intentos 1)`); cada fuente se proyecta del primero
   al último de los suyos:

   ```bash
   BOE_AGENT_DSN=postgresql://boe:...@localhost:5433/boe uv run python -m boe_agent.comandos.proyeccion DESDE HASTA
   BOE_AGENT_DSN=postgresql://boe:...@localhost:5433/boe uv run python -m boe_agent.comandos.proyeccion_boe DESDE HASTA
   ```

La primera corrida hace también la parte semanal: la re-barrida profunda de BDNS, del primer
día de la cola hasta 120 días antes de ayer: una sonda por día del rango, unas 560 hoy, una más cada día. Tarda más que una diaria.

Salidas: 0 la corrida quedó `al_dia`; 1 acabó `incompleta`, `fallida` o `parada_dura`, o una
excepción la cortó fuera de un paso; 2 se negó a correr (una variable falta, hay un argumento o
el esquema no es el esperado); 3 otra corrida tiene el cerrojo.
