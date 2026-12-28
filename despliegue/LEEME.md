# La copia de la demo (127.0.0.1:5434)

La demo lee una **copia** de la base de desarrollo (5433), nunca 5433. La copia
se restaura de un `pg_dump` al primer arranque de un volumen vacío y lleva los
dos roles de `roles_demo.sql` (diseño `docs/superpowers/specs/2026-10-01-demo-web-design.md` §3).

## Hacer el volcado

Sólo lee 5433. Deja fuera `chunk` (DW-14) y los privilegios (`--no-privileges`): una vez concedido
`rol_tuberia.sql` a `boe_tuberia` en 5433, un volcado con privilegios no se restaura en 5434, donde ese
rol no existe, y `despliegue/initdb/10-restaurar.sh` usa `--exit-on-error`, así que el arranque falla
después de que `down -v` borrara la copia que servía (diseño T2 §1.5, DT2-15).

```bash
mkdir -p despliegue/datos
docker exec boe-agent-db-1 pg_dump -Fc --exclude-table=chunk --no-privileges -U boe -d boe > despliegue/datos/boe_demo.dump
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

`healthy` llega cuando la restauración y los roles han terminado. Los fallos del chequeo durante los primeros
10 minutos (`start_period`) no cuentan, porque la restauración con `0048` tardó unos 350 s. Si no llega,
`docker compose -f despliegue/docker-compose.demo.yml logs db` dice por qué.

La restauración recalcula además las vistas materializadas `mv_` (`0048`) sobre las filas restauradas, que
son las cifras que leen `/metricas` y `/cobertura` sin periodo. Si alguna queda sin llenar, el arranque falla.

## Rehacerla desde cero

Hace falta tras un volcado nuevo o un cambio en `roles_demo.sql`: los scripts
de `initdb/` sólo corren con el volumen vacío.

```bash
docker compose -f despliegue/docker-compose.demo.yml down -v
docker compose -f despliegue/docker-compose.demo.yml up -d db
```

`down -v` borra sólo el volumen de la demo (`boe-demo_boe_demo_pgdata`), nunca
el de 5433.

Si un script de `initdb/` falla, el volumen ya no está vacío y un `up` posterior no vuelve a correrlos, así que
la copia puede salir `healthy` a medias. Hay que repetir `down -v`. (Visto en el código, sin probar.)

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

El modelo es `boe-demo-gemma4:a4e4116658fd` (DW-20): gemma4 con el prompt de la demo horneado
(DW-19), así que la web envía sólo la pregunta. `BOE_DEMO_MODELO` lo cambia. Si el modelo no
existe en el Ollama del Mac, `web` sale con 2 y lo nombra. Se crea así, con la copia arriba:

```bash
BOE_DEMO_DSN_CHAT=postgresql://boe_demo_chat:boe_demo_chat@localhost:5434/boe uv run python -m boe_agent.comandos.modelfile gemma4:latest > "$TMPDIR/Modelfile"
ollama create boe-demo-gemma4:a4e4116658fd -f "$TMPDIR/Modelfile"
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

*2026-11-14, T2c:* la web ya no necesita reiniciarse cuando una corrida o una restauración cambian la
copia. Cada petición le deja mirar, como mucho una vez por minuto y en un hilo aparte, el sello de la
copia (el arranque de su servidor, el oid de su base y la corrida más nueva); si cambió, vuelve a leer
el bloque del periodo, las listas cerradas y los NIF de los órganos, y el registro dice `web.recarga`.
Si la lectura falla, el registro dice `web.recarga_fallida` y la espera hasta el siguiente intento se
dobla con cada fallo seguido, hasta 32 minutos.
Sigue haciendo falta reiniciarla cuando una migración llega a la copia: el texto del esquema va en el
prompt horneado y no se recarga. `/` y `/cobertura` dicen cuándo acabó la última corrida, con qué
resultado y hasta qué día están al día los datos. La copia ha de restaurarse con un `roles_demo.sql` de
T2c o posterior, que da al rol de las páginas cuatro columnas de `corrida`; una imagen `tuberia` más
vieja que la web deja la copia sin ese permiso, y la línea lo dice («Esta copia no deja a la web leer
sus corridas»). Construir las dos del mismo commit lo evita.

*2026-12-22, los hashes de `concesion` fuera del chat:* la huella pasó a `a4e4116658fd`. La vista de
`concesion` que lee el chat ya no lleva `content_hash` ni `fila_hash`. No hay migración, así que sirve la
misma copia. Los pasos, con este commit en el checkout del que se levantó la demo:

1. Reconstruir `boe-tuberia:fijada` de este commit («Construir la imagen»). La imagen lleva dentro su
   `roles_demo.sql`, y una anterior devuelve las dos columnas al chat cuando publica.
2. Parar la web y aplicar los roles otra vez:

   ```bash
   docker compose -f despliegue/docker-compose.demo.yml stop web
   docker compose -f despliegue/docker-compose.demo.yml up -d db
   docker compose -f despliegue/docker-compose.demo.yml exec db bash /despliegue/roles_demo.sh
   ```

3. Hornear el modelo nuevo, como arriba.
4. Levantar la web con `docker compose -f despliegue/docker-compose.demo.yml up -d --build web`. Si la web se
   lanza desde `.claude/launch.json`, se para allí en el paso 2, y su `BOE_DEMO_MODELO` pasa a llevar la huella nueva.

Para parar: `docker compose -f despliegue/docker-compose.demo.yml down` (sin `-v`) quita los
contenedores y guarda la copia; `stop web` sólo para la web. Para descargar el modelo del
Ollama: `curl -s http://localhost:11434/api/generate -d '{"model":"boe-demo-gemma4:a4e4116658fd","keep_alive":0}'`.

## En AWS

La misma demo en una instancia del plan gratuito, con qwen2.5-coder 3b en lugar de gemma4 y
`compose.aws.yml` encima de este compose (y, con el interruptor del registro, `compose.cloudwatch.yml`): `despliegue/aws/LEEME.md`.

## La tubería a mano (T2a)

`python -m boe_agent.comandos.tuberia` es la corrida programada contra 5433: la ventana diaria
de cada fuente, la fase semanal cuando toca, la proyección, los recomputos y la tabla `corrida`.
No aplica migraciones y sale con 2 si el esquema no es el que el código espera. T2a la dejó
lista para correr a mano; T2b la programa en el Mac y le añade la copia de seguridad y la
publicación (sección siguiente). Cada paso de abajo es del dueño.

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

4. Correr la imagen, desde la raíz del repositorio. Antes hacen falta la imagen `boe-tuberia:fijada` y el
   fichero de entorno `~/.config/boe-agent/tuberia.env`, que explica la sección *La tubería en el Mac*
   (más abajo: *El fichero de entorno* y *Construir la imagen*); hazlos primero. La corrida hace la copia
   de seguridad con `pg_dump` 16 y publica con los roles de `/app/despliegue/roles_demo.sql`, y el Mac no
   tiene ni lo uno ni lo otro, así que va dentro de la imagen. Si falta una variable del fichero, sale con
   2 antes de conectar.

   ```bash
   docker run --rm --name boe-tuberia --env-file ~/.config/boe-agent/tuberia.env -v "$PWD/despliegue/datos:/datos" boe-tuberia:fijada
   ```

   Es el mismo nombre de contenedor que usa el envoltorio, así que una corrida a mano y una programada
   no se pisan sin que Docker lo diga. Con el trabajo de launchd instalado,
   `launchctl kickstart -k gui/$UID/es.boe-agent.tuberia` hace lo mismo y además publica el aviso. La
   forma `uv run python -m boe_agent.comandos.tuberia` es la excepción: pide el cliente de PostgreSQL 16 en
   el `PATH`, el fichero de roles en esa ruta y las cuatro variables (`BOE_AGENT_DSN`,
   `BOE_TUBERIA_DSN_COPIA`, `BOE_TUBERIA_IMAGEN`, `BOE_TUBERIA_DATOS`).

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
día de la cola hasta 180 días antes de ayer: una sonda por día del rango, unas 540 a 2026-12-21, una más cada día. Tarda más que una diaria.

Salidas: 0 la corrida quedó `al_dia` y no falló ni al reparar la copia local ni al publicar; 1 acabó
`incompleta`, `fallida` o `parada_dura`, quedó `al_dia` con uno de esos dos fallos, o una
excepción la cortó fuera de un paso; 2 se negó a correr (una variable falta, hay un argumento o
el esquema no es el esperado); 3 otra corrida tiene el cerrojo.

## La tubería en el Mac (T2b)

Un trabajo de launchd, `es.boe-agent.tuberia`, corre cada día a las 09:00 (y al instalarlo) el
envoltorio `despliegue/mac/tuberia.sh`. El envoltorio espera a que Docker conteste y a que
`boe-agent-db-1` esté `healthy`, corre la imagen `boe-tuberia:fijada` y publica en el Centro de
notificaciones el `aviso.txt` que la imagen deja. La corrida hace, por orden: repara la copia de 5434 si un cambio de
base quedó a medias por una caída o con la base vieja sin borrar, la copia de seguridad de
5433 (si falla, la corrida acaba `fallida` y no escribe nada más que su fila), la ventana diaria de
cada fuente, la proyección, los recomputos y la puerta. Cuando la puerta deja publicar, sustituye
`despliegue/datos/boe_demo.dump` y rehace la copia de 5434 al lado de la que sirve, con un cambio de
nombre al final. Instalarlo es del dueño: es su permiso permanente para la corrida `[live, writes]`.

### El fichero de entorno

Vive fuera del repositorio, con modo 600 (el envoltorio se niega, con salida 69, a leer uno con otro
modo). Por defecto es `~/.config/boe-agent/tuberia.env`; `BOE_TUBERIA_FICHERO_ENTORNO` lo cambia.
Lleva sólo los dos DSN, sin comillas y sin `export` porque lo lee `docker run --env-file`, y con
`host.docker.internal` como host, ya que la corrida va dentro de un contenedor:

```bash
mkdir -p ~/.config/boe-agent
cat > ~/.config/boe-agent/tuberia.env <<'FIN'
BOE_AGENT_DSN=postgresql://boe_tuberia:<clave>@host.docker.internal:5433/boe
BOE_TUBERIA_DSN_COPIA=postgresql://boe:<clave_admin>@host.docker.internal:5434/postgres
FIN
chmod 600 ~/.config/boe-agent/tuberia.env
```

La imagen pone `BOE_TUBERIA_DATOS=/datos` y `BOE_TUBERIA_IMAGEN` con el commit de su construcción; el
envoltorio monta `despliegue/datos` en `/datos`. El rol `boe_tuberia` y `0042` son los pasos 2 y 3 de
*La tubería a mano*.

La copia de 5434 necesita su base `boe`, que el compose de la demo crea en su primer arranque
(*La demo empaquetada*). Sin ella cada corrida falla el cambio de base con
`publicacion:copia_local:OperationalError` y no publica nada. 5434 "no contesta" sólo si nada escucha
en su host y su puerto (la parada que hace el dueño a propósito): entonces la corrida publica el
volcado solo, deja una línea en el informe y no cambia su código de salida. Además añade el aviso
`copia_local_parada`, nuevo sólo cuando la corrida anterior no lo tenía: avisa una vez por parada.
Así un DSN con `localhost:5434` (dentro del contenedor no llega) o un puerto mal escrito no se queda
callado para siempre. Una clave equivocada, un
nombre de host que no se resuelve o una base que falta no son una parada: son un fallo con su aviso
y salida 1.

### Construir la imagen

La imagen sale de un commit elegido, no del árbol de trabajo:

```bash
git archive <commit> | docker build --target tuberia --build-arg COMMIT=<commit> -t boe-tuberia:<commit> -f despliegue/Dockerfile -
docker tag boe-tuberia:<commit> boe-tuberia:fijada
```

El envoltorio corre siempre `boe-tuberia:fijada`; cambiar de versión es repetir el `docker tag`.

### Instalar y desinstalar

El plist lleva dos marcas, `@REPOSITORIO@` (la raíz de este repositorio) y `@REGISTROS@` (el
directorio de registros). El `sed` usa `$PWD`, así que se corre desde la raíz del repositorio, y la ruta del repositorio no
puede llevar `&`, `|` ni `<`: la sustitución del `sed` y el XML del plist los leerían como sintaxis. launchd no crea el directorio de `StandardOutPath`, así que se crea antes
del `bootstrap`:

```bash
mkdir -p ~/Library/Logs/boe-agent
sed -e "s|@REPOSITORIO@|$PWD|" -e "s|@REGISTROS@|$HOME/Library/Logs/boe-agent|" despliegue/mac/es.boe-agent.tuberia.plist > ~/Library/LaunchAgents/es.boe-agent.tuberia.plist
launchctl bootstrap gui/$UID ~/Library/LaunchAgents/es.boe-agent.tuberia.plist
```

El plist lleva `RunAtLoad`: el `bootstrap` lanza ya una corrida. Para reinstalarlo tras editar el plist
hay que quitarlo antes (un `bootstrap` de una etiqueta cargada falla). Para quitarlo:

```bash
launchctl bootout gui/$UID/es.boe-agent.tuberia
rm ~/Library/LaunchAgents/es.boe-agent.tuberia.plist
```

Una primera corrida a voluntad, sin esperar a las 09:00: `launchctl kickstart -k gui/$UID/es.boe-agent.tuberia`
(`-k` manda TERM al envoltorio que esté corriendo, y desde T2d el envoltorio para su contenedor con
`docker stop` antes de salir con 143; ver *Cuando una corrida no acaba*).

### Dónde queda cada cosa

- Registro del día: `~/Library/Logs/boe-agent/tuberia-AAAA-MM-DD.log`, con la salida de la imagen.
  `launchd.log` en el mismo directorio guarda lo que launchd mismo escribe.
- Copias de seguridad de 5433: `despliegue/datos/copias/boe-5433-AAAAMMDDTHHMMSSZ.dump`. Se leen
  enteras antes de ocupar su nombre y se conservan las siete últimas; la rotación sólo toca
  nombres de esa forma, no una copia con nombre a mano, y nunca borra la copia recién escrita. Un
  `.parcial` que dejó una corrida muerta se borra antes de la copia siguiente.
- `despliegue/datos/boe_demo.dump` (el volcado sin `chunk` y sin privilegios) y
  `despliegue/datos/aviso.txt`.

El envoltorio sale con el código del contenedor (0 al día, 1 cualquier otro resultado salvo el rechazo, o un `al_dia` cuya reparación o publicación falló, 2 rechazo por
esquema o variable ausente, 3 otra orden tenía el cerrojo) o con 69 si se niega a correr (fichero de
entorno ausente o con otro modo, Docker o la base 5433 no listos tras `BOE_TUBERIA_ESPERA` segundos,
300 por defecto, o una de sus variables numéricas no es un entero válido), con 124 si la corrida
pasó su plazo y el envoltorio la paró, o con 128 más el número de la señal (143 para TERM, 130 para
INT, 129 para HUP) si al envoltorio le llegó una señal y paró el contenedor. Las notificaciones del 2, del 3 y la de otro código sin aviso nombran el código; las del 69 dicen el motivo, sin el número. Una carga a mano de `carga-de-meses.md` que
tenga el cerrojo hace que la corrida de las 09:00 salga con 3; no espera.

### Cuando una corrida no acaba (T2d)

launchd no arranca otra corrida mientras el envoltorio sigue vivo, así que una corrida colgada pararía
todas las siguientes sin decir nada. El envoltorio pone plazo a todo lo que llama:

- Cada sonda de la espera (`docker info`, `docker inspect`) lleva lo que queda de `BOE_TUBERIA_ESPERA`,
  y al menos cinco segundos: un Docker que no contesta acaba en la negativa 69 con su aviso.
- La corrida lleva `BOE_TUBERIA_PLAZO` pasos de un segundo, 21.600 por defecto, unas 6 horas con el Mac
  despierto: el envoltorio cuenta pasos y no la hora, así que una noche con la tapa cerrada no gasta el
  plazo. Una corrida semanal hoy tarda unas 1 h 20 min si cada petición cuesta el segundo que `red/cliente.py`
  deja entre dos arranques; es un suelo, porque la latencia de BDNS por página no está medida. Seis horas
  darían unos 5,6 s a cada una de las 3.853 peticiones del re-barrido profundo, y algo menos contando las de
  las ventanas diarias y el resto del trabajo. Si `corrida.cuentas` enseña una semanal de más de 3 horas,
  conviene subir el plazo.
- Cuando el plazo se agota, el envoltorio anota la línea en el registro del día, corre
  `docker stop -t 60 boe-tuberia` (la corrida recibe TERM y cierra su conexión; una sesión que estaba a mitad
  de una sentencia guarda el cerrojo hasta que el servidor ve que su cliente se fue, como mucho unos 10 s
  después, por `client_connection_check_interval`; a los 60 s Docker la mata), mata su propio cliente si sigue
  vivo, publica un aviso y sale con 124.
  `BOE_TUBERIA_GRACIA` cambia esos 60 s; el plist pone `ExitTimeOut` en 300 para que un `bootout` o un
  `kickstart -k` dejen terminar esa parada, y una `GRACIA` mayor pide subirlo también.
- Si Docker tampoco contesta al `docker stop`, el aviso dice que `boe-tuberia` puede seguir corriendo. La
  corrida siguiente fallará entonces con el código 125 por el nombre del contenedor, con su aviso de cada
  día, hasta que el dueño lo pare (`docker stop boe-tuberia`). El envoltorio no lo borra solo porque la
  corrida a mano usa el mismo nombre.

Una corrida parada así no deja su fila en `corrida` si se paró antes de escribirla (la escribe justo antes
de publicar; una parada durante la publicación la deja escrita). En los dos casos no hace falta nada a mano: la siguiente cobra un
intento al día que quedó `en_curso`, el cerrojo cae con la sesión (aunque el cliente muriera a mitad de una
sentencia, como mucho unos 10 s después, por `client_connection_check_interval`), `reparar` deshace un cambio de base de
5434 a medias, y la proyección lee L0 desde el corte de la última proyección terminada, así que proyecta lo
que la corrida parada trajo. Sólo la primera corrida de todas no tiene ese corte (paso 5 de *La tubería a
mano*). Mientras tanto la línea de `/` y `/cobertura` enseña la corrida anterior y, si los datos se quedan
más de dos días atrás, lo dice.

Dentro del contenedor hay otros dos plazos, para que la corrida misma anote el fallo en su fila: cada
`pg_dump` y cada `pg_restore` se mata a los 1.800 s (`VolcadoIlegible`, que deja la corrida `fallida` con
`copia:VolcadoIlegible` si es la copia de seguridad, o un aviso `publicacion:...` si es la publicación), y
las sesiones de la corrida esperan un bloqueo como mucho 5 minutos (`lock_timeout`): un `psql` olvidado con
una transacción abierta acaba en un paso fallido con `LockNotAvailable`, no en una corrida colgada.

Las sesiones llevan además `client_connection_check_interval` de 10 s. Matar al cliente de una sentencia
larga no para la sentencia: el servidor la sigue ejecutando, y su sesión guarda el cerrojo de corrida hasta
que acaba, con lo que cada corrida siguiente saldría con 3. Con esa opción el servidor mira el cliente cada
10 s durante una sentencia, ve que se fue, la cancela y suelta el cerrojo. Sólo actúa cuando el cliente se
fue: una sesión ajena a la corrida que tiene un bloqueo (el `psql` olvidado) sigue siendo el caso del
`lock_timeout`.

`BOE_TUBERIA_RUTAS_DOCKER` es la lista, separada por `:`, donde el envoltorio busca `docker` además
del `PATH` de launchd (`/usr/bin:/bin:/usr/sbin:/sbin`). Por defecto
`/usr/local/bin:/opt/homebrew/bin:/Applications/Docker.app/Contents/Resources/bin`, añadidos al final.

### Dos cosas por comprobar en este Mac

- Privacidad de macOS (TCC). Un LaunchAgent que corre `/bin/bash` sobre un guion bajo `~/Desktop`,
  `~/Documents` o `~/Downloads` probablemente lo rechaza macOS, sin notificación y con
  `Operation not permitted` en `launchd.log`. No está comprobado en este Mac, y el repositorio vive
  bajo `~/Desktop/projects`. El dueño puede dar a `/bin/bash` acceso total al disco o mover el
  repositorio fuera de esas carpetas. El primer `launchctl kickstart` dice cuál es el caso.
- La frescura del aviso. El envoltorio publica `aviso.txt` sólo si su fecha de modificación no es
  anterior al comienzo de su corrida, en segundos enteros. Si el reloj de la máquina virtual de
  Docker va por detrás del del Mac tras una suspensión, un aviso nuevo puede parecer viejo y no
  publicarse; el código de salida y el registro siguen diciendo lo que pasó.

### Restaurar una copia de seguridad a mano

La copia es de 5433 entera y con sus privilegios, así que sus `GRANT` nombran roles. En una base
vacía, el rol `boe_tuberia` (y los que nombre el volcado) tiene que existir antes. Si no existe, se añade
`-x` al `pg_restore` y se pierden los privilegios:

```bash
docker exec boe-agent-db-1 createdb -U boe boe_restaurada
docker exec -i boe-agent-db-1 pg_restore -U boe -d boe_restaurada < despliegue/datos/copias/boe-5433-AAAAMMDDTHHMMSSZ.dump
```

Eso deja la copia al lado y no toca `boe`; cambiarla por `boe` es una decisión del dueño, con el
volcado previo de `carga-de-meses.md`.
