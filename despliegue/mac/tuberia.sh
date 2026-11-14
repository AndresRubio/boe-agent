#!/bin/bash
# Envoltorio de la tubería programada en el Mac: espera a Docker y a la base 5433,
# corre el contenedor `boe-tuberia:fijada`, deja su salida en un registro del día y
# publica en el Centro de notificaciones el `aviso.txt` que el contenedor escribe.
#
# Salida: el código del contenedor (0 al día; 1 incompleta o fallida, o un fallo al
# reparar la copia local o al publicar con cualquier resultado; 2 rechazo por esquema
# o variable ausente; 3 otra orden tenía el cerrojo), o 69 si el propio
# envoltorio se niega a correr (falta el fichero de entorno, tiene un modo distinto
# de 600, una de sus variables numéricas no es válida, o Docker o la base
# 5433 no estuvieron listos a tiempo), o 124 si la corrida pasó su plazo y el
# envoltorio paró el contenedor, o 128 más el número de la señal (143, 130, 129) si
# el envoltorio recibió TERM, INT o HUP y paró el contenedor antes de salir. Una señal
# que llega cuando la corrida ya terminó no para nada: queda en el registro y el
# envoltorio sigue con el código de la corrida.
#
# Por qué `bash` y `set -u` sin `set -e`: macOS trae bash 3.2, y el código del
# contenedor se lee después de la corrida, así que un fallo no puede cortar el script.
#
# Variables, con su valor por omisión:
#   BOE_TUBERIA_FICHERO_ENTORNO  $HOME/.config/boe-agent/tuberia.env
#   BOE_TUBERIA_REGISTROS        $HOME/Library/Logs/boe-agent
#   BOE_TUBERIA_ESPERA           300 (segundos)
#   BOE_TUBERIA_PLAZO            21600 (pasos de un segundo, unas 6 h) que puede durar la corrida
#   BOE_TUBERIA_GRACIA           60 (segundos) que `docker stop` da al contenedor, y que
#                                esperan `osascript` y el cliente de `docker run` tras la parada
# Las tres ESPERA, PLAZO y GRACIA son enteros de hasta 9 cifras (más largos desbordan la
# aritmética de bash 3.2); PLAZO y GRACIA no pueden ser 0.
# Por qué el plist pone `ExitTimeOut` en 300: launchd mata el grupo del trabajo ese número de
# segundos después de su TERM, y una parada lenta gasta 4 veces GRACIA (`docker stop`, su
# abandono, la espera al cliente y el aviso), 240 s con 60. Con una GRACIA mayor hay que
# subir también el `ExitTimeOut` del plist.

set -u

# launchd da a un agente de usuario solo `/usr/bin:/bin:/usr/sbin:/sbin`, y `docker` es un
# enlace de Docker Desktop en `/usr/local/bin`. Se añaden los directorios de Docker al
# final del PATH (al final, para que unos programas falsos puestos antes sigan ganando).
#   BOE_TUBERIA_RUTAS_DOCKER  /usr/local/bin:/opt/homebrew/bin:/Applications/Docker.app/Contents/Resources/bin
PATH="$PATH:${BOE_TUBERIA_RUTAS_DOCKER:-/usr/local/bin:/opt/homebrew/bin:/Applications/Docker.app/Contents/Resources/bin}"

REPOSITORIO=$(cd "$(dirname "$0")/../.." && pwd -P)
FICHERO_ENTORNO=${BOE_TUBERIA_FICHERO_ENTORNO:-$HOME/.config/boe-agent/tuberia.env}
REGISTROS=${BOE_TUBERIA_REGISTROS:-$HOME/Library/Logs/boe-agent}
ESPERA=${BOE_TUBERIA_ESPERA:-300}
PLAZO_CRUDO=${BOE_TUBERIA_PLAZO:-21600}
GRACIA_CRUDA=${BOE_TUBERIA_GRACIA:-60}
# Por qué vale 60 hasta validarla: un rechazo anterior a la validación ya publica un aviso,
# y `avisar` necesita un plazo que sea un número.
GRACIA=60
DATOS=$REPOSITORIO/despliegue/datos
CONTENEDOR_BASE=boe-agent-db-1
CONTENEDOR_TUBERIA=boe-tuberia
REGISTRO=$REGISTROS/tuberia-$(date +%Y-%m-%d).log

mkdir -p "$REGISTROS" "$DATOS"

# Escribe una línea en el registro del día.
registrar() {
    printf '%s\n' "$1" >> "$REGISTRO"
}

# Cierra la corrida en el registro: la línea de fin con el código $1.
registrar_fin() {
    registrar "== $(date '+%Y-%m-%d %H:%M:%S') tubería: fin con código $1"
}

# Espera a que muera el proceso $1, hasta $2 pasos de un segundo. Devuelve 0 si murió y 1 si
# sigue vivo. Por qué pasos y no `$SECONDS` (DT2d-3): un paso cuenta uno aunque dure más, así
# que un Mac que duerme a mitad de la corrida no gasta el plazo. Las cinco primeras sondas de
# una décima no cuentan: una orden corta (`docker info`) termina antes y no cuesta un segundo.
esperar() {
    local pid=$1 limite=$2 pasos=0 rapidas=0
    while kill -0 "$pid" 2> /dev/null; do
        if [ "$rapidas" -lt 5 ]; then
            sleep 0.1
            rapidas=$((rapidas + 1))
            continue
        fi
        if [ "$pasos" -ge "$limite" ]; then
            return 1
        fi
        sleep 1
        pasos=$((pasos + 1))
    done
    return 0
}

# Corre una orden con un plazo de $1 pasos de un segundo: `con_plazo N orden...`. Devuelve el
# código de la orden, o 124 si agotó el plazo: entonces le manda TERM, un paso después KILL, y la recoge.
# Por qué la orden va al fondo dentro de la función: así su salida sigue por el mismo tubo, y
# `estado=$(con_plazo ...)` sigue leyéndola.
con_plazo() {
    local limite=$1 pid
    shift
    "$@" &
    pid=$!
    if esperar "$pid" "$limite"; then
        wait "$pid"
        return $?
    fi
    kill -TERM "$pid" 2> /dev/null
    if ! esperar "$pid" 1; then
        kill -KILL "$pid" 2> /dev/null
    fi
    { wait "$pid"; } 2> /dev/null
    return 124
}

# Publica un texto en el Centro de notificaciones.
# Por qué el texto va como argumento (`on run argv`): el guion de AppleScript es siempre
# el mismo, así que ninguna comilla ni barra del texto puede salirse y ejecutar nada.
# Por qué no `system attribute`: lee la variable de entorno como MacRoman y estropea las
# tildes de cada aviso (`í` llega como `√≠`); el argumento llega en UTF-8.
# Un fallo al publicar no cambia el código de salida, pero deja su código en el registro
# (124 si `osascript` no contestó en `GRACIA` pasos).
avisar() {
    con_plazo "$GRACIA" osascript -e 'on run argv' \
        -e 'display notification (item 1 of argv) with title "boe-agent"' \
        -e 'end run' -- "$1" > /dev/null 2>&1
    publicado=$?
    if [ "$publicado" -ne 0 ]; then
        registrar "No se pudo publicar el aviso: osascript salió con código $publicado."
    fi
}

# Anota el motivo, avisa y sale con 69 sin haber corrido el contenedor.
negarse() {
    registrar "$1"
    avisar "$1"
    exit 69
}

# El modo del fichero en octal. Por qué dos formas: `stat -c %a` es la de Linux (y la de
# GNU stat) y `stat -f %Lp` la de macOS; se prueba la primera y, si falla, la segunda.
modo_de() {
    stat -c %a "$1" 2> /dev/null || stat -f %Lp "$1" 2> /dev/null
}

# Los pasos que quedan de `ESPERA`, al menos `SONDA_MINIMA`, para el plazo de cada sonda.
# Por qué un mínimo: una sonda sana tarda un segundo o dos en un Mac cargado, y la última sonda
# de la espera, la que llega con casi nada de `ESPERA`, no debe cortarse sólo por eso.
SONDA_MINIMA=5
quedan() {
    local n=$((ESPERA - (SECONDS - inicio)))
    if [ "$n" -lt "$SONDA_MINIMA" ]; then
        n=$SONDA_MINIMA
    fi
    echo "$n"
}

# Dice si Docker contesta y la base 5433 está sana; si no, deja el motivo en `causa`.
# Cada sonda lleva plazo: un Docker colgado no cuelga la espera. Una sonda puede pasarse de
# `ESPERA` en `SONDA_MINIMA` pasos más su TERM y su KILL, no más.
causa=""
listo() {
    if ! con_plazo "$(quedan)" docker info > /dev/null 2>&1; then
        causa="Docker no contestó"
        return 1
    fi
    estado=$(con_plazo "$(quedan)" docker inspect -f '{{.State.Health.Status}}' "$CONTENEDOR_BASE" 2> /dev/null)
    if [ "$?" -eq 124 ]; then
        causa="Docker no contestó a docker inspect"
        return 1
    fi
    if [ "$estado" != "healthy" ]; then
        causa="$CONTENEDOR_BASE no estaba healthy"
        return 1
    fi
    return 0
}

registrar "== $(date '+%Y-%m-%d %H:%M:%S') tubería: inicio"

# Marcador de inicio, en el directorio temporal y borrado al salir.
marca=$(mktemp "${TMPDIR:-/tmp}/boe-tuberia-marca.XXXXXX") || negarse "La tubería no corrió: no se pudo crear el marcador de inicio."
trap 'rm -f "$marca"' EXIT

if [ ! -f "$FICHERO_ENTORNO" ]; then
    negarse "La tubería no corrió: no existe el fichero de entorno $FICHERO_ENTORNO."
fi
modo=$(modo_de "$FICHERO_ENTORNO")
if [ "$modo" != "600" ]; then
    negarse "La tubería no corrió: el fichero de entorno $FICHERO_ENTORNO debe tener modo 600 y tiene ${modo:-desconocido}."
fi

# Por qué se comprueba aquí: con `set -u`, una espera que no es un número entero hace
# abortar la aritmética del bucle con la salida 1 y sin aviso.
case "$ESPERA" in
    ''|*[!0-9]*)
        negarse "La tubería no corrió: BOE_TUBERIA_ESPERA debe ser un número entero de segundos, de hasta 9 cifras, y vale $ESPERA."
        ;;
esac
# Por qué 9 cifras: con más, la aritmética de bash 3.2 puede desbordar a un número negativo.
if [ "${#ESPERA}" -gt 9 ]; then
    negarse "La tubería no corrió: BOE_TUBERIA_ESPERA debe ser un número entero de segundos, de hasta 9 cifras, y vale $ESPERA."
fi
# Por qué `10#`: bash lee `08` y `09` como octal inválido y falla en la aritmética del bucle.
ESPERA=$((10#$ESPERA))

# `BOE_TUBERIA_PLAZO` y `BOE_TUBERIA_GRACIA`: lo mismo, y además un 0 se rechaza (un plazo de 0
# pasos pararía la corrida al arrancar, y una gracia de 0 mataría `docker stop` sin darle tiempo).
validar_positivo() {
    case "$2" in
        ''|*[!0-9]*)
            negarse "La tubería no corrió: $1 debe ser un número entero positivo de hasta 9 cifras y vale $2."
            ;;
    esac
    if [ "${#2}" -gt 9 ] || [ "$((10#$2))" -eq 0 ]; then
        negarse "La tubería no corrió: $1 debe ser un número entero positivo de hasta 9 cifras y vale $2."
    fi
}
validar_positivo BOE_TUBERIA_PLAZO "$PLAZO_CRUDO"
validar_positivo BOE_TUBERIA_GRACIA "$GRACIA_CRUDA"
PLAZO=$((10#$PLAZO_CRUDO))
GRACIA=$((10#$GRACIA_CRUDA))

# Espera a Docker y a la base, con una sonda cada 5 s hasta agotar `ESPERA`.
inicio=$SECONDS
while ! listo; do
    restante=$((ESPERA - (SECONDS - inicio)))
    if [ "$restante" -le 0 ]; then
        negarse "La tubería no corrió: $causa tras ${ESPERA} s."
    fi
    paso=5
    if [ "$restante" -lt "$paso" ]; then
        paso=$restante
    fi
    sleep "$paso"
done

# Para el contenedor y el cliente de `docker run`. Lo comparten el plazo y las señales.
# `docker stop -t GRACIA` manda TERM y, pasada la gracia, KILL; si el demonio no contesta
# en el doble de la gracia se le abandona. Después se espera al cliente `GRACIA` pasos y,
# si sigue vivo, se le mata con sus hijos. Deja en `parada_fallida` un 1 si `docker stop` falló.
pid_corrida=""
corrida_acabada=0
parando=0
parada_fallida=0
parar() {
    parando=1
    con_plazo $((2 * GRACIA)) docker stop -t "$GRACIA" "$CONTENEDOR_TUBERIA" >> "$REGISTRO" 2>&1
    parada=$?
    registrar "docker stop salió con código $parada."
    if [ "$parada" -ne 0 ]; then
        parada_fallida=1
    fi
    if [ -n "$pid_corrida" ]; then
        if ! esperar "$pid_corrida" "$GRACIA"; then
            registrar "El cliente de docker run seguía vivo al acabar la gracia (BOE_TUBERIA_GRACIA=$GRACIA); se le mató con sus hijos."
            pkill -KILL -P "$pid_corrida" 2> /dev/null
            kill -KILL "$pid_corrida" 2> /dev/null
        fi
        { wait "$pid_corrida"; } 2> /dev/null
    fi
}

# Dice si hay una corrida que parar. Mientras no se sabe su pid cuenta como viva (puede estar
# arrancando); `corrida_acabada` o un pid ya muerto dicen que no queda nada.
corrida_viva() {
    if [ "$corrida_acabada" -eq 1 ]; then
        return 1
    fi
    if [ -z "$pid_corrida" ]; then
        return 0
    fi
    kill -0 "$pid_corrida" 2> /dev/null
}

# Frase que se añade al aviso cuando `docker stop` falló o no contestó.
quizas_sigue() {
    if [ "$parada_fallida" -eq 1 ]; then
        printf ' %s puede seguir corriendo.' "$CONTENEDOR_TUBERIA"
    fi
}

# La señal $1 (con su número $2) llegó al envoltorio. Si la corrida ya terminó, no hay nada
# que parar: lo anota y el envoltorio sigue con el código de la corrida. Si no, para el
# contenedor una sola vez (una segunda señal durante la parada no la reinicia), avisa y sale
# con 128 más el número.
al_recibir() {
    if [ "$parando" -eq 1 ]; then
        return
    fi
    if ! corrida_viva; then
        registrar "== $(date '+%Y-%m-%d %H:%M:%S') tubería: señal $1 recibida con la corrida ya terminada; no hay contenedor que parar"
        return
    fi
    registrar "== $(date '+%Y-%m-%d %H:%M:%S') tubería: señal $1 recibida; se para el contenedor"
    parar
    registrar_fin $((128 + $2))
    avisar "La tubería se paró porque el envoltorio recibió la señal $1; si no llegó a escribir su fila, la tabla corrida no la tiene y la próxima corrida cobra el día que tenía en curso; mira el registro $REGISTRO.$(quizas_sigue)"
    exit $((128 + $2))
}

# Por qué las señales se atrapan justo antes de arrancar: antes no hay contenedor que parar. Siguen
# atrapadas hasta salir: después de la corrida `al_recibir` solo anota la señal.
trap 'al_recibir TERM 15' TERM
trap 'al_recibir INT 2' INT
trap 'al_recibir HUP 1' HUP

# `--pull never`: si falta `boe-tuberia:fijada` falla al momento, sin buscarla en Docker Hub.
# Va al fondo para poder acotarla: se espera en pasos de un segundo, hasta `PLAZO` pasos.
caffeinate -is docker run --rm --pull never --name "$CONTENEDOR_TUBERIA" --env-file "$FICHERO_ENTORNO" \
    -v "$DATOS:/datos" boe-tuberia:fijada >> "$REGISTRO" 2>&1 &
pid_corrida=$!
if ! esperar "$pid_corrida" "$PLAZO"; then
    ahora=$(date '+%Y-%m-%d %H:%M:%S')
    # Por qué se mira otra vez: la corrida pudo terminar entre el último paso y aquí, y parar un
    # contenedor que ya no existe daría un aviso falso de que puede seguir corriendo.
    if corrida_viva; then
        registrar "== $ahora tubería: se agotó el plazo de $PLAZO pasos de un segundo con el Mac despierto; se para el contenedor"
        parar
        registrar_fin 124
        avisar "La tubería pasó su plazo de $PLAZO pasos de un segundo con el Mac despierto y se paró; si no llegó a escribir su fila, la tabla corrida no la tiene y la próxima corrida cobra el día que tenía en curso; mira el registro $REGISTRO.$(quizas_sigue)"
        exit 124
    fi
    registrar "== $ahora tubería: la corrida terminó justo al agotarse el plazo; no se para nada"
fi
wait "$pid_corrida"
codigo=$?
corrida_acabada=1
registrar_fin "$codigo"

# Publica el aviso del contenedor si lo escribió en esta corrida (no es más viejo que el
# marcador) y no está vacío. Por qué `! -ot` y no `-nt`: con `-nt` un aviso escrito en el
# mismo segundo que el marcador no contaría como "más nuevo" si bash compara las fechas
# en segundos enteros (sin medir en bash 3.2); `! -ot` lo acepta en los dos casos, y uno de
# una corrida anterior es más viejo por mucho más que un segundo.
aviso=$DATOS/aviso.txt
if [ -s "$aviso" ] && [ ! "$aviso" -ot "$marca" ]; then
    avisar "$(cat "$aviso")"
elif [ "$codigo" -eq 2 ]; then
    avisar "La tubería se negó a arrancar (código 2): falta una variable de configuración o el esquema no es el esperado; mira el registro $REGISTRO."
elif [ "$codigo" -eq 3 ]; then
    avisar "La tubería no corrió: otra orden tenía el cerrojo de la ejecución (código 3)."
elif [ "$codigo" -ne 0 ]; then
    avisar "La tubería terminó con el código $codigo sin dejar aviso: Docker o el contenedor fallaron, mira el registro $REGISTRO."
fi

exit "$codigo"
